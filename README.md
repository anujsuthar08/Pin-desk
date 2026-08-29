# Pin Desk

An autonomous options desk for the [Alpaca AI Trading Agents Hackathon](https://lablab.ai/ai-hackathons/alpaca-ai-trading-agents-hackathon).

**It does not predict direction.** It maps where dealer hedging pins the
market, sells defined-risk premium around the pin, and gives a deterministic
risk kernel the power to veto anything the model proposes.

## Why dealer gamma

Market makers are short the options retail is long. To stay hedged they buy
weakness and sell strength — which pins price near the strikes where open
interest is heaviest. Aggregate that hedging pressure across the chain
(`open interest × gamma × 100 × spot² × 0.01` per strike) and you get a map
with a sign flip in it:

- **Above the flip** — dealers dampen moves. Range-bound. Sell premium around
  the pin.
- **Below the flip** — dealers amplify moves. Trending. Stop selling premium.

The input to that map is open interest, which Alpaca stamps with an
`open_interest_date` — it is an end-of-day figure. That matters, because the
free options feed is delayed 15 minutes and this strategy does not care.

## Layout

    src/pindesk/
      config.py     underlyings, DTE window, paths
      client.py     Alpaca trading + market-data clients
      chain.py      fetch contracts (OI) + snapshots (greeks), join them
      gamma.py      dealer GEX, flip point, pin strike, regime
      strategy.py   regime -> iron condor straddling the pin, or stand down
      risk.py       12 deterministic gates with veto power
      exits.py      6 exit rules, incl. regime flip and deadline flatten
      orders.py     Alpaca mleg order construction (build != submit)
      advisor.py    the LLM's seat: a conviction dial and a veto, nothing more
      journal.py    append-only decision record + blotter state
      agent.py      the loop: reconcile, exit, then enter
      dashboard.py  Streamlit demo UI — no logic of its own, calls the above
      cli.py        `check`, `record`, `map`, `propose`, `manage`, `run`, `report`
    tests/          unit tests, mostly pinning the sign conventions
    data/chains/    daily chain snapshots, one folder per date

## Setup

    uv sync
    cp .env.example .env                                  # fill in your keys
    pwsh scripts/fetch-alpaca-cli.ps1                     # Alpaca's official CLI

The CLI download is checksum-verified against the published release hash before
it is extracted. The binary itself is not committed (9.5MB, platform-specific).

## Alpaca CLI

The event requires Alpaca's MCP server or CLI rather than REST alone, so the
CLI does real work here: it is the **authoritative source for position
reconciliation** at the top of every cycle (`alpaca position list`).

That is a genuine independence win, not a box tick. The REST client and the CLI
are separate processes with separate auth and separate connections — a REST
client that is mid-outage, holding a stale cache, or mis-authenticated cannot
quietly agree with itself. If the CLI is unavailable for any reason the loop
falls back to REST and records that it did, because an options desk should not
go dark when a subprocess does.

Auth is by environment variable, deliberately: `alpaca profile login` opens a
browser, which a scheduled loop cannot do.

## Commands

    uv run pindesk check     # is open interest actually populated?
    uv run pindesk record    # snapshot SPY/QQQ/IWM chains to data/chains/
    uv run pindesk map       # dealer gamma map for a recorded chain
    uv run pindesk propose   # full decision + risk verdict (dry run, no orders)
    uv run pindesk manage    # exit rules against open positions (dry run)
    uv run pindesk run       # one full agent cycle (dry unless --live)
    uv run pindesk report    # what ran, what was vetoed, by rule
    uv run pytest            # 183 tests

## The agent loop

`pindesk run` is one full cycle. `--live` is the only path that reaches the
broker, and it refuses to start unless the account number looks like a paper
account.

    reconcile  ->  exits  ->  entries  ->  journal

Ordering is deliberate. **Exits run before entries**: closing frees risk budget
the entry gates would otherwise refuse, and a regime that has just turned
negative should be closing positions rather than opening into it.

**Reconciliation trusts the broker, not the blotter.** A structure whose legs
Alpaca no longer holds is dropped, so a position closed by hand, an order that
never filled, or a crashed previous cycle all resolve on the next run. If the
broker cannot be reached, the blotter is left untouched rather than emptied.

A dry run journals everything and persists nothing — an imagined book is never
saved as though it were real.

## The AI layer

The model sits between the deterministic proposal and the deterministic gates,
and its entire action space is:

- `abstain` — drop this trade, or
- a `conviction` dial in **[0, 1]** that scales position size.

That is all of it. It cannot choose strikes, move an expiration, change the
structure, or widen a wing. **Conviction is clamped at 1.0**, so the model can
only ever make the desk *more* conservative than the deterministic system had
already decided — never less. The risk kernel then runs on whatever survives and
can still veto it.

    gamma map  ->  deterministic proposal  ->  model (shrink or veto)  ->  12 gates  ->  order

This is the whole argument in one line: an LLM asked to be careful is not a risk
control; a gate that rejects the order is. So the model is given real influence
over *whether* and *how much*, and none over anything it could get
catastrophically wrong.

The clamp is tested from both directions — the schema rejects a conviction above
1.0, and a second defensive clamp catches it if validation is ever bypassed,
because a conviction of 1.4 silently becoming a 40% larger position looks like a
good day until it isn't.

**Degradation is deliberate.** If the model is unreachable, slow, or returns
something malformed, the desk keeps trading deterministically and records that
it did. An advisory layer that halts trading by failing is not advisory. Run
`pindesk run --no-advisor` to skip it entirely.

Runs on **Groq** (`openai/gpt-oss-120b`, free tier, strict JSON-schema output) —
requires `GROQ_API_KEY`. Without it the advisor reports itself unavailable and
every trade proceeds at deterministic size. The safety design is provider-
agnostic: the clamp lives in `apply()`, not in `consult()`, so the model or the
host can change without touching anything that matters for correctness.

## The risk kernel

The model reads the regime. It does not get to place a trade. Every proposal is
run past twelve deterministic gates, any one of which refuses on its own:

| Gate | Refuses when |
|---|---|
| `sanity` | the builder flagged the structure, or credit is not positive |
| `regime` | we are not in positive gamma |
| `flip_margin` | spot is within 0.25% of the flip — regime too close to call |
| `defined_risk` | any short leg is not covered by a long leg |
| `duplicate` | already holding that underlying at that expiration |
| `tenor` | outside the 5–12 DTE window |
| `data_freshness` | the expiration has already passed |
| `credit_quality` | credit is under 15% of spread width |
| `liquidity` | leg OI under 250, or bid/ask over 25% of mid |
| `position_size` | over 1% of NAV at risk in one structure |
| `portfolio_risk` | over 6% of NAV at risk across the book |
| `concentration` | already 2 positions in that underlying |

Gates do not short-circuit — every proposal is scored against all twelve, so the
log records *how badly* a trade failed, not merely that it did. Refusals are
kept alongside approvals; the record of what the desk declined to do is the
point, not a byproduct.

## Exits

Opening is the easy half. Six rules decide when a position comes off:

| Rule | Fires when |
|---|---|
| `competition_deadline` | on/after the flatten date — be flat when P&L is read |
| `regime_flip` | gamma turned negative; the thesis that opened it is gone |
| `short_strike_breach` | spot traded through a short strike |
| `stop_loss` | costs 2x the credit received to close |
| `time_stop` | 2 or fewer days to expiry |
| `profit_target` | half the maximum profit is captured |

`regime_flip` is the one that matters most: it closes on the same signal that
opened the trade, rather than waiting for price to prove the point.

Positions are marked **against** us — shorts bought back at the ask, longs sold
at the bid. Marking at mid flatters a book, and a stop that only triggers at mid
triggers late.

## Orders

`orders.py` builds Alpaca `mleg` requests. It never sends one — `submit()` is a
separate function and no `build_*` call reaches a broker, so there is exactly
one place to look when asking what could place a trade.

Two conventions, both easy to invert without any error being raised. Both were
**verified against a live paper account**, not taken from documentation — the
docs disagreed with themselves on the first one:

- **Sign.** Alpaca prices a multi-leg order net, with debit positive and credit
  negative. A condor sold for $1.21 submits as `limit_price=-1.21`. Backwards,
  it becomes an order offering to *pay* for something that should pay you.
  *Confirmed:* a condor submitted at `-1.19` was accepted and filled.
- **Worst fill.** `limit_price` is the worst price accepted, not the expected
  one. For a credit the limit therefore sits *nearer zero* than mid, and for a
  close it sits *above* mid. *Confirmed:* an order limited at `-1.19` filled at
  `-1.23` — better than the limit, which is only possible if the limit is a
  floor on credit received.

### Verified round trip

One lot, opened and closed on paper on 2026-08-27:

| | Price | |
|---|---|---|
| Open (credit) | −1.23 | limit was −1.19, filled better |
| Close (debit) | +1.28 | limit was +1.37, filled better |
| Net | **−$5.20** | account 100,000.00 → 99,994.80 |

Both fills came in better than their limits, and the −$5.20 is the bid/ask
spread on a single lot — the same drag the mid-vs-conservative marking predicts.

Closing reverses every leg: `sell_to_open` becomes `buy_to_close`. Each order
carries a `client_order_id` of the form `pindesk-{intent}-{underlying}-{stamp}`
so fills tie back to the decision that produced them.

## Cost of the spread

Because entry credit is computed at mid but exits are marked conservatively,
every structure opens slightly underwater. Measured on the 2026-08-27 chains:

| | Entry (mid) | Cost to close | Drag |
|---|---|---|---|
| SPY | $1.21 | $1.25 | −$8 |
| QQQ | $1.39 | $1.52 | −$26 |

−$34 against $520 of expected credit — about 6.5% gone to the spread before the
thesis has been tested at all. The `credit_quality` gate exists to stop
structures that only work at mid from ever being proposed.

`record` runs daily. Alpaca does not serve historical open interest, so a day
not recorded is a day that cannot be recovered.

`map` reads from `data/chains/` rather than the API, so it works outside market
hours and any day's map can be reproduced from history.

## Dashboard

    uv sync --extra dashboard
    uv run python -m streamlit run src/pindesk/dashboard.py

(`streamlit run` directly can be blocked by Windows Application Control on some
machines — `python -m streamlit run` uses the already-permitted interpreter
instead of the launcher script and sidesteps it.)

Four tabs, all reading live data, none of it recomputed independently of the
tested package:

- **Gamma Map** — the GEX-by-strike chart for one underlying/date, with spot,
  flip, and pin marked.
- **Decision & Risk** — the proposal, its legs, and the 10-gate verdict for
  every underlying at once, plus a detail view with an optional live advisor
  consult (off by default — it's a real Groq call).
- **Blotter & Journal** — open positions, and the full decision history
  including every veto, aggregated by rule.
- **About the desk** — the thesis, the gate table (pulled from the gates'
  own docstrings, not hand-copied), and the AI layer's constraint, for anyone
  landing on the demo cold.

A sidebar button runs one real dry cycle against live Alpaca + Groq data on
demand, for a live demo that isn't canned.

## Known data limitations

Measured on the 2026-08-27 SPY chain (4,196 contracts):

- **Open interest and greeks arrive from different endpoints and neither is
  complete.** Their intersection — the only usable set — is 50–60%. Coverage is
  better near spot (60%) than far from it (47%), which is the right way round.
- **0DTE is invisible.** Contracts expiring the same day return open interest
  but no greeks, so the map cannot see them at all. On SPY that hid ~133k
  contracts of same-day OI. It does not affect a desk trading 7–10 DTE, but it
  means the map understates true intraday pinning force.
- **Newly listed expiries legitimately carry no open interest.** The 2026-09-08
  through 09-10 expiries show ~0% coverage simply because nothing has traded
  into them yet. That is market structure, not missing data.
- **The dealer sign convention is an assumption, not a measurement.** Dealers
  are taken to be long calls and short puts, as in every public GEX model.
  Actual positioning is not observable.

## Licence

MIT.
