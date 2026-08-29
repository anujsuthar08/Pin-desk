# Pin Desk

*One-page write-up — Alpaca AI Trading Agents Hackathon, 28 Aug–4 Sep 2026*

Pin Desk doesn't predict direction. It maps where dealer options-hedging
pressure pins the market, sells defined-risk premium around that pin only
while the pin holds, and gives a deterministic risk kernel the power to veto
anything the model proposes.

## AI logic

The desk's core decision — the regime call — is deterministic, not LLM-driven:
dealer gamma exposure is computed per strike (`open interest × gamma × 100 ×
spot² × 1%`), then re-priced with Black-Scholes across a swept spot range to
interpolate the exact zero-crossing (the **flip point**). Above it, dealer
hedging dampens price moves — the desk sells an iron condor around the
heaviest-gamma strike (the **pin**). Below it, dealer hedging *amplifies*
moves, and the desk **stands down** — no trade, not a smaller one. That
standing-down is deliberate: a premium seller that never knows when to stop
selling is the common failure mode this design avoids.

An LLM (Groq, `openai/gpt-oss-120b`) sits between that deterministic proposal
and the risk kernel. Its entire action space is **abstain, or a conviction
dial in [0, 1]** that scales position size — it cannot choose strikes, an
expiration, or a structure. Conviction is clamped at 1.0 twice over (schema +
explicit code), so the model can only ever make a trade *smaller*, never
larger, than what the deterministic system already sized. Verified live: a
real proposal returned `conviction 0.85`, correctly cutting size 2→1
contracts. If the model is unreachable — verified with a genuine API failure
— the desk trades deterministically and logs that it did. The premise: an LLM
asked to be careful is not a risk control; a gate that rejects the order is.

## Risk gates

Twelve independent, deterministic gates (`risk.py`) evaluate every proposal —
**all twelve always run**, so a refusal records how badly a trade failed, not
just that it did: `sanity`, `regime`, `flip_margin` (spot must sit clear of
the gamma flip by 0.25%, not merely on the right side of it — found live when
SPY read positive at 0.009% above the flip and crossed within a day),
`duplicate` (never re-open a structure already held at that expiry — found
live when the desk doubled its own QQQ position), `defined_risk` (no uncovered short
legs — structurally impossible before Alpaca would reject one), `tenor`
(5–12 DTE), `data_freshness`, `credit_quality` (credit ≥15% of spread
width), `liquidity` (leg open interest ≥250, bid/ask ≤25% of mid),
`position_size` (≤1% NAV per structure), `portfolio_risk` (≤6% NAV total),
`concentration` (≤2 positions per underlying).

Six exit rules (`exits.py`) manage what's open: profit target (50% of max
profit), stop loss (2× credit), a time stop (≤2 DTE), a **regime-flip
exit** — closing on the same gamma signal that opened the position, not
waiting for price to prove the point — a short-strike breach, and a
competition-deadline flatten before judging reads the book. Positions are
priced against the desk when marking exits (shorts at ask, longs at bid),
not at flattering mid.

Every decision — approved, vetoed, or stood-down — is written to an
append-only journal with the exact rule and number that fired. That log,
not prose, is the answer to "what were the risk gates": a week of evidence
showing what the desk refused to do and why.

## Alpaca infrastructure

**Trading API**: account state, option-contract metadata (open interest
lives here, not on the market-data snapshot — the two are joined by
symbol), and multi-leg (`mleg`) order construction and submission. Verified
live on paper: a condor submitted at `limit_price=-1.19` filled at `-1.23`
— better than the limit, confirming Alpaca's negative-for-credit
convention — then closed for a net **−$5.20** round trip, matching the
bid/ask drag the exit-pricing logic predicts.

**Market Data API**: option snapshots (greeks, IV, quotes) for every
underlying, joined against Trading-API contract data to build the gamma
map — the free feed is 15-minute delayed, which doesn't bind a strategy
whose primary input is a once-daily figure.

**Official CLI**: `alpaca position list` is the authoritative source for
position reconciliation at the top of every cycle — a separate process with
separate auth and its own connection, so a REST client that is mid-outage,
cache-stale, or mis-authenticated cannot quietly agree with itself. If the
CLI can't answer, the loop falls back to REST and records that it did. Auth
is by environment variable because `alpaca profile login` opens a browser,
which a scheduled loop cannot do.

**Autonomous loop**: `pindesk run` reconciles against the broker (never
trusts local state), closes eligible positions, then opens new ones —
reconciliation before exits before entries, so a stale position can't be
traded around and a freed position's risk budget is available the same
cycle. A dry run journals everything and submits nothing.

**Dashboard**: a Streamlit demo surface with no trading logic of its own —
every figure on screen comes from the same functions the loop calls, so it
cannot drift from what the desk actually does.

## Result

**Competition paper account: `PA3HAQRS59A5`** — created 28 Aug 2026, funded at
$100,000.00, verified with zero prior orders and zero positions before the
trading window opened.

*P&L and trade count to be filled in after the live trading window
(Mon 31 Aug – Thu 3 Sep).*
