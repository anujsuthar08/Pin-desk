"""Tests for the risk kernel.

A gate that never fires is decoration. Each test here forces one specific gate
to refuse, so the veto log in the demo is backed by rules that provably work
rather than rules that merely exist.
"""

from __future__ import annotations

import datetime as dt

import pytest

from pindesk.risk import (
    GATES,
    BookState,
    Verdict,
    evaluate,
)
from pindesk.strategy import Leg, Proposal

NOW = dt.datetime(2026, 8, 27, 12, 0, 0)
NAV = 100_000.0


def leg(
    side: str,
    option_type: str,
    strike: float,
    mid: float = 1.00,
    oi: float = 10_000,
    bid: float | None = None,
    ask: float | None = None,
) -> Leg:
    return Leg(
        symbol=f"TEST{strike:.0f}{option_type[0].upper()}",
        side=side,
        option_type=option_type,
        strike=strike,
        mid=mid,
        delta=0.18 if option_type == "call" else -0.18,
        open_interest=oi,
        bid=bid if bid is not None else mid * 0.95,
        ask=ask if ask is not None else mid * 1.05,
    )


def condor(**overrides) -> Proposal:
    """A healthy iron condor that passes every gate, for one field at a time."""
    defaults = dict(
        underlying="SPY",
        structure="iron_condor",
        expiration="2026-09-04",
        dte=8,
        legs=(
            leg("sell", "put", 760.0, mid=1.50),
            leg("buy", "put", 755.0, mid=0.95),
            leg("sell", "call", 783.0, mid=1.20),
            leg("buy", "call", 788.0, mid=0.45),
        ),
        credit=1.30,
        max_loss=3.70,
        contracts=2,
        spot=772.0,
        pin=780.0,
        flip=768.0,
        regime="positive_gamma",
        rationale="test",
        notes=(),
    )
    return Proposal(**{**defaults, **overrides})


def vetoed_rules(verdict: Verdict) -> set[str]:
    return {v.rule for v in verdict.vetoes}


class TestHealthyProposal:
    def test_clean_condor_is_approved(self):
        verdict = evaluate(condor(), BookState(nav=NAV), NOW)
        assert verdict.approved, f"unexpected vetoes: {verdict.vetoes}"
        assert verdict.vetoes == ()

    def test_every_gate_actually_ran(self):
        verdict = evaluate(condor(), BookState(nav=NAV), NOW)
        assert verdict.checked == len(GATES)

    def test_standing_down_is_not_an_approval(self):
        """No proposal must never read as a green light."""
        verdict = evaluate(None, BookState(nav=NAV), NOW)
        assert not verdict.approved
        assert verdict.proposal is None


class TestRegimeGate:
    def test_refuses_negative_gamma(self):
        verdict = evaluate(condor(regime="negative_gamma"), BookState(nav=NAV), NOW)
        assert "regime" in vetoed_rules(verdict)
        assert not verdict.approved

    def test_refuses_unknown_regime(self):
        verdict = evaluate(condor(regime="unknown"), BookState(nav=NAV), NOW)
        assert "regime" in vetoed_rules(verdict)


class TestDefinedRiskGate:
    def test_refuses_uncovered_short_call(self):
        """The gate that makes unbounded loss structurally impossible."""
        naked = condor(
            legs=(
                leg("sell", "call", 783.0, mid=1.20),
                leg("sell", "put", 760.0, mid=1.50),
            )
        )
        verdict = evaluate(naked, BookState(nav=NAV), NOW)
        assert "defined_risk" in vetoed_rules(verdict)

    def test_refuses_more_shorts_than_longs(self):
        ratioed = condor(
            legs=(
                leg("sell", "put", 760.0, mid=1.50),
                leg("sell", "put", 758.0, mid=1.40),
                leg("buy", "put", 755.0, mid=0.95),
            )
        )
        verdict = evaluate(ratioed, BookState(nav=NAV), NOW)
        assert "defined_risk" in vetoed_rules(verdict)


class TestPositionSizeGate:
    def test_refuses_oversized_position(self):
        """1% of a $100k account is $1,000; this asks for far more."""
        verdict = evaluate(condor(contracts=50), BookState(nav=NAV), NOW)
        assert "position_size" in vetoed_rules(verdict)

    def test_refuses_zero_contracts(self):
        verdict = evaluate(condor(contracts=0), BookState(nav=NAV), NOW)
        assert "position_size" in vetoed_rules(verdict)

    def test_allows_position_exactly_at_cap(self):
        """$1,000 cap, $370 risk per spread -> 2 contracts is $740, inside it."""
        verdict = evaluate(condor(contracts=2), BookState(nav=NAV), NOW)
        assert "position_size" not in vetoed_rules(verdict)


