"""Alpaca multi-leg order construction.

Everything here builds request objects. Nothing here sends one — submission is
a separate, explicit call, so that constructing an order and transmitting it to
a broker are never the same act.

Two conventions matter and both are easy to get wrong:

  * **Sign.** Alpaca prices a multi-leg order as a net figure where a debit is
    positive and a credit is negative. A condor sold for $1.21 is submitted at
    ``-1.21``. Getting this backwards does not raise — it submits an order
    asking to *pay* $1.21 for something that should pay you.
  * **Worst fill.** ``limit_price`` is the worst price you will accept, not the
    price you expect. For a credit that means the *least* credit tolerable, so
    the limit sits nearer zero than mid.

Alpaca also requires ``ratio_qty`` in simplest form and rejects uncovered short
legs outright. The risk kernel's ``defined_risk`` gate already makes the latter
unreachable; the former is asserted here.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from math import gcd
from typing import Iterable

from alpaca.trading.enums import OrderClass, OrderSide, PositionIntent, TimeInForce
from alpaca.trading.requests import LimitOrderRequest, OptionLegRequest

from .exits import Position
from .strategy import Leg, Proposal

# How much worse than mid we will accept, per spread, to get filled.
DEFAULT_SLIPPAGE = 0.05
MAX_LEGS = 4


@dataclass(frozen=True)
class OrderPlan:
    """A constructed order, with the arithmetic that produced it kept alongside.

    The request alone does not say why the limit is what it is. Keeping the mid
    and the slippage next to it means a fill can be judged after the fact.
    """

    request: LimitOrderRequest
    intent: str  # "open" or "close"
    underlying: str
    net_mid: float  # signed: negative is a credit
    limit_price: float  # signed the same way
    slippage: float
    contracts: int
    client_order_id: str

    @property
    def is_credit(self) -> bool:
        return self.limit_price < 0

    def describe(self) -> str:
        kind = "CREDIT" if self.is_credit else "DEBIT"
        lines = [
            f"{self.intent.upper()} {self.contracts}x {self.underlying}  [{kind}]",
            f"  mid ${abs(self.net_mid):.2f}  ->  limit ${abs(self.limit_price):.2f}"
            f"  (accepting ${self.slippage:.2f} worse)",
            f"  submitted as limit_price={self.limit_price:+.2f}"
            f"  qty={self.contracts}  class=mleg",
            f"  client_order_id={self.client_order_id}",
        ]
        for leg in self.request.legs or []:
            lines.append(
                f"    {leg.side.value:<4} {leg.ratio_qty:g}x {leg.symbol}"
                f"  ({leg.position_intent.value})"
            )
        return "\n".join(lines)


def _simplest_form(ratios: Iterable[int]) -> tuple[int, ...]:
    """Reduce leg ratios so their GCD is 1, as Alpaca requires."""
    values = tuple(int(r) for r in ratios)
    divisor = 0
    for value in values:
        divisor = gcd(divisor, value)
    if divisor <= 1:
        return values
    return tuple(v // divisor for v in values)


def _client_order_id(underlying: str, intent: str, now: dt.datetime | None = None) -> str:
    """Traceable id so a fill can be tied back to the decision that made it."""
    stamp = (now or dt.datetime.now()).strftime("%Y%m%d%H%M%S")
    return f"pindesk-{intent}-{underlying}-{stamp}"[:48]


def _opening_intent(side: str) -> PositionIntent:
    return (
        PositionIntent.SELL_TO_OPEN if side == "sell" else PositionIntent.BUY_TO_OPEN
    )


def _closing_intent(side: str) -> PositionIntent:
    """Closing reverses the original side: a short leg is bought back."""
    return (
        PositionIntent.BUY_TO_CLOSE if side == "sell" else PositionIntent.SELL_TO_CLOSE
    )


def _order_side(side: str, closing: bool) -> OrderSide:
    if closing:
        return OrderSide.BUY if side == "sell" else OrderSide.SELL
    return OrderSide.SELL if side == "sell" else OrderSide.BUY


def _build_legs(legs: tuple[Leg, ...], closing: bool) -> list[OptionLegRequest]:
    ratios = _simplest_form([1] * len(legs))
    return [
        OptionLegRequest(
            symbol=leg.symbol,
            ratio_qty=ratio,
            side=_order_side(leg.side, closing),
            position_intent=(
                _closing_intent(leg.side) if closing else _opening_intent(leg.side)
            ),
        )
        for leg, ratio in zip(legs, ratios)
    ]


def build_open_order(
    proposal: Proposal,
    slippage: float = DEFAULT_SLIPPAGE,
    time_in_force: TimeInForce = TimeInForce.DAY,
    now: dt.datetime | None = None,
) -> OrderPlan:
    """Build the entry order for an approved proposal.

    The proposal's credit is a positive number by convention upstream; Alpaca
    wants it negative, and the limit is set nearer zero than mid so the order
    is marketable rather than resting at a price nobody will pay.
    """
    if len(proposal.legs) > MAX_LEGS:
        raise ValueError(f"{len(proposal.legs)} legs exceeds Alpaca's {MAX_LEGS} limit")
    if proposal.contracts < 1:
        raise ValueError("cannot build an order for zero contracts")

    net_mid = -abs(proposal.credit)  # negative: we are being paid
    limit_price = round(net_mid + slippage, 2)  # nearer zero = less credit accepted
    if limit_price >= 0:
        raise ValueError(
            f"slippage {slippage} wipes out the ${proposal.credit:.2f} credit; "
            "this would submit a debit order"
        )

    client_order_id = _client_order_id(proposal.underlying, "open", now)
    request = LimitOrderRequest(
        qty=proposal.contracts,
        order_class=OrderClass.MLEG,
        time_in_force=time_in_force,
        limit_price=limit_price,
        legs=_build_legs(proposal.legs, closing=False),
        client_order_id=client_order_id,
    )
    return OrderPlan(
        request=request,
        intent="open",
        underlying=proposal.underlying,
        net_mid=net_mid,
        limit_price=limit_price,
        slippage=slippage,
        contracts=proposal.contracts,
        client_order_id=client_order_id,
    )


def build_close_order(
    position: Position,
    cost_to_close: float,
    slippage: float = DEFAULT_SLIPPAGE,
    time_in_force: TimeInForce = TimeInForce.DAY,
    now: dt.datetime | None = None,
) -> OrderPlan:
    """Build the exit order for an open position.

    Closing a credit structure costs a debit, so the sign flips and the limit
    moves *up* from mid — we accept paying a little more to get out, because an
    exit that does not fill is not an exit.
    """
    if position.contracts < 1:
        raise ValueError("cannot close a position of zero contracts")

    net_mid = abs(cost_to_close)  # positive: we are paying to get out
    limit_price = round(net_mid + slippage, 2)

    client_order_id = _client_order_id(position.underlying, "close", now)
    request = LimitOrderRequest(
        qty=position.contracts,
        order_class=OrderClass.MLEG,
        time_in_force=time_in_force,
        limit_price=limit_price,
        legs=_build_legs(position.legs, closing=True),
        client_order_id=client_order_id,
    )
    return OrderPlan(
        request=request,
        intent="close",
        underlying=position.underlying,
        net_mid=net_mid,
        limit_price=limit_price,
        slippage=slippage,
        contracts=position.contracts,
        client_order_id=client_order_id,
    )


def submit(plan: OrderPlan, trading_client) -> object:
    """Transmit a built order to Alpaca.

    Deliberately separate from construction and never called by ``build_*``.
    Every path that reaches a live broker goes through this one function, so
    there is exactly one place to look when asking what could place a trade.
    """
    return trading_client.submit_order(plan.request)
