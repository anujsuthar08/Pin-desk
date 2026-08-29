"""Tests for the gamma map.

The sign conventions are the dangerous part of this module: gamma arrives from
Alpaca unsigned, and getting the dealer convention backwards would invert every
regime call the desk makes without raising an error anywhere. These pin it down.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from pindesk.gamma import (
    DEALER_SIGN,
    bs_gamma,
    classify_regime,
    flip_point,
    gex_by_strike,
    pin_strike,
    usable,
)


def make_chain(rows: list[dict]) -> pd.DataFrame:
    """Minimal chain frame with the columns the gamma module reads."""
    defaults = {
        "open_interest": 1000.0,
        "gamma": 0.01,
        "iv": 0.2,
        "dte": 7,
        "spot": 100.0,
        "strike": 100.0,
        "type": "call",
    }
    return pd.DataFrame([{**defaults, **row} for row in rows])


class TestBlackScholesGamma:
    def test_matches_closed_form_at_the_money(self):
        """ATM gamma has an analytic value we can check against by hand."""
        spot, strike, years, sigma, rate = 100.0, 100.0, 1.0, 0.2, 0.0
        d1 = (math.log(spot / strike) + (rate + 0.5 * sigma**2) * years) / (
            sigma * math.sqrt(years)
        )
        expected = (math.exp(-0.5 * d1**2) / math.sqrt(2 * math.pi)) / (
            spot * sigma * math.sqrt(years)
        )
        actual = bs_gamma(spot, np.array([strike]), np.array([years]), np.array([sigma]), rate)
        assert actual[0] == pytest.approx(expected, rel=1e-12)

    def test_peaks_near_the_money(self):
        """Gamma is largest at the money and decays either side of it."""
        strikes = np.array([80.0, 100.0, 120.0])
        gammas = bs_gamma(100.0, strikes, np.full(3, 0.1), np.full(3, 0.2))
        assert gammas[1] > gammas[0]
        assert gammas[1] > gammas[2]

    def test_always_positive(self):
        """Long-option gamma is unsigned; the dealer sign is applied elsewhere."""
        gammas = bs_gamma(
            100.0, np.array([50.0, 100.0, 200.0]), np.full(3, 0.5), np.full(3, 0.3)
        )
        assert (gammas > 0).all()

    def test_expiry_does_not_divide_by_zero(self):
        """0DTE rows must clamp rather than blow up."""
        result = bs_gamma(100.0, np.array([100.0]), np.array([0.0]), np.array([0.2]))
        assert np.isfinite(result).all()


class TestDealerSignConvention:
    def test_calls_add_and_puts_subtract(self):
        """Dealers assumed long calls, short puts."""
        assert DEALER_SIGN["call"] == 1.0
        assert DEALER_SIGN["put"] == -1.0

    def test_put_heavy_strike_is_negative_gamma(self):
        chain = make_chain(
            [
                {"type": "put", "strike": 100.0, "open_interest": 5000.0},
                {"type": "call", "strike": 100.0, "open_interest": 1000.0},
            ]
        )
        result = gex_by_strike(chain)
        assert result.loc[result["strike"] == 100.0, "gex"].iloc[0] < 0

    def test_call_heavy_strike_is_positive_gamma(self):
        chain = make_chain(
            [
                {"type": "call", "strike": 100.0, "open_interest": 5000.0},
                {"type": "put", "strike": 100.0, "open_interest": 1000.0},
            ]
        )
        result = gex_by_strike(chain)
        assert result.loc[result["strike"] == 100.0, "gex"].iloc[0] > 0

    def test_gex_scales_with_open_interest(self):
        small = gex_by_strike(make_chain([{"open_interest": 1000.0}]))["gex"].iloc[0]
        large = gex_by_strike(make_chain([{"open_interest": 2000.0}]))["gex"].iloc[0]
        assert large == pytest.approx(2 * small)


class TestUsableFiltering:
    def test_drops_rows_missing_either_input(self):
        """OI and gamma come from different endpoints; only the overlap is usable."""
        chain = make_chain(
            [
                {"open_interest": 100.0, "gamma": 0.01},  # keep
                {"open_interest": None, "gamma": 0.01},  # no OI
                {"open_interest": 100.0, "gamma": None},  # no gamma
                {"open_interest": 0.0, "gamma": 0.01},  # zero OI carries no exposure
                {"open_interest": 100.0, "gamma": 0.01, "iv": None},  # no IV
            ]
        )
        assert len(usable(chain)) == 1


class TestFlipPoint:
    def test_interpolates_a_known_crossing(self):
        """A profile crossing zero at exactly 100 must return 100."""
        spots = np.linspace(90.0, 110.0, 41)
        profile = pd.DataFrame({"spot": spots, "gex": spots - 100.0})
        assert flip_point(profile) == pytest.approx(100.0, abs=1e-9)

    def test_returns_none_when_no_crossing(self):
        profile = pd.DataFrame({"spot": [90.0, 100.0, 110.0], "gex": [1.0, 2.0, 3.0]})
        assert flip_point(profile) is None

    def test_returns_none_on_empty(self):
        assert flip_point(pd.DataFrame(columns=["spot", "gex"])) is None

    def test_picks_crossing_nearest_the_middle(self):
        """Books can cross zero more than once; the near one governs today."""
        spots = np.array([90.0, 95.0, 100.0, 105.0, 110.0])
        gex = np.array([-1.0, 1.0, 1.0, -1.0, -1.0])
        result = flip_point(pd.DataFrame({"spot": spots, "gex": gex}))
        assert result == pytest.approx(102.5)


class TestRegime:
    def test_above_flip_is_positive_gamma(self):
        assert classify_regime(105.0, 100.0) == "positive_gamma"

    def test_below_flip_is_negative_gamma(self):
        assert classify_regime(95.0, 100.0) == "negative_gamma"

    def test_unknown_without_a_flip(self):
        assert classify_regime(100.0, None) == "unknown"


class TestPinStrike:
    def test_picks_heaviest_positive_strike(self):
        by_strike = pd.DataFrame(
            {
                "strike": [98.0, 100.0, 102.0],
                "gex": [1.0, 5.0, 2.0],
                "open_interest": [10.0, 10.0, 10.0],
            }
        )
        assert pin_strike(by_strike, spot=100.0) == 100.0

    def test_ignores_strikes_outside_the_window(self):
        """A huge strike far from spot is not where hedging pins price today."""
        by_strike = pd.DataFrame(
            {"strike": [100.0, 200.0], "gex": [1.0, 99.0], "open_interest": [10.0, 10.0]}
        )
        assert pin_strike(by_strike, spot=100.0, window=0.05) == 100.0

    def test_ignores_negative_gamma_strikes(self):
        by_strike = pd.DataFrame(
            {"strike": [99.0, 101.0], "gex": [-9.0, 1.0], "open_interest": [10.0, 10.0]}
        )
        assert pin_strike(by_strike, spot=100.0) == 101.0

    def test_returns_none_when_nothing_qualifies(self):
        by_strike = pd.DataFrame(
            {"strike": [100.0], "gex": [-1.0], "open_interest": [10.0]}
        )
        assert pin_strike(by_strike, spot=100.0) is None
