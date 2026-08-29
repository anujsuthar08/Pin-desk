"""Tests for position management.

The exit rules decide what the week's P&L actually is — a strategy that opens
well and exits badly is a losing strategy. Each test forces one rule to fire,
and the pricing tests pin down the conservative marking that the stop depends
on being correct.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from pindesk.exits import (
    COMPETITION_FLATTEN_DATE,
    RULES,
    Position,
    cost_to_close,
    evaluate_exit,
    realised_pnl,
)
from pindesk.strategy import Leg

TODAY = dt.date(2026, 8, 31)


def leg(side: str, option_type: str, strike: float, mid: float) -> Leg:
    return Leg(
        symbol=f"SPY{strike:.0f}{option_type[0].upper()}",
        side=side,
        option_type=option_type,
        strike=strike,
        mid=mid,
        delta=0.18 if option_type == "call" else -0.18,
        open_interest=10_000,
        bid=mid * 0.95,
        ask=mid * 1.05,
    )


def position(**overrides) -> Position:
    defaults = dict(
        underlying="SPY",
        structure="iron_condor",
        expiration="2026-09-11",
        legs=(
            leg("sell", "put", 760.0, 1.50),
            leg("buy", "put", 755.0, 0.95),
            leg("sell", "call", 783.0, 1.20),
            leg("buy", "call", 788.0, 0.45),
        ),
        entry_credit=1.30,
        contracts=2,
        opened_on=dt.date(2026, 8, 28),
    )
    return Position(**{**defaults, **overrides})


def chain_at(prices: dict[str, tuple[float, float]]) -> pd.DataFrame:
    """Chain frame carrying (bid, ask) for each leg symbol."""
    return pd.DataFrame(
        [
            {"symbol": symbol, "bid": bid, "ask": ask}
            for symbol, (bid, ask) in prices.items()
        ]
    )


def chain_for_cost(target_cost: float, long_bid: float = 0.10) -> pd.DataFrame:
    """Quotes engineered so the structure costs exactly `target_cost` to close.

    Quoting all four legs identically would net to zero, since the two longs
    cancel the two shorts. Cost to close is (short asks) - (long bids), so the
    shorts are solved for a given long bid.
    """
    short_ask = (target_cost + 2 * long_bid) / 2
    return chain_at(
        {
            "SPY760P": (short_ask * 0.95, short_ask),
            "SPY783C": (short_ask * 0.95, short_ask),
            "SPY755P": (long_bid, long_bid * 1.05),
            "SPY788C": (long_bid, long_bid * 1.05),
        }
    )


# Entry credit is $1.30, so: profit target fires at <= $0.65, stop at >= $2.60.
COST_NEUTRAL = 1.00  # between both thresholds — nothing should fire
COST_AT_TARGET = 0.50
COST_AT_STOP = 2.80


def fired(decision) -> set[str]:
    return {s.rule for s in decision.signals}


class TestCostToClose:
    def test_prices_against_us_not_at_mid(self):
        """Shorts bought back at ask, longs sold at bid — the unflattering side."""
        chain = chain_at(
            {
                "SPY760P": (0.40, 0.60),
                "SPY755P": (0.20, 0.30),
                "SPY783C": (0.50, 0.70),
                "SPY788C": (0.10, 0.20),
            }
        )
        cost, notes = cost_to_close(position(), chain)
        # shorts at ask (0.60 + 0.70), longs at bid (0.20 + 0.10)
        assert cost == pytest.approx(0.60 + 0.70 - 0.20 - 0.10)
        assert notes == ()

    def test_falls_back_to_entry_mark_when_quote_is_missing(self):
        """A vanished contract must not silently price as zero."""
        chain = chain_at({"SPY760P": (0.40, 0.60)})
        cost, notes = cost_to_close(position(), chain)
        assert len(notes) == 3
        assert cost != 0.0

    def test_handles_nan_quotes(self):
        chain = chain_at(
            {
                "SPY760P": (float("nan"), float("nan")),
                "SPY755P": (0.20, 0.30),
                "SPY783C": (0.50, 0.70),
                "SPY788C": (0.10, 0.20),
            }
        )
        _, notes = cost_to_close(position(), chain)
        assert any("no quote" in n for n in notes)


class TestRealisedPnl:
    def test_profit_when_cheaper_to_close_than_credit(self):
        pnl = realised_pnl(position(entry_credit=1.30, contracts=2), close_cost=0.50)
        assert pnl == pytest.approx((1.30 - 0.50) * 2 * 100)
        assert pnl > 0

    def test_loss_when_dearer_to_close_than_credit(self):
        pnl = realised_pnl(position(entry_credit=1.30, contracts=2), close_cost=2.60)
        assert pnl < 0

    def test_scales_with_contract_count(self):
        one = realised_pnl(position(contracts=1), 0.50)
        three = realised_pnl(position(contracts=3), 0.50)
        assert three == pytest.approx(3 * one)


class TestProfitTarget:
    def test_fires_at_half_the_credit(self):
        """$1.30 credit, closeable at $0.60 — 54% captured, past the 50% target."""
        decision = evaluate_exit(position(), chain_for_cost(COST_AT_TARGET), 772.0, "positive_gamma", TODAY)
        assert "profit_target" in fired(decision)
        assert decision.should_close
        assert decision.pnl > 0

    def test_does_not_fire_when_barely_profitable(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert "profit_target" not in fired(decision)


class TestStopLoss:
    def test_fires_at_twice_the_credit(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_AT_STOP), 772.0, "positive_gamma", TODAY)
        assert "stop_loss" in fired(decision)
        assert decision.urgent
        assert decision.pnl < 0

    def test_does_not_fire_inside_the_stop(self):
        decision = evaluate_exit(position(), chain_for_cost(2.00), 772.0, "positive_gamma", TODAY)
        assert "stop_loss" not in fired(decision)


class TestTimeStop:
    def test_fires_inside_the_dte_floor(self):
        near = position(expiration="2026-09-01")  # 1 DTE from TODAY
        decision = evaluate_exit(near, chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert "time_stop" in fired(decision)

    def test_urgent_at_or_past_expiry(self):
        expired = position(expiration="2026-08-31")  # 0 DTE
        decision = evaluate_exit(expired, chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert decision.urgent

    def test_does_not_fire_with_room_left(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert "time_stop" not in fired(decision)


class TestRegimeFlip:
    def test_closes_when_gamma_turns_negative(self):
        """The signal that opened the position has reversed."""
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "negative_gamma", TODAY)
        assert "regime_flip" in fired(decision)
        assert decision.urgent

    def test_closes_on_unknown_regime(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "unknown", TODAY)
        assert "regime_flip" in fired(decision)

    def test_holds_while_regime_stands(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert "regime_flip" not in fired(decision)


class TestShortStrikeBreach:
    def test_fires_when_spot_breaks_the_short_put(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 759.0, "positive_gamma", TODAY)
        assert "short_strike_breach" in fired(decision)
        assert decision.urgent

    def test_fires_when_spot_breaks_the_short_call(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 784.0, "positive_gamma", TODAY)
        assert "short_strike_breach" in fired(decision)

    def test_holds_inside_the_short_strikes(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert "short_strike_breach" not in fired(decision)

    def test_fires_exactly_at_the_strike(self):
        """At the strike is already through it, not still inside."""
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 760.0, "positive_gamma", TODAY)
        assert "short_strike_breach" in fired(decision)


class TestCompetitionDeadline:
    def test_flattens_on_the_deadline(self):
        decision = evaluate_exit(
            position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", COMPETITION_FLATTEN_DATE
        )
        assert "competition_deadline" in fired(decision)
        assert decision.urgent

    def test_flattens_after_the_deadline(self):
        later = COMPETITION_FLATTEN_DATE + dt.timedelta(days=1)
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", later)
        assert "competition_deadline" in fired(decision)

    def test_silent_before_the_deadline(self):
        earlier = COMPETITION_FLATTEN_DATE - dt.timedelta(days=2)
        decision = evaluate_exit(
            position(expiration="2026-09-11"),
            chain_for_cost(COST_NEUTRAL),
            772.0,
            "positive_gamma",
            earlier,
        )
        assert "competition_deadline" not in fired(decision)


class TestHoldAndLogging:
    def test_healthy_position_is_held(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert not decision.should_close
        assert decision.signals == ()
        assert "HOLD" in decision.summary

    def test_every_rule_runs(self):
        decision = evaluate_exit(position(), chain_for_cost(COST_NEUTRAL), 772.0, "positive_gamma", TODAY)
        assert decision.checked == len(RULES)

    def test_records_all_firing_rules_not_just_the_first(self):
        """A breached, regime-flipped, stopped-out position should say so three times."""
        decision = evaluate_exit(position(), chain_for_cost(COST_AT_STOP), 759.0, "negative_gamma", TODAY)
        assert {"regime_flip", "short_strike_breach", "stop_loss"} <= fired(decision)
        assert len(decision.signals) >= 3
