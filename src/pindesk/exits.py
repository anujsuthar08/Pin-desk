"""Position management: when the desk gets out.

Opening a trade is the easy half. A premium seller that never closes is just
collecting pennies until the one day it does not, so every rule here exists to
take a position off before it becomes the trade that matters.

The rules mirror the risk kernel's shape deliberately — each is deterministic,
each fires on its own, and every one is evaluated rather than short-circuited,
so the log says everything that wanted the position closed and not merely the
first thing that did.

Two of these are worth calling out:

  * **regime_flip** closes on the same signal that opened the position. If
    dealer gamma has turned negative, the thesis the trade was built on is
    gone, and waiting for a price stop is waiting for the loss to arrive.
  * **competition_deadline** flattens the book before judging. P&L is read at
    a fixed wall-clock moment, so an open position at that moment is an
    unresolved bet, not a result.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Callable

import pandas as pd

from .strategy import CONTRACT_MULTIPLIER, Leg

# Standard premium-selling mechanics: take half the max profit rather than
# grinding the last of it out against accelerating gamma risk.
PROFIT_TARGET_PCT = 0.50
# Cut at a loss of one times the credit received.
STOP_LOSS_MULTIPLE = 2.0
# Close before expiry week gamma turns the position into a coin flip.
MIN_DTE_TO_HOLD = 2
# Submissions close 2026-09-04 11:00 ET; be flat the day before.
COMPETITION_FLATTEN_DATE = dt.date(2026, 9, 3)


@dataclass(frozen=True)
class Position:
    """An open structure, as recorded at entry."""

    underlying: str
    structure: str
    expiration: str
    legs: tuple[Leg, ...]
    entry_credit: float
    contracts: int
    opened_on: dt.date

    @property
    def short_strikes(self) -> tuple[float, ...]:
        return tuple(l.strike for l in self.legs if l.side == "sell")

    def dte_on(self, day: dt.date) -> int:
        return (dt.date.fromisoformat(self.expiration) - day).days


@dataclass(frozen=True)
class ExitSignal:
    """One rule asking for the position to be closed."""

    rule: str
    detail: str
    urgent: bool = False


@dataclass(frozen=True)
class ExitDecision:
    """Everything that wanted this position closed, and the resulting P&L."""

    position: Position
    should_close: bool
    signals: tuple[ExitSignal, ...]
    cost_to_close: float
    pnl: float
    checked: int
    notes: tuple[str, ...] = field(default=())

    @property
    def urgent(self) -> bool:
        return any(s.urgent for s in self.signals)

    @property
    def summary(self) -> str:
        if not self.should_close:
            return (
                f"HOLD {self.position.underlying} {self.position.structure} "
                f"(P&L ${self.pnl:+,.0f} unrealised)"
            )
        rules = ", ".join(s.rule for s in self.signals)
        flag = "URGENT " if self.urgent else ""
        return (
            f"{flag}CLOSE {self.position.underlying} {self.position.structure} "
            f":: {rules} (P&L ${self.pnl:+,.0f})"
        )


def cost_to_close(position: Position, chain: pd.DataFrame) -> tuple[float, tuple[str, ...]]:
    """What it costs, per spread, to buy this structure back right now.

    Priced against the wrong side of the spread on purpose — shorts bought back
    at the ask, longs sold at the bid. Marking a position at mid flatters it,
    and a stop that only triggers at mid is a stop that triggers late.
    """
    quotes = chain.set_index("symbol")
    total = 0.0
    notes: list[str] = []

    for leg in position.legs:
        if leg.symbol not in quotes.index:
            notes.append(f"{leg.symbol} missing from chain; held at entry mark")
            total += leg.mid if leg.side == "sell" else -leg.mid
            continue

        row = quotes.loc[leg.symbol]
        bid, ask = row.get("bid"), row.get("ask")
        if pd.isna(bid) or pd.isna(ask):
            notes.append(f"{leg.symbol} has no quote; held at entry mark")
            total += leg.mid if leg.side == "sell" else -leg.mid
            continue

        # Buying back a short costs the ask; closing a long earns the bid.
        total += float(ask) if leg.side == "sell" else -float(bid)

    return total, tuple(notes)


def realised_pnl(position: Position, close_cost: float) -> float:
    """Credit taken in at entry, less what it costs to get out."""
    return (position.entry_credit - close_cost) * position.contracts * CONTRACT_MULTIPLIER


# --- exit rules -------------------------------------------------------------
# Each takes (position, close_cost, spot, regime, today) and returns a signal
# or None. Same shape as the risk gates, for the same reason.


def exit_profit_target(
    position: Position, close_cost: float, spot: float, regime: str, today: dt.date
) -> ExitSignal | None:
    """Take half the maximum profit and stop pressing."""
    target = position.entry_credit * (1 - PROFIT_TARGET_PCT)
    if close_cost <= target:
        captured = (position.entry_credit - close_cost) / position.entry_credit
        return ExitSignal(
            "profit_target",
            f"can close at ${close_cost:.2f} vs ${position.entry_credit:.2f} credit "
            f"({captured:.0%} captured, target {PROFIT_TARGET_PCT:.0%})",
        )
    return None


def exit_stop_loss(
    position: Position, close_cost: float, spot: float, regime: str, today: dt.date
) -> ExitSignal | None:
    """Cut at a loss of one times the credit received."""
    stop = position.entry_credit * STOP_LOSS_MULTIPLE
    if close_cost >= stop:
        return ExitSignal(
            "stop_loss",
            f"costs ${close_cost:.2f} to close, at or past ${stop:.2f} stop "
            f"({STOP_LOSS_MULTIPLE:g}x credit)",
            urgent=True,
        )
    return None


def exit_time_stop(
    position: Position, close_cost: float, spot: float, regime: str, today: dt.date
) -> ExitSignal | None:
    """Do not carry a short-premium structure into expiry week gamma."""
    dte = position.dte_on(today)
    if dte <= MIN_DTE_TO_HOLD:
        return ExitSignal(
            "time_stop",
            f"{dte}d to expiry, at or under {MIN_DTE_TO_HOLD}d floor",
            urgent=dte <= 0,
        )
    return None


def exit_regime_flip(
    position: Position, close_cost: float, spot: float, regime: str, today: dt.date
) -> ExitSignal | None:
    """The signal that opened the trade has reversed, so the thesis is gone."""
    if regime != "positive_gamma":
        return ExitSignal(
            "regime_flip",
            f"regime is now {regime}; dealer hedging no longer dampens moves",
            urgent=True,
        )
    return None


def exit_short_strike_breach(
    position: Position, close_cost: float, spot: float, regime: str, today: dt.date
) -> ExitSignal | None:
    """Spot has traded through a short strike; the range thesis has failed."""
    for leg in position.legs:
        if leg.side != "sell":
            continue
        breached = (
            leg.option_type == "put" and spot <= leg.strike
        ) or (leg.option_type == "call" and spot >= leg.strike)
        if breached:
            return ExitSignal(
                "short_strike_breach",
                f"spot {spot:,.2f} through short {leg.option_type} {leg.strike:,.2f}",
                urgent=True,
            )
    return None


def exit_competition_deadline(
    position: Position, close_cost: float, spot: float, regime: str, today: dt.date
) -> ExitSignal | None:
    """Be flat before P&L is read.

    Judging happens at a fixed moment. An open structure at that moment is an
    unresolved bet whose value depends on where it later settles, which is not
    a result anyone can score.
    """
    if today >= COMPETITION_FLATTEN_DATE:
        return ExitSignal(
            "competition_deadline",
            f"{today.isoformat()} is at or past the {COMPETITION_FLATTEN_DATE.isoformat()} "
            "flatten date; book must be flat for judging",
            urgent=True,
        )
    return None


RULES: tuple[
    Callable[[Position, float, float, str, dt.date], ExitSignal | None], ...
] = (
    exit_competition_deadline,
    exit_regime_flip,
    exit_short_strike_breach,
    exit_stop_loss,
    exit_time_stop,
    exit_profit_target,
)


def evaluate_exit(
    position: Position,
    chain: pd.DataFrame,
    spot: float,
    regime: str,
    today: dt.date | None = None,
) -> ExitDecision:
    """Run every exit rule against an open position."""
    today = today or dt.date.today()
    close_cost, notes = cost_to_close(position, chain)
    pnl = realised_pnl(position, close_cost)

    signals = tuple(
        signal
        for rule in RULES
        if (signal := rule(position, close_cost, spot, regime, today)) is not None
    )

    return ExitDecision(
        position=position,
        should_close=bool(signals),
        signals=signals,
        cost_to_close=close_cost,
        pnl=pnl,
        checked=len(RULES),
        notes=notes,
    )
