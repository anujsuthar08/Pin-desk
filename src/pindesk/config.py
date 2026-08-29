"""Static configuration. No secrets here — those come from .env."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = REPO_ROOT / "data"
CHAIN_DIR = DATA_DIR / "chains"

# Index ETFs only. Dealer-positioning analysis is meaningful where open
# interest is deep and broadly held; on single names it is noisy and
# idiosyncratic, and it drags in earnings risk we do not want.
UNDERLYINGS = ("SPY", "QQQ", "IWM")

# We record a window wide enough to see the whole near-term gamma structure,
# not just the expiries we intend to trade.
DTE_MIN = 0
DTE_MAX = 45

# Strikes beyond this fraction away from spot carry negligible gamma and
# only inflate the payload.
STRIKE_BAND = 0.15

# The snapshot endpoint caps symbols per request; chunk conservatively.
SNAPSHOT_CHUNK = 100


def credentials() -> tuple[str, str]:
    key = os.getenv("ALPACA_API_KEY", "").strip()
    secret = os.getenv("ALPACA_SECRET_KEY", "").strip()
    if not key or not secret:
        raise SystemExit(
            "ALPACA_API_KEY / ALPACA_SECRET_KEY are not set.\n"
            "Copy .env.example to .env and fill in your paper-account keys."
        )
    return key, secret
