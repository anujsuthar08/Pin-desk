"""Alpaca client construction.

Open interest and the greeks live on different Alpaca surfaces: OI is a field
on the *trading* API's option-contracts endpoint, while gamma and IV come from
the *market data* option snapshot. A gamma map needs both, so we build both.
"""

from __future__ import annotations

from dataclasses import dataclass

from alpaca.data.historical.option import OptionHistoricalDataClient
from alpaca.data.historical.stock import StockHistoricalDataClient
from alpaca.trading.client import TradingClient

from .config import credentials


@dataclass(frozen=True)
class Clients:
    trading: TradingClient
    options: OptionHistoricalDataClient
    stocks: StockHistoricalDataClient


def build_clients() -> Clients:
    key, secret = credentials()
    return Clients(
        trading=TradingClient(key, secret, paper=True),
        options=OptionHistoricalDataClient(key, secret),
        stocks=StockHistoricalDataClient(key, secret),
    )