class TestPortfolioRiskGate:
    def test_refuses_when_book_is_already_full(self):
        """6% cap on $100k is $6,000; $5,900 is already on."""
        book = BookState(nav=NAV, open_risk=5_900.0)
        verdict = evaluate(condor(), book, NOW)
        assert "portfolio_risk" in vetoed_rules(verdict)

    def test_allows_when_book_has_room(self):
        book = BookState(nav=NAV, open_risk=1_000.0)
        verdict = evaluate(condor(), book, NOW)
        assert "portfolio_risk" not in vetoed_rules(verdict)


class TestConcentrationGate:
    def test_refuses_third_position_in_same_underlying(self):
        book = BookState(nav=NAV, positions_by_underlying={"SPY": 2})
        verdict = evaluate(condor(underlying="SPY"), book, NOW)
        assert "concentration" in vetoed_rules(verdict)

    def test_allows_first_position_in_a_different_underlying(self):
        book = BookState(nav=NAV, positions_by_underlying={"SPY": 2})
        verdict = evaluate(condor(underlying="QQQ"), book, NOW)
        assert "concentration" not in vetoed_rules(verdict)


class TestCreditQualityGate:
    def test_refuses_premium_too_thin_for_the_risk(self):
        """$0.20 credit on a $5 wide spread is 4% — nowhere near the floor."""
        verdict = evaluate(
            condor(credit=0.20, max_loss=4.80), BookState(nav=NAV), NOW
        )
        assert "credit_quality" in vetoed_rules(verdict)

    def test_allows_healthy_credit_ratio(self):
        verdict = evaluate(
            condor(credit=1.30, max_loss=3.70), BookState(nav=NAV), NOW
        )
        assert "credit_quality" not in vetoed_rules(verdict)


class TestLiquidityGate:
    def test_refuses_thin_open_interest(self):
        thin = condor(
            legs=(
                leg("sell", "put", 760.0, mid=1.50, oi=10),
                leg("buy", "put", 755.0, mid=0.95),
                leg("sell", "call", 783.0, mid=1.20),
                leg("buy", "call", 788.0, mid=0.45),
            )
        )
        verdict = evaluate(thin, BookState(nav=NAV), NOW)
        assert "liquidity" in vetoed_rules(verdict)

    def test_refuses_wide_bid_ask(self):
        """A 50%-of-mid spread means the modelled credit is fiction."""
        wide = condor(
            legs=(
                leg("sell", "put", 760.0, mid=1.00, bid=0.70, ask=1.30),
                leg("buy", "put", 755.0, mid=0.95),
                leg("sell", "call", 783.0, mid=1.20),
                leg("buy", "call", 788.0, mid=0.45),
            )
        )
        verdict = evaluate(wide, BookState(nav=NAV), NOW)
        assert "liquidity" in vetoed_rules(verdict)


class TestTenorGate:
    def test_refuses_zero_dte(self):
        verdict = evaluate(condor(dte=0), BookState(nav=NAV), NOW)
        assert "tenor" in vetoed_rules(verdict)

    def test_refuses_too_far_out(self):
        verdict = evaluate(condor(dte=45), BookState(nav=NAV), NOW)
        assert "tenor" in vetoed_rules(verdict)


class TestDataFreshnessGate:
    def test_refuses_expiration_in_the_past(self):
        stale = condor(expiration="2026-08-20")
        verdict = evaluate(stale, BookState(nav=NAV), NOW)
        assert "data_freshness" in vetoed_rules(verdict)


class TestSanityGate:
    def test_refuses_builder_flagged_structure(self):
        verdict = evaluate(
            condor(notes=("credit exceeds width; pricing is implausible",)),
            BookState(nav=NAV),
            NOW,
        )
        assert "sanity" in vetoed_rules(verdict)

    def test_refuses_non_positive_credit(self):
        verdict = evaluate(condor(credit=-0.10), BookState(nav=NAV), NOW)
        assert "sanity" in vetoed_rules(verdict)


