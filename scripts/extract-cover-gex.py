import json

import pandas as pd

from pindesk.gamma import flip_point, gex_by_strike, gex_profile, pin_strike

d = pd.read_csv("data/chains/2026-08-27/SPY.csv")
spot = float(d["spot"].iloc[0])
bs = gex_by_strike(d, max_dte=7)
fp = flip_point(gex_profile(d, max_dte=7))
pin = pin_strike(bs, spot)

near = bs[(bs["strike"] >= spot * 0.965) & (bs["strike"] <= spot * 1.035)].copy()
near = near[near["gex"].abs() > 0]

out = {
    "spot": spot,
    "flip": fp,
    "pin": pin,
    "bars": [{"k": float(r.strike), "g": float(r.gex) / 1e9} for r in near.itertuples()],
}
with open("data/_cover_gex.json", "w", encoding="utf-8") as f:
    json.dump(out, f)
print("bars:", len(out["bars"]), "spot", round(spot, 2), "flip", round(fp, 2), "pin", pin)
