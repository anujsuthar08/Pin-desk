"""Dealer gamma exposure: the map the whole desk trades off.

Market makers are, on the usual simplifying assumption, long call open
interest and short put open interest. Being long gamma means hedging *against*
price — selling strength, buying weakness — which dampens moves. Being short
gamma means hedging *with* price, which amplifies them. Aggregate that across
the chain and two things fall out:

  * the **flip point** — the spot price where net dealer gamma crosses zero,
    separating the dampening regime from the amplifying one;
  * the **pin** — the strike carrying the heaviest positive gamma, which price
    tends to gravitate toward while dealers are long.

Alpaca reports gamma unsigned (positive for calls and puts alike), so the
dealer sign convention is applied here rather than taken from the feed.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# Dealers assumed long calls, short puts. This is the standard public-GEX
# convention; it is an assumption about positioning, not a measured fact.
DEALER_SIGN = {"call": 1.0, "put": -1.0}

CONTRACT_MULTIPLIER = 100
# Scales raw gamma into "dollars of hedging per 1% move in spot".
PERCENT_MOVE = 0.01
RISK_FREE_RATE = 0.04
# Options expiring today have no meaningful gamma surface left to model.
MIN_YEARS_TO_EXPIRY = 1 / 365


def usable(chain: pd.DataFrame) -> pd.DataFrame:
    """Rows carrying everything GEX needs.

    Open interest and gamma arrive from different Alpaca endpoints and neither
    is complete, so the intersection — not either column alone — is the real
    sample size.
    """
    keep = (
        chain["open_interest"].notna()
        & (chain["open_interest"] > 0)
        & chain["gamma"].notna()
        & chain["iv"].notna()
        & (chain["iv"] > 0)
    )
    return chain.loc[keep].copy()


def _dollar_gamma(gamma: np.ndarray, oi: np.ndarray, spot: float) -> np.ndarray:
    return gamma * oi * CONTRACT_MULTIPLIER * (spot**2) * PERCENT_MOVE


def gex_by_strike(chain: pd.DataFrame, max_dte: int | None = None) -> pd.DataFrame:
    """Dealer gamma per strike, at the spot actually observed.

    This is the descriptive view — what the book looks like right now. The
    flip point needs the repriced view below.
    """
    frame = usable(chain)
    if max_dte is not None:
        frame = frame[frame["dte"] <= max_dte]
    if frame.empty:
        return pd.DataFrame(columns=["strike", "gex", "call_gex", "put_gex"])

    spot = float(frame["spot"].iloc[0])
    sign = frame["type"].map(DEALER_SIGN).to_numpy()
    notional = _dollar_gamma(
        frame["gamma"].to_numpy(), frame["open_interest"].to_numpy(), spot
    )
    frame["gex"] = sign * notional

    grouped = (
        frame.groupby("strike")
        .apply(
            lambda g: pd.Series(
                {
                    "gex": g["gex"].sum(),
                    "call_gex": g.loc[g["type"] == "call", "gex"].sum(),
                    "put_gex": g.loc[g["type"] == "put", "gex"].sum(),
                    "open_interest": g["open_interest"].sum(),
                }
            ),
            include_groups=False,
        )
        .reset_index()
    )
    return grouped.sort_values("strike").reset_index(drop=True)


def bs_gamma(
    spot: np.ndarray | float,
    strike: np.ndarray,
    years: np.ndarray,
    sigma: np.ndarray,
    rate: float = RISK_FREE_RATE,
) -> np.ndarray:
    """Black-Scholes gamma. Identical for calls and puts.

    Needed because gamma is a function of spot: to ask "what would dealer
    positioning look like if SPY were 5 points lower", every contract's gamma
    must be recomputed at that hypothetical spot, not reused from the feed.
    """
    years = np.maximum(years, MIN_YEARS_TO_EXPIRY)
    sigma = np.maximum(sigma, 1e-6)
    sqrt_t = np.sqrt(years)
    d1 = (np.log(spot / strike) + (rate + 0.5 * sigma**2) * years) / (sigma * sqrt_t)
    pdf = np.exp(-0.5 * d1**2) / np.sqrt(2 * np.pi)
    return pdf / (spot * sigma * sqrt_t)


def gex_profile(
    chain: pd.DataFrame,
    band: float = 0.06,
    steps: int = 121,
    max_dte: int | None = None,
) -> pd.DataFrame:
    """Net dealer gamma as a function of hypothetical spot.

    Sweeping spot across a band and repricing gamma at each level is what makes
    the flip point a real crossing rather than a guess read off one snapshot.
    """
    frame = usable(chain)
    if max_dte is not None:
        frame = frame[frame["dte"] <= max_dte]
    if frame.empty:
        return pd.DataFrame(columns=["spot", "gex"])

    observed_spot = float(frame["spot"].iloc[0])
    strikes = frame["strike"].to_numpy()
    years = frame["dte"].to_numpy() / 365.0
    sigma = frame["iv"].to_numpy()
    oi = frame["open_interest"].to_numpy()
    sign = frame["type"].map(DEALER_SIGN).to_numpy()

    grid = np.linspace(observed_spot * (1 - band), observed_spot * (1 + band), steps)
    totals = []
    for hypothetical in grid:
        gamma = bs_gamma(hypothetical, strikes, years, sigma)
        totals.append(float(np.sum(sign * _dollar_gamma(gamma, oi, hypothetical))))

    return pd.DataFrame({"spot": grid, "gex": totals})


def flip_point(profile: pd.DataFrame) -> float | None:
    """Spot where net dealer gamma crosses zero, linearly interpolated.

    Returns the crossing nearest the middle of the swept band; a book can cross
    zero more than once, and the one adjacent to spot is the one that governs
    today's behaviour.
    """
    if profile.empty or len(profile) < 2:
        return None

    spots = profile["spot"].to_numpy()
    gex = profile["gex"].to_numpy()
    sign_change = np.signbit(gex[:-1]) != np.signbit(gex[1:])
    crossings = np.flatnonzero(sign_change)
    if crossings.size == 0:
        return None

    middle = spots[len(spots) // 2]
    best = min(crossings, key=lambda i: abs(spots[i] - middle))
    x0, x1 = spots[best], spots[best + 1]
    y0, y1 = gex[best], gex[best + 1]
    if y1 == y0:
        return float(x0)
    return float(x0 - y0 * (x1 - x0) / (y1 - y0))


def pin_strike(by_strike: pd.DataFrame, spot: float, window: float = 0.05) -> float | None:
    """Strike with the heaviest positive dealer gamma near spot.

    Restricted to a window around spot because a large positive strike far out
    of the money is not where hedging flow actually pins price today.
    """
    if by_strike.empty:
        return None
    near = by_strike[
        (by_strike["strike"] >= spot * (1 - window))
        & (by_strike["strike"] <= spot * (1 + window))
        & (by_strike["gex"] > 0)
    ]
    if near.empty:
        return None
    return float(near.loc[near["gex"].idxmax(), "strike"])


def classify_regime(spot: float, flip: float | None) -> str:
    """Which side of the flip we are on — the desk's only directional call."""
    if flip is None:
        return "unknown"
    return "positive_gamma" if spot >= flip else "negative_gamma"