class TestVetoLog:
    def test_records_every_failing_gate_not_just_the_first(self):
        """The log's value is in showing how badly a trade failed, not that it did."""
        awful = condor(regime="negative_gamma", contracts=50, dte=90, credit=0.05)
        verdict = evaluate(awful, BookState(nav=NAV), NOW)
        assert len(verdict.vetoes) >= 4
        assert {"regime", "position_size", "tenor", "credit_quality"} <= vetoed_rules(
            verdict
        )

    def test_every_veto_carries_the_number_that_failed(self):
        """A rule name alone does not explain a refusal; the detail must too."""
        verdict = evaluate(condor(contracts=50), BookState(nav=NAV), NOW)
        for veto in verdict.vetoes:
            assert veto.detail
            assert any(ch.isdigit() for ch in veto.detail)


class TestDuplicateGate:
    """Caught in a live cycle: the desk re-opened the same QQQ condor it was
    already holding. Each position passed every other gate on its own, and the
    concentration cap of 2 permitted it, so the book silently doubled the same
    bet on the second cycle of the session."""

    def test_refuses_same_underlying_and_expiration(self):
        book = BookState(nav=NAV, open_expirations={"SPY": {"2026-09-04"}})
        verdict = evaluate(condor(underlying="SPY", expiration="2026-09-04"), book, NOW)
        assert "duplicate" in vetoed_rules(verdict)
        assert not verdict.approved

    def test_allows_a_different_expiration_on_the_same_underlying(self):
        """Two positions in one underlying are fine if they are different bets."""
        book = BookState(nav=NAV, open_expirations={"SPY": {"2026-09-04"}})
        verdict = evaluate(condor(underlying="SPY", expiration="2026-09-11"), book, NOW)
        assert "duplicate" not in vetoed_rules(verdict)

    def test_allows_same_expiration_on_a_different_underlying(self):
        book = BookState(nav=NAV, open_expirations={"SPY": {"2026-09-04"}})
        verdict = evaluate(condor(underlying="QQQ", expiration="2026-09-04"), book, NOW)
        assert "duplicate" not in vetoed_rules(verdict)

    def test_empty_book_permits_everything(self):
        verdict = evaluate(condor(), BookState(nav=NAV), NOW)
        assert "duplicate" not in vetoed_rules(verdict)

    def test_missing_open_expirations_does_not_crash(self):
        """BookState built without the field must not raise."""
        book = BookState(nav=NAV, positions_by_underlying={"SPY": 1})
        verdict = evaluate(condor(), book, NOW)
        assert "duplicate" not in vetoed_rules(verdict)


class TestFlipMarginGate:
    """Being on the right side of the flip is not the same as being clear of it.

    Observed live: SPY read positive_gamma at 0.009% above the flip, then
    crossed to negative within a day. gate_regime passed it happily.
    """

    def test_refuses_a_knife_edge_margin(self):
        """The real case: 770.70 spot against a 770.63 flip."""
        verdict = evaluate(condor(spot=770.70, flip=770.63), BookState(nav=NAV), NOW)
        assert "flip_margin" in vetoed_rules(verdict)
        assert not verdict.approved

    def test_allows_a_comfortable_margin(self):
        """QQQ's observed +1.2% is a decided regime."""
        verdict = evaluate(condor(spot=719.84, flip=711.24), BookState(nav=NAV), NOW)
        assert "flip_margin" not in vetoed_rules(verdict)

    def test_refuses_spot_below_the_flip(self):
        verdict = evaluate(condor(spot=770.0, flip=772.0), BookState(nav=NAV), NOW)
        assert "flip_margin" in vetoed_rules(verdict)

    def test_refuses_a_missing_flip(self):
        verdict = evaluate(condor(flip=None), BookState(nav=NAV), NOW)
        assert "flip_margin" in vetoed_rules(verdict)

    def test_boundary_is_inclusive_of_the_minimum(self):
        """Exactly at the floor passes; a hair under does not."""
        from pindesk.risk import MIN_FLIP_MARGIN_PCT

        spot = 1000.0
        at_floor = spot * (1 - MIN_FLIP_MARGIN_PCT)
        assert "flip_margin" not in vetoed_rules(
            evaluate(condor(spot=spot, flip=at_floor), BookState(nav=NAV), NOW)
        )
        assert "flip_margin" in vetoed_rules(
            evaluate(condor(spot=spot, flip=at_floor + 0.5), BookState(nav=NAV), NOW)
        )

    def test_is_independent_of_the_regime_gate(self):
        """A wrong-side proposal trips both, and the log shows both reasons."""
        verdict = evaluate(
            condor(spot=770.0, flip=772.0, regime="negative_gamma"),
            BookState(nav=NAV),
            NOW,
        )
        assert {"regime", "flip_margin"} <= vetoed_rules(verdict)
