"""Turning a gamma reading into a concrete options structure.

The desk has exactly one directional opinion, and it is not about direction:
it is about which side of the gamma flip we are on.

  * **Positive gamma** — dealer hedging dampens moves, so price tends to hold
    a range around the pin. Sell a defined-risk iron condor straddling it.
  * **Negative gamma** — dealer hedging amplifies moves. Selling premium into
    that is how short-vol books die. The desk stands down.

Everything here is deterministic. The model's job upstream is to read the
regime; this module does not ask it anything, and the risk kernel downstream
can still refuse whatever comes out.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

# Short strikes sit here on the delta curve — far enough out to give the
# structure room, near enough to collect premium worth having.
TARGET_SHORT_DELTA = 0.18
# Long legs sit this far beyond the shorts, capping loss.
DEFAULT_WING_WIDTH = 5.0
# Multi-day structures, not same-day gambles.
MIN_DTE = 5
MAX_DTE = 12
CONTRACT_MULTIPLIER = 100


@dataclass(frozen=True)
class Leg:
    """One leg of a structure, priced from the chain."""

    symbol: str
    side: str  # "buy" or "sell"
    option_type: str  # "call" or "put"
    strike: float
    mid: float
    delta: float
    open_interest: float
    bid: float
    ask: float

    @property
    def spread(self) -> float:
        return self.ask - self.bid


@dataclass(frozen=True)
class Proposal:
    """A structure the desk wants to put on, before risk has looked at it."""

    underlying: str
    structure: str
    expiration: str
    dte: int
    legs: tuple[Leg, ...]
    credit: float  # net credit per spread, in dollars
    max_loss: float  # worst case per spread, in dollars
    contracts: int
    spot: float
    pin: float | None
    flip: float | None
    regime: str
    rationale: str
    notes: tuple[str, ...] = field(default=())

    @property
    def total_credit(self) -> float:
        return self.credit * self.contracts * CONTRACT_MULTIPLIER

    @property
    def total_risk(self) -> float:
        return self.max_loss * self.contracts * CONTRACT_MULTIPLIER

    @property
    def short_legs(self) -> tuple[Leg, ...]:
        return tuple(leg for leg in self.legs if leg.side == "sell")

    @property
    def long_legs(self) -> tuple[Leg, ...]:
        return tuple(leg for leg in self.legs if leg.side == "buy")


def tradable(chain: pd.DataFrame) -> pd.DataFrame:
    """Rows we could actually price and trade."""
    keep = (
        chain["delta"].notna()
        & chain["bid"].notna()
        & chain["ask"].notna()
        & (chain["ask"] > 0)
        & (chain["bid"] >= 0)
        & chain["open_interest"].notna()
    )
    return chain.loc[keep].copy()


def choose_expiration(chain: pd.DataFrame) -> tuple[str, int] | None:
    """Pick the expiry inside the DTE window carrying the most open interest.

    Liquidity concentrates in a few expiries; trading the heaviest one inside
    the window keeps fills realistic rather than theoretical.
    """
    frame = tradable(chain)
    frame = frame[(frame["dte"] >= MIN_DTE) & (frame["dte"] <= MAX_DTE)]
    if frame.empty:
        return None
    ranked = (
        frame.groupby(["expiration", "dte"])["open_interest"]
        .sum()
        .sort_values(ascending=False)
    )
    expiration, dte = ranked.index[0]
    return str(expiration), int(dte)


def _nearest_delta(frame: pd.DataFrame, option_type: str, target: float) -> pd.Series | None:
    """Contract whose |delta| sits closest to the target."""
    side = frame[frame["type"] == option_type]
    if side.empty:
        return None
    distance = (side["delta"].abs() - target).abs()
    return side.loc[distance.idxmin()]


def _nearest_strike(frame: pd.DataFrame, option_type: str, strike: float) -> pd.Series | None:
    """Contract closest to a wanted strike — wings rarely land exactly."""
    side = frame[frame["type"] == option_type]
    if side.empty:
        return None
    return side.loc[(side["strike"] - strike).abs().idxmin()]


def _leg(row: pd.Series, side: str) -> Leg:
    return Leg(
        symbol=str(row["symbol"]),
        side=side,
        option_type=str(row["type"]),
        strike=float(row["strike"]),
        mid=float(row["mid"]),
        delta=float(row["delta"]),
        open_interest=float(row["open_interest"]),
        bid=float(row["bid"]),
        ask=float(row["ask"]),
    )


def build_iron_condor(
    chain: pd.DataFrame,
    spot: float,
    pin: float | None,
    flip: float | None,
    regime: str,
    nav: float,
    risk_budget_pct: float = 0.01,
    wing_width: float = DEFAULT_WING_WIDTH,
    short_delta: float = TARGET_SHORT_DELTA,
) -> Proposal | None:
    """Short put spread + short call spread straddling the pin.

    Defined risk on both sides by construction: every short leg is paired with
    a long leg further out, so the worst case is bounded before the risk kernel
    even looks at it.
    """
    chosen = choose_expiration(chain)
    if chosen is None:
        return None
    expiration, dte = chosen

    frame = tradable(chain)
    frame = frame[frame["expiration"] == expiration]
    if frame.empty:
        return None

    short_put = _nearest_delta(frame, "put", short_delta)
    short_call = _nearest_delta(frame, "call", short_delta)
    if short_put is None or short_call is None:
        return None

    long_put = _nearest_strike(frame, "put", float(short_put["strike"]) - wing_width)
    long_call = _nearest_strike(frame, "call", float(short_call["strike"]) + wing_width)
    if long_put is None or long_call is None:
        return None

    legs = (
        _leg(short_put, "sell"),
        _leg(long_put, "buy"),
        _leg(short_call, "sell"),
        _leg(long_call, "buy"),
    )

    # Credit at mid. Real fills come in worse; the kernel's credit-quality gate
    # is what stops us accepting a structure that only works at mid.
    credit = (
        legs[0].mid - legs[1].mid + legs[2].mid - legs[3].mid
    )
    put_width = legs[0].strike - legs[1].strike
    call_width = legs[3].strike - legs[2].strike
    # Only one side of a condor can finish in the money.
    max_loss = max(put_width, call_width) - credit

    notes: list[str] = []
    if put_width <= 0 or call_width <= 0:
        notes.append("degenerate wing width; strikes collided")
    if max_loss <= 0:
        notes.append("credit exceeds width; pricing is implausible")

    risk_per_spread = max_loss * CONTRACT_MULTIPLIER
    contracts = 0
    if risk_per_spread > 0:
        contracts = int((nav * risk_budget_pct) // risk_per_spread)

    pin_text = f"pin {pin:,.2f}" if pin is not None else "no pin"
    flip_text = f"flip {flip:,.2f}" if flip is not None else "no flip"
    rationale = (
        f"{regime}: spot {spot:,.2f} above {flip_text}, so dealer hedging dampens "
        f"moves. Selling a {put_width:,.0f}/{call_width:,.0f} wide condor straddling "
        f"{pin_text} at {short_delta:.2f} delta, {dte}d to expiry."
    )

    return Proposal(
        underlying=str(frame["underlying"].iloc[0]),
        structure="iron_condor",
        expiration=expiration,
        dte=dte,
        legs=legs,
        credit=credit,
        max_loss=max_loss,
        contracts=contracts,
        spot=spot,
        pin=pin,
        flip=flip,
        regime=regime,
        rationale=rationale,
        notes=tuple(notes),
    )


def propose(
    chain: pd.DataFrame,
    spot: float,
    pin: float | None,
    flip: float | None,
    regime: str,
    nav: float,
    **kwargs,
) -> Proposal | None:
    """The desk's entire decision: sell the range, or stand down.

    Returning None in negative gamma is a real answer, not a failure. A premium
    seller that does not know when to stop selling is the failure.
    """
    if regime != "positive_gamma":
        return None
    return build_iron_condor(
        chain, spot=spot, pin=pin, flip=flip, regime=regime, nav=nav, **kwargs
    )
