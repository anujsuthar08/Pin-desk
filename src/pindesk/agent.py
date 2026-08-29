"""The agent loop: one full cycle of the desk.

Ordering is deliberate. Exits run before entries, for two reasons: closing a
position frees risk budget the entry gates would otherwise refuse, and a regime
that has turned negative should be closing positions rather than opening more
into it. Doing entries first would let the desk open a trade in the morning and
close it in the same cycle.

The loop is safe to run repeatedly. It reconciles against the broker rather
than trusting the local blotter, so a position closed by hand, an order that
never filled, or a crashed previous cycle all resolve on the next run instead
of leaving the desk convinced of a book it does not have.

Nothing here submits unless `live=True` is passed explicitly. The default is a
dry run that does everything except transmit.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field, replace
from typing import Any

import pandas as pd

from .advisor import Advice, apply as apply_advice, consult
from .alpaca_cli import held_symbols
from .chain import build_chain
from .client import Clients
from .exits import Position, cost_to_close, evaluate_exit
from .gamma import classify_regime, flip_point, gex_by_strike, gex_profile, pin_strike
from .journal import append, load_blotter, save_blotter
from .orders import build_close_order, build_open_order, submit
from .risk import MAX_PORTFOLIO_RISK_PCT, BookState, evaluate
from .strategy import Leg, propose


@dataclass
class CycleResult:
    """What one pass of the loop did."""

    cycle_id: str
    started_at: dt.datetime
    live: bool
    opened: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    held: list[str] = field(default_factory=list)
    stood_down: list[str] = field(default_factory=list)
    advisor_declined: list[str] = field(default_factory=list)
    vetoed: list[tuple[str, tuple[str, ...]]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    realised_pnl: float = 0.0
    book_risk: float = 0.0

    @property
    def summary(self) -> str:
        mode = "LIVE" if self.live else "DRY RUN"
        return (
            f"[{mode}] opened {len(self.opened)}  closed {len(self.closed)}  "
            f"held {len(self.held)}  stood down {len(self.stood_down)}  "
            f"advisor declined {len(self.advisor_declined)}  "
            f"vetoed {len(self.vetoed)}"
        )


def _market_view(chain: pd.DataFrame, max_dte: int) -> dict[str, Any]:
    """Everything the gamma map says about one underlying."""
    spot = float(chain["spot"].iloc[0])
    by_strike = gex_by_strike(chain, max_dte=max_dte)
    flip = flip_point(gex_profile(chain, max_dte=max_dte))
    pin = pin_strike(by_strike, spot)
    return {
        "spot": spot,
        "flip": flip,
        "pin": pin,
        "regime": classify_regime(spot, flip),
        "net_gex": float(by_strike["gex"].sum()) if not by_strike.empty else 0.0,
    }


def _position_from_record(record: dict[str, Any]) -> Position:
    return Position(
        underlying=record["underlying"],
        structure=record["structure"],
        expiration=record["expiration"],
        legs=tuple(Leg(**leg) for leg in record["legs"]),
        entry_credit=record["entry_credit"],
        contracts=record["contracts"],
        opened_on=dt.date.fromisoformat(record["opened_on"]),
    )


def reconcile(
    blotter: list[dict[str, Any]],
    clients: Clients,
    prefer_cli: bool = True,
) -> tuple[list[dict], list[str]]:
    """Drop blotter entries the broker does not actually show.

    The blotter is our belief; Alpaca is the fact. A structure whose legs are
    gone was closed by something other than this loop, and continuing to manage
    it would mean sending close orders for positions that do not exist.

    The authoritative list comes from Alpaca's official CLI (`alpaca position
    list`) rather than the REST client. Querying through a separate process is
    a real independence win: a REST client that is mid-outage, holding a stale
    cache, or mis-authenticated cannot quietly agree with itself. If the CLI is
    unavailable for any reason, this falls back to REST and records that it
    did — the desk should not go dark because a subprocess did.
    """
    notes: list[str] = []
    held: set[str] | None = None

    if prefer_cli:
        held, cli_error = held_symbols()
        if held is None:
            notes.append(f"alpaca CLI unavailable ({cli_error}); falling back to REST")
        else:
            notes.append(f"reconciled via alpaca CLI: {len(held)} position(s) held")

    if held is None:
        try:
            held = {p.symbol for p in clients.trading.get_all_positions()}
        except Exception as exc:
            return blotter, notes + [f"could not reconcile against broker: {exc}"]

    kept, dropped = [], notes
    for record in blotter:
        symbols = {leg["symbol"] for leg in record["legs"]}
        if symbols & held:
            kept.append(record)
        else:
            dropped.append(
                f"{record['underlying']} {record['structure']} no longer held; dropped"
            )
    return kept, dropped


def run_cycle(
    clients: Clients,
    underlyings: tuple[str, ...],
    nav: float,
    max_dte: int = 7,
    live: bool = False,
    use_advisor: bool = True,
    max_contracts: int | None = None,
    today: dt.date | None = None,
) -> CycleResult:
    """One full pass: reconcile, manage exits, then look for new entries."""
    cycle_id = uuid.uuid4().hex[:12]
    started = dt.datetime.now()
    today = today or started.date()
    result = CycleResult(cycle_id=cycle_id, started_at=started, live=live)

    def record(underlying: str, action: str, view: dict, **extra) -> None:
        append(
            {
                "cycle_id": cycle_id,
                "timestamp": dt.datetime.now().isoformat(),
                "mode": "live" if live else "dry",
                "underlying": underlying,
                "action": action,
                **view,
                **extra,
            }
        )

    # Fresh chains up front; every later step reads from these.
    chains: dict[str, pd.DataFrame] = {}
    for underlying in underlyings:
        try:
            chains[underlying] = build_chain(clients, underlying)
        except Exception as exc:
            result.errors.append(f"{underlying}: chain fetch failed: {exc}")

    blotter = load_blotter()
    blotter, dropped = reconcile(blotter, clients)
    result.errors.extend(dropped)

    # --- exits first ---------------------------------------------------------
    still_open: list[dict[str, Any]] = []
    for entry in blotter:
        underlying = entry["underlying"]
        chain = chains.get(underlying)
        if chain is None or chain.empty:
            still_open.append(entry)
            result.errors.append(f"{underlying}: no chain; holding position blind")
            continue

        view = _market_view(chain, max_dte)
        position = _position_from_record(entry)
        decision = evaluate_exit(position, chain, view["spot"], view["regime"], today)

        if not decision.should_close:
            still_open.append(entry)
            result.held.append(underlying)
            record(
                underlying,
                "held",
                view,
                unrealised_pnl=decision.pnl,
                cost_to_close=decision.cost_to_close,
            )
            continue

        cost, _ = cost_to_close(position, chain)
        plan = build_close_order(position, cost)
        submitted = None
        if live:
            try:
                order = submit(plan, clients.trading)
                submitted = str(order.id)
            except Exception as exc:
                result.errors.append(f"{underlying}: close order rejected: {exc}")
                still_open.append(entry)
                record(
                    underlying,
                    "close_failed",
                    view,
                    error=str(exc),
                    signals=[s.rule for s in decision.signals],
                )
                continue

        result.closed.append(underlying)
        result.realised_pnl += decision.pnl
        record(
            underlying,
            "closed",
            view,
            pnl=decision.pnl,
            cost_to_close=decision.cost_to_close,
            signals=[{"rule": s.rule, "detail": s.detail, "urgent": s.urgent} for s in decision.signals],
            order_id=submitted,
            limit_price=plan.limit_price,
        )

    # --- then entries --------------------------------------------------------
    book = BookState(
        nav=nav,
        open_risk=0.0,
        positions_by_underlying={},
        open_expirations={},
    )
    for entry in still_open:
        symbol = entry["underlying"]
        risk = entry.get("total_risk", 0.0)
        book = replace(
            book,
            open_risk=book.open_risk + risk,
            positions_by_underlying={
                **(book.positions_by_underlying or {}),
                symbol: book.positions_in(symbol) + 1,
            },
            open_expirations={
                **(book.open_expirations or {}),
                symbol: (book.open_expirations or {}).get(symbol, set())
                | {entry["expiration"]},
            },
        )

    for underlying in underlyings:
        chain = chains.get(underlying)
        if chain is None or chain.empty:
            continue

        view = _market_view(chain, max_dte)
        proposal = propose(
            chain,
            spot=view["spot"],
            pin=view["pin"],
            flip=view["flip"],
            regime=view["regime"],
            nav=nav,
        )

        if proposal is None:
            result.stood_down.append(underlying)
            record(underlying, "stood_down", view, proposal=None, approved=False)
            continue

        # The model gets its say here: between the deterministic proposal and
        # the deterministic gates. It can shrink or drop this trade and can do
        # nothing else — and the kernel below still runs on whatever survives.
        advice = consult(proposal, net_gex=view["net_gex"]) if use_advisor else Advice(
            available=False, view=None, error="advisor disabled"
        )
        proposal, advisor_note = apply_advice(proposal, advice)
        advisor_record = {
            "advisor_available": advice.available,
            "advisor_note": advisor_note,
            "advisor_stance": advice.view.stance if advice.view else None,
            "advisor_conviction": advice.view.conviction if advice.view else None,
            "advisor_concerns": list(advice.view.concerns) if advice.view else [],
        }

        if proposal is None:
            result.advisor_declined.append(underlying)
            record(
                underlying, "advisor_declined", view, approved=False, **advisor_record
            )
            continue

        # Operator ceiling, applied last so nothing downstream can undo it.
        # Used for supervised live tests and for going live at reduced size on
        # day one. Like the advisor, it can only ever shrink a position — the
        # whole chain from here back to the deterministic sizer is monotonic
        # downward.
        if max_contracts is not None and proposal.contracts > max_contracts:
            capped = min(proposal.contracts, max_contracts)
            advisor_record["size_cap_note"] = (
                f"operator cap {proposal.contracts} -> {capped} contracts"
            )
            if capped < 1:
                result.advisor_declined.append(underlying)
                record(
                    underlying, "size_capped_out", view, approved=False, **advisor_record
                )
                continue
            proposal = replace(proposal, contracts=capped)

        verdict = evaluate(proposal, book)
        if not verdict.approved:
            rules = tuple(v.rule for v in verdict.vetoes)
            result.vetoed.append((underlying, rules))
            record(
                underlying,
                "vetoed",
                view,
                proposal={
                    "structure": proposal.structure,
                    "expiration": proposal.expiration,
                    "credit": proposal.credit,
                    "contracts": proposal.contracts,
                    "total_risk": proposal.total_risk,
                },
                approved=False,
                vetoes=[{"rule": v.rule, "detail": v.detail} for v in verdict.vetoes],
                gates_checked=verdict.checked,
                **advisor_record,
            )
            continue

        plan = build_open_order(proposal)
        submitted = None
        if live:
            try:
                order = submit(plan, clients.trading)
                submitted = str(order.id)
            except Exception as exc:
                result.errors.append(f"{underlying}: open order rejected: {exc}")
                record(underlying, "open_failed", view, error=str(exc))
                continue

        still_open.append(
            {
                "underlying": proposal.underlying,
                "structure": proposal.structure,
                "expiration": proposal.expiration,
                "legs": [
                    {
                        "symbol": l.symbol,
                        "side": l.side,
                        "option_type": l.option_type,
                        "strike": l.strike,
                        "mid": l.mid,
                        "delta": l.delta,
                        "open_interest": l.open_interest,
                        "bid": l.bid,
                        "ask": l.ask,
                    }
                    for l in proposal.legs
                ],
                "entry_credit": round(proposal.credit, 2),
                "contracts": proposal.contracts,
                "total_risk": proposal.total_risk,
                "opened_on": today.isoformat(),
                "cycle_id": cycle_id,
            }
        )
        book = replace(
            book,
            open_risk=book.open_risk + proposal.total_risk,
            positions_by_underlying={
                **(book.positions_by_underlying or {}),
                proposal.underlying: book.positions_in(proposal.underlying) + 1,
            },
            open_expirations={
                **(book.open_expirations or {}),
                proposal.underlying: (book.open_expirations or {}).get(
                    proposal.underlying, set()
                )
                | {proposal.expiration},
            },
        )
        result.opened.append(underlying)
        record(
            underlying,
            "opened",
            view,
            proposal={
                "structure": proposal.structure,
                "expiration": proposal.expiration,
                "credit": proposal.credit,
                "contracts": proposal.contracts,
                "total_risk": proposal.total_risk,
                "rationale": proposal.rationale,
            },
            approved=True,
            gates_checked=verdict.checked,
            order_id=submitted,
            limit_price=plan.limit_price,
            **advisor_record,
        )

    # A dry run must not persist an imagined book as if it were real.
    if live:
        save_blotter(still_open)

    result.book_risk = book.open_risk
    return result
