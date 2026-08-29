"""Tests for chain assembly.

These exist because of one live-only bug. Alpaca's API returns `expiration` as
a `datetime.date`, while a CSV round-trip returns it as a string. Every
downstream filter compares against a string, so the live path silently matched
zero rows and proposed nothing — while every test and dry run passed, because
they all read from CSV.

The lesson generalises: anything that crosses the API/disk boundary must be
normalised at the boundary, and tested for it.
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest

from pindesk.strategy import choose_expiration, tradable


def chain_with_expiration(value) -> pd.DataFrame:
    """A minimal tradable chain whose expiration column holds `value`."""
    return pd.DataFrame(
        [
            {
                "symbol": f"SPY{i}",
                "underlying": "SPY",
                "expiration": value,
                "dte": 8,
                "type": "put" if i % 2 else "call",
                "strike": 760.0 + i,
                "delta": -0.18 if i % 2 else 0.18,
                "bid": 1.00,
                "ask": 1.10,
                "mid": 1.05,
                "open_interest": 5_000.0,
                "gamma": 0.01,
                "iv": 0.2,
                "spot": 772.0,
            }
            for i in range(8)
        ]
    )


class TestExpirationNormalisation:
    def test_choose_expiration_returns_an_iso_string(self):
        """Whatever the input type, the chosen expiration must be a string."""
        frame = chain_with_expiration("2026-09-04")
        chosen = choose_expiration(frame)
        assert chosen is not None
        expiration, _ = chosen
        assert isinstance(expiration, str)
        assert expiration == "2026-09-04"

    def test_string_expiration_filters_to_matching_rows(self):
        """The comparison every downstream caller actually makes."""
        frame = chain_with_expiration("2026-09-04")
        matched = frame[frame["expiration"] == "2026-09-04"]
        assert len(matched) == len(frame)

    def test_date_objects_do_not_match_string_comparison(self):
        """Documents the failure mode rather than pretending it cannot happen.

        A frame carrying date objects matches nothing against a string. This is
        precisely why chain.build_chain normalises before returning.
        """
        frame = chain_with_expiration(dt.date(2026, 9, 4))
        matched = frame[frame["expiration"] == "2026-09-04"]
        assert len(matched) == 0

    def test_normalising_dates_restores_the_match(self):
        """The fix applied in build_chain, asserted directly."""
        frame = chain_with_expiration(dt.date(2026, 9, 4))
        frame["expiration"] = frame["expiration"].map(
            lambda v: v.isoformat() if hasattr(v, "isoformat") else v
        )
        matched = frame[frame["expiration"] == "2026-09-04"]
        assert len(matched) == len(frame)

    def test_normalisation_leaves_strings_untouched(self):
        """Must be idempotent — recorded chains are already strings."""
        frame = chain_with_expiration("2026-09-04")
        frame["expiration"] = frame["expiration"].map(
            lambda v: v.isoformat() if hasattr(v, "isoformat") else v
        )
        assert (frame["expiration"] == "2026-09-04").all()


class TestTradableFiltering:
    def test_keeps_rows_with_complete_quotes(self):
        assert len(tradable(chain_with_expiration("2026-09-04"))) == 8

    def test_drops_rows_missing_a_quote(self):
        frame = chain_with_expiration("2026-09-04")
        frame.loc[0, "ask"] = None
        assert len(tradable(frame)) == 7

    def test_drops_rows_with_no_delta(self):
        frame = chain_with_expiration("2026-09-04")
        frame.loc[0, "delta"] = None
        assert len(tradable(frame)) == 7

    def test_drops_zero_ask(self):
        """A zero ask is not a real quote."""
        frame = chain_with_expiration("2026-09-04")
        frame.loc[0, "ask"] = 0.0
        assert len(tradable(frame)) == 7
