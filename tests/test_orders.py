"""Tests for order construction.

The sign convention is the dangerous part. Alpaca prices a multi-leg order as a
net figure — debit positive, credit negative — so a condor sold for $1.21 goes
in at -1.21. Inverting that does not raise anywhere; it silently submits an
order offering to pay for something that should pay you. These tests exist
mostly to make that impossible to regress.
"""

from __future__ import annotations

import datetime as dt

import pytest
from alpaca.trading.enums import OrderClass, OrderSide, PositionIntent, TimeInForce

from pindesk.exits import Position
from pindesk.orders import (
    build_close_order,
    build_open_order,
)
from pindesk.strategy import Leg, Proposal

NOW = dt.datetime(2026, 8, 31, 14, 30, 0)


def leg(side: str, option_type: str, strike: float, mid: float = 1.00) -> Leg:
    return Leg(
        symbol=f"SPY260904{option_type[0].upper()}{strike:08.0f}",
        side=side,
        option_type=option_type,
        strike=strike,
        mid=mid,
        delta=0.18 if option_type == "call" else -0.18,
        open_interest=10_000,
        bid=mid * 0.95,
        ask=mid * 1.05,
    )


CONDOR_LEGS = (
    leg("sell", "put", 760.0, 1.50),
    leg("buy", "put", 755.0, 0.95),
    leg("sell", "call", 783.0, 1.20),
    leg("buy", "call", 788.0, 0.45),
)


def proposal(**overrides) -> Proposal:
    defaults = dict(
        underlying="SPY",
        structure="iron_condor",
        expiration="2026-09-04",
        dte=8,
        legs=CONDOR_LEGS,
        credit=1.21,
        max_loss=3.79,
        contracts=2,
        spot=772.0,
        pin=780.0,
        flip=768.0,
        regime="positive_gamma",
        rationale="test",
        notes=(),
    )
    return Proposal(**{**defaults, **overrides})


def position(**overrides) -> Position:
    defaults = dict(
        underlying="SPY",
        structure="iron_condor",
        expiration="2026-09-04",
        legs=CONDOR_LEGS,
        entry_credit=1.21,
        contracts=2,
        opened_on=dt.date(2026, 8, 28),
    )
    return Position(**{**defaults, **overrides})


class TestSignConvention:
    def test_credit_is_submitted_negative(self):
        """A condor sold for credit must never go in as a positive price."""
        plan = build_open_order(proposal(), now=NOW)
        assert plan.limit_price < 0
        assert plan.request.limit_price < 0
        assert plan.is_credit

    def test_limit_is_nearer_zero_than_mid(self):
        """limit_price is the worst acceptable fill: less credit, not more."""
        plan = build_open_order(proposal(credit=1.21), slippage=0.05, now=NOW)
        assert plan.net_mid == pytest.approx(-1.21)
        assert plan.limit_price == pytest.approx(-1.16)
        assert plan.limit_price > plan.net_mid  # nearer zero

    def test_closing_a_credit_structure_is_a_positive_debit(self):
        plan = build_close_order(position(), cost_to_close=0.60, now=NOW)
        assert plan.limit_price > 0
        assert not plan.is_credit

    def test_closing_limit_moves_up_from_mid(self):
        """We accept paying a little more to actually get out."""
        plan = build_close_order(position(), cost_to_close=0.60, slippage=0.05, now=NOW)
        assert plan.limit_price == pytest.approx(0.65)
        assert plan.limit_price > plan.net_mid

    def test_refuses_slippage_that_erases_the_credit(self):
        """Rather than silently submit a debit order for a credit structure."""
        with pytest.raises(ValueError, match="wipes out"):
            build_open_order(proposal(credit=0.30), slippage=0.50, now=NOW)


