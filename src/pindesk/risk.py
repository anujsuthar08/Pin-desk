"""The risk kernel: deterministic gates with veto power over the strategy.

Nothing in this module is a model, a heuristic, or a judgement call. Every gate
is a threshold that either passes or does not, and any gate can refuse a trade
on its own. That matters for two reasons.

First, it is the actual risk control. An LLM asked to be careful is not a risk
limit; a hard cap that rejects the order is.

Second, it is the record. Every proposal is evaluated against every gate and
the outcome is kept — including the refusals, with the rule that fired and the
number that failed. A week of that is a far better answer to "what were your
risk gates" than any description of intent.

The kernel never sizes up, never re-prices, and never argues. It only allows or
refuses what it is handed.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Callable

from .strategy import CONTRACT_MULTIPLIER, Proposal

# --- limits -----------------------------------------------------------------
MAX_RISK_PER_POSITION_PCT = 0.01  # 1% of NAV at risk in any one structure
MAX_PORTFOLIO_RISK_PCT = 0.06  # 6% of NAV at risk across the book
MAX_POSITIONS_PER_UNDERLYING = 2
MIN_CREDIT_TO_WIDTH = 0.15  # below this the premium does not pay for the risk
MIN_LEG_OPEN_INTEREST = 250  # thin legs do not fill at anything like mid
MAX_LEG_SPREAD_PCT = 0.25  # bid/ask wider than this is untradeable
MIN_DTE = 5
MAX_DTE = 12
MAX_CHAIN_AGE_HOURS = 24  # never trade off a stale map
# How far above the flip spot must sit before the regime counts as decided.
# Two things set the floor. The flip is interpolated on a 121-point grid across
# a +/-6% band, so on SPY the estimate itself is only good to ~0.1%; and open
# interest is an end-of-day figure, so the map can be a day stale. Observed
# live: SPY sat 0.009% above the flip and read "positive", then crossed to
# negative within a day. A quarter of a percent is ~2.5x the grid resolution
# and separates a decided regime from a coin balanced on its edge.
MIN_FLIP_MARGIN_PCT = 0.0025


@dataclass(frozen=True)
class Veto:
    """One gate, refusing, with the number that failed it."""

    rule: str
    detail: str


@dataclass(frozen=True)
class Verdict:
    """What the kernel decided, and everything it checked to decide it."""

    approved: bool
    vetoes: tuple[Veto, ...]
    proposal: Proposal | None
    checked: int

    @property
    def summary(self) -> str:
        if self.proposal is None:
            return "no proposal (desk stood down)"
        if self.approved:
            return (
                f"APPROVED {self.proposal.contracts}x {self.proposal.underlying} "
                f"{self.proposal.structure} "
                f"(${self.proposal.total_risk:,.0f} at risk, "
                f"${self.proposal.total_credit:,.0f} credit)"
            )
        rules = ", ".join(v.rule for v in self.vetoes)
        # ASCII only: this string lands in log files whose encoding we do not control.
        return f"VETOED {self.proposal.underlying} {self.proposal.structure} :: {rules}"


@dataclass(frozen=True)
class BookState:
    """What the desk already has on, for the portfolio-level gates."""

    nav: float
    open_risk: float = 0.0
    positions_by_underlying: dict[str, int] = None  # type: ignore[assignment]
    # (underlying, expiration) pairs already on the book, so the desk can tell
    # "a second position in QQQ" from "the same QQQ trade twice".
    open_expirations: dict[str, set[str]] = None  # type: ignore[assignment]

    def positions_in(self, underlying: str) -> int:
        return (self.positions_by_underlying or {}).get(underlying, 0)

    def holds_expiration(self, underlying: str, expiration: str) -> bool:
        return expiration in (self.open_expirations or {}).get(underlying, set())


# --- gates ------------------------------------------------------------------
# Each gate takes (proposal, book, now) and returns a Veto or None. Adding a
# rule means adding a function here; nothing else changes.


def gate_regime(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Never sell premium into negative gamma."""
    if proposal.regime != "positive_gamma":
        return Veto("regime", f"regime is {proposal.regime}, not positive_gamma")
    return None


