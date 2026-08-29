"""Fetch and join one underlying's option chain into a flat table.

The join is the whole point: contracts give us open interest, snapshots give
us gamma, and dealer gamma exposure is the product of the two.
"""

from __future__ import annotations

import datetime as dt
from typing import Any, Iterable, Iterator

import pandas as pd
from alpaca.data.requests import OptionSnapshotRequest, StockLatestTradeRequest
from alpaca.trading.requests import GetOptionContractsRequest

from .client import Clients
from .config import DTE_MAX, DTE_MIN, SNAPSHOT_CHUNK, STRIKE_BAND


def _chunks(items: list[str], size: int) -> Iterator[list[str]]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def spot_price(clients: Clients, underlying: str) -> float:
    req = StockLatestTradeRequest(symbol_or_symbols=underlying)
    return float(clients.stocks.get_stock_latest_trade(req)[underlying].price)


def fetch_contracts(
    clients: Clients,
    underlying: str,
    spot: float,
    today: dt.date | None = None,
) -> list[dict[str, Any]]:
    """Page through the contracts endpoint. This is where open_interest lives."""
    today = today or dt.date.today()
    request = GetOptionContractsRequest(
        underlying_symbols=[underlying],
        expiration_date_gte=today + dt.timedelta(days=DTE_MIN),
        expiration_date_lte=today + dt.timedelta(days=DTE_MAX),
        strike_price_gte=str(round(spot * (1 - STRIKE_BAND), 2)),
        strike_price_lte=str(round(spot * (1 + STRIKE_BAND), 2)),
        limit=10_000,
    )

    rows: list[dict[str, Any]] = []
    page_token = None
    while True:
        request.page_token = page_token
        response = clients.trading.get_option_contracts(request)
        for c in response.option_contracts or []:
            rows.append(
                {
                    "symbol": c.symbol,
                    "underlying": c.underlying_symbol,
                    "expiration": c.expiration_date,
                    "type": getattr(c.type, "value", c.type),
                    "strike": _as_float(c.strike_price),
                    "open_interest": _as_float(c.open_interest),
                    "open_interest_date": c.open_interest_date,
                    "close_price": _as_float(c.close_price),
                }
            )
        page_token = response.next_page_token
        if not page_token:
            return rows


def fetch_snapshots(clients: Clients, symbols: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Greeks, IV and the current quote. Free tier is 15-minute delayed."""
    out: dict[str, dict[str, Any]] = {}
    for batch in _chunks(list(symbols), SNAPSHOT_CHUNK):
        req = OptionSnapshotRequest(symbol_or_symbols=batch)
        for symbol, snap in (clients.options.get_option_snapshot(req) or {}).items():
            if snap is None:
                continue
            greeks = getattr(snap, "greeks", None)
            quote = getattr(snap, "latest_quote", None)
            out[symbol] = {
                "iv": _as_float(getattr(snap, "implied_volatility", None)),
                "delta": _as_float(getattr(greeks, "delta", None)),
                "gamma": _as_float(getattr(greeks, "gamma", None)),
                "theta": _as_float(getattr(greeks, "theta", None)),
                "vega": _as_float(getattr(greeks, "vega", None)),
                "rho": _as_float(getattr(greeks, "rho", None)),
                "bid": _as_float(getattr(quote, "bid_price", None)),
                "ask": _as_float(getattr(quote, "ask_price", None)),
                "quote_ts": getattr(quote, "timestamp", None),
            }
    return out


def build_chain(clients: Clients, underlying: str) -> pd.DataFrame:
    """One row per contract, with everything the gamma map needs."""
    spot = spot_price(clients, underlying)
    contracts = fetch_contracts(clients, underlying, spot)
    if not contracts:
        return pd.DataFrame()

    frame = pd.DataFrame(contracts)
    snaps = fetch_snapshots(clients, frame["symbol"])
    frame = frame.join(pd.DataFrame.from_dict(snaps, orient="index"), on="symbol")

    # Normalise dates to ISO strings at the boundary. The API hands back
    # datetime.date objects while a CSV round-trip yields strings, and every
    # downstream comparison is against a string — so without this, live data
    # silently matches zero rows while recorded data works perfectly.
    for column in ("expiration", "open_interest_date"):
        frame[column] = frame[column].map(
            lambda v: v.isoformat() if hasattr(v, "isoformat") else v
        )

    frame["spot"] = spot
    frame["mid"] = (frame["bid"] + frame["ask"]) / 2
    frame["captured_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    frame["dte"] = (
        pd.to_datetime(frame["expiration"]) - pd.Timestamp(dt.date.today())
    ).dt.days
    return frame.sort_values(["expiration", "strike", "type"]).reset_index(drop=True)