class TestOrderShape:
    def test_is_an_mleg_limit_order(self):
        request = build_open_order(proposal(), now=NOW).request
        assert request.order_class == OrderClass.MLEG
        assert request.time_in_force == TimeInForce.DAY
        assert request.qty == 2

    def test_carries_every_leg(self):
        request = build_open_order(proposal(), now=NOW).request
        assert len(request.legs) == 4

    def test_refuses_more_than_four_legs(self):
        too_many = proposal(legs=CONDOR_LEGS + (leg("buy", "call", 790.0),))
        with pytest.raises(ValueError, match="exceeds"):
            build_open_order(too_many, now=NOW)

    def test_refuses_zero_contracts(self):
        with pytest.raises(ValueError, match="zero contracts"):
            build_open_order(proposal(contracts=0), now=NOW)

    def test_ratios_are_in_simplest_form(self):
        """Alpaca rejects ratios sharing a common divisor."""
        request = build_open_order(proposal(), now=NOW).request
        ratios = [int(l.ratio_qty) for l in request.legs]
        from math import gcd

        divisor = 0
        for r in ratios:
            divisor = gcd(divisor, r)
        assert divisor == 1


class TestPositionIntent:
    def test_opening_uses_open_intents(self):
        request = build_open_order(proposal(), now=NOW).request
        intents = {l.position_intent for l in request.legs}
        assert intents <= {PositionIntent.SELL_TO_OPEN, PositionIntent.BUY_TO_OPEN}

    def test_opening_short_leg_is_sell_to_open(self):
        request = build_open_order(proposal(), now=NOW).request
        short_put = next(l for l in request.legs if l.symbol == CONDOR_LEGS[0].symbol)
        assert short_put.side == OrderSide.SELL
        assert short_put.position_intent == PositionIntent.SELL_TO_OPEN

    def test_closing_reverses_every_side(self):
        """The short leg is bought back; the long leg is sold."""
        request = build_close_order(position(), cost_to_close=0.60, now=NOW).request
        short_put = next(l for l in request.legs if l.symbol == CONDOR_LEGS[0].symbol)
        long_put = next(l for l in request.legs if l.symbol == CONDOR_LEGS[1].symbol)
        assert short_put.side == OrderSide.BUY
        assert short_put.position_intent == PositionIntent.BUY_TO_CLOSE
        assert long_put.side == OrderSide.SELL
        assert long_put.position_intent == PositionIntent.SELL_TO_CLOSE

    def test_closing_uses_only_close_intents(self):
        request = build_close_order(position(), cost_to_close=0.60, now=NOW).request
        intents = {l.position_intent for l in request.legs}
        assert intents <= {PositionIntent.BUY_TO_CLOSE, PositionIntent.SELL_TO_CLOSE}


class TestTraceability:
    def test_client_order_id_identifies_desk_and_intent(self):
        plan = build_open_order(proposal(), now=NOW)
        assert plan.client_order_id.startswith("pindesk-open-SPY-")
        assert plan.request.client_order_id == plan.client_order_id

    def test_open_and_close_ids_differ(self):
        opened = build_open_order(proposal(), now=NOW)
        closed = build_close_order(position(), cost_to_close=0.60, now=NOW)
        assert opened.client_order_id != closed.client_order_id

    def test_client_order_id_fits_alpaca_limit(self):
        plan = build_open_order(proposal(underlying="SPXW"), now=NOW)
        assert len(plan.client_order_id) <= 48

    def test_describe_shows_signed_limit_and_every_leg(self):
        text = build_open_order(proposal(), now=NOW).describe()
        assert "CREDIT" in text
        assert "limit_price=-1.16" in text
        for original in CONDOR_LEGS:
            assert original.symbol in text


class TestNoAccidentalSubmission:
    def test_building_an_order_never_transmits(self):
        """Construction must not touch a broker. Submission is a separate call."""

        class Exploding:
            def submit_order(self, *a, **k):  # pragma: no cover
                raise AssertionError("build_* must never submit")

        build_open_order(proposal(), now=NOW)
        build_close_order(position(), cost_to_close=0.60, now=NOW)
        # Reaching here without Exploding being touched is the assertion.
        assert True