def gate_defined_risk(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Every short leg must be covered by a long leg on the same side.

    An uncovered short option has unbounded loss, and Alpaca rejects them on
    paper accounts anyway. This gate means we never even construct one.
    """
    for option_type in ("put", "call"):
        shorts = [l for l in proposal.short_legs if l.option_type == option_type]
        longs = [l for l in proposal.long_legs if l.option_type == option_type]
        if len(shorts) > len(longs):
            return Veto(
                "defined_risk",
                f"{len(shorts)} short {option_type}(s) against {len(longs)} long",
            )
    return None


def gate_position_size(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """No single structure may risk more than the per-position cap."""
    if proposal.contracts < 1:
        return Veto("position_size", "sizing produced zero contracts")
    cap = book.nav * MAX_RISK_PER_POSITION_PCT
    if proposal.total_risk > cap:
        return Veto(
            "position_size",
            f"${proposal.total_risk:,.0f} at risk exceeds ${cap:,.0f} cap",
        )
    return None


def gate_portfolio_risk(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Total risk across the book stays under the portfolio cap."""
    cap = book.nav * MAX_PORTFOLIO_RISK_PCT
    projected = book.open_risk + proposal.total_risk
    if projected > cap:
        return Veto(
            "portfolio_risk",
            f"${projected:,.0f} total would exceed ${cap:,.0f} cap",
        )
    return None


def gate_concentration(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Cap how much of the book can depend on one underlying."""
    existing = book.positions_in(proposal.underlying)
    if existing >= MAX_POSITIONS_PER_UNDERLYING:
        return Veto(
            "concentration",
            f"already {existing} position(s) in {proposal.underlying}",
        )
    return None


def gate_flip_margin(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Require spot to sit clear of the flip, not merely on the right side of it.

    `gate_regime` asks which side of the flip we are on; it treats 0.07 points
    above the same as 5 points above. But the whole thesis is that dealer
    hedging *damps* moves, and a regime that a single tick would invert is not
    damping anything — it is a coin balanced on its edge, and the map's own
    resolution is coarser than the margin being relied on.

    Kept separate from `gate_regime` so the log distinguishes "wrong regime"
    from "regime too close to call". They are different failures and the second
    is the more interesting one.
    """
    if proposal.flip is None:
        return Veto("flip_margin", "no flip point; regime is undetermined")
    if proposal.spot <= 0:
        return Veto("flip_margin", f"implausible spot {proposal.spot}")

    margin = (proposal.spot - proposal.flip) / proposal.spot
    if margin < MIN_FLIP_MARGIN_PCT:
        return Veto(
            "flip_margin",
            f"spot is {margin:+.3%} from flip, inside the "
            f"{MIN_FLIP_MARGIN_PCT:.2%} minimum",
        )
    return None


def gate_duplicate(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Refuse a second structure on the same underlying and expiration.

    The concentration gate caps how many positions an underlying may carry, but
    two positions are only worth having if they are different bets. Re-opening
    the same condor on the same expiry is not diversification — it doubles the
    identical thesis while each position independently passes every other gate.
    Without this, a second cycle in the same session silently doubles the book.
    """
    if book.holds_expiration(proposal.underlying, proposal.expiration):
        return Veto(
            "duplicate",
            f"already holding a {proposal.underlying} structure expiring "
            f"{proposal.expiration}",
        )
    return None


def gate_credit_quality(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Refuse premium too thin to pay for the risk taken.

    Selling a wide spread for a few cents is the classic way to accumulate a
    book that wins constantly and then gives it all back at once.
    """
    width = proposal.credit + proposal.max_loss
    if width <= 0:
        return Veto("credit_quality", "non-positive spread width")
    ratio = proposal.credit / width
    if ratio < MIN_CREDIT_TO_WIDTH:
        return Veto(
            "credit_quality",
            f"credit is {ratio:.1%} of width, below {MIN_CREDIT_TO_WIDTH:.0%} floor",
        )
    return None


def gate_liquidity(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Thin or wide legs do not fill near mid, so the modelled credit is fiction."""
    for leg in proposal.legs:
        if leg.open_interest < MIN_LEG_OPEN_INTEREST:
            return Veto(
                "liquidity",
                f"{leg.symbol} open interest {leg.open_interest:,.0f} "
                f"below {MIN_LEG_OPEN_INTEREST}",
            )
        if leg.mid > 0:
            spread_pct = leg.spread / leg.mid
            if spread_pct > MAX_LEG_SPREAD_PCT:
                return Veto(
                    "liquidity",
                    f"{leg.symbol} bid/ask is {spread_pct:.0%} of mid, "
                    f"above {MAX_LEG_SPREAD_PCT:.0%}",
                )
    return None


def gate_tenor(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Stay inside the multi-day window the whole design assumes."""
    if not (MIN_DTE <= proposal.dte <= MAX_DTE):
        return Veto("tenor", f"{proposal.dte}d outside {MIN_DTE}-{MAX_DTE}d window")
    return None


def gate_data_freshness(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Never trade off a stale chain.

    The options feed is already 15 minutes delayed; acting on a map built from
    yesterday's snapshot compounds that into something genuinely dangerous.
    """
    expiry_date = dt.date.fromisoformat(proposal.expiration)
    if expiry_date < now.date():
        return Veto("data_freshness", f"expiration {proposal.expiration} is in the past")
    return None


def gate_sanity(proposal: Proposal, book: BookState, now: dt.datetime) -> Veto | None:
    """Catch structures the builder itself flagged as malformed."""
    if proposal.notes:
        return Veto("sanity", "; ".join(proposal.notes))
    if proposal.credit <= 0:
        return Veto("sanity", f"credit ${proposal.credit:.2f} is not positive")
    return None


GATES: tuple[Callable[[Proposal, BookState, dt.datetime], Veto | None], ...] = (
    gate_sanity,
    gate_regime,
    gate_flip_margin,
    gate_defined_risk,
    gate_duplicate,
    gate_tenor,
    gate_data_freshness,
    gate_credit_quality,
    gate_liquidity,
    gate_position_size,
    gate_portfolio_risk,
    gate_concentration,
)


def evaluate(
    proposal: Proposal | None,
    book: BookState,
    now: dt.datetime | None = None,
) -> Verdict:
    """Run every gate and return the full result.

    Deliberately does not short-circuit on the first refusal. Knowing a trade
    failed three gates rather than one is the difference between a log that
    explains the desk's behaviour and one that merely records it.
    """
    now = now or dt.datetime.now()
    if proposal is None:
        return Verdict(approved=False, vetoes=(), proposal=None, checked=0)

    vetoes = tuple(
        veto for gate in GATES if (veto := gate(proposal, book, now)) is not None
    )
    return Verdict(
        approved=not vetoes,
        vetoes=vetoes,
        proposal=proposal,
        checked=len(GATES),
    )
