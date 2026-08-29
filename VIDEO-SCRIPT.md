# Pin Desk — demo narration, timed to Pin-Desk-Demo-synced.mp4

Generated directly from the video's own per-slide durations — these timestamps and the rendered video cannot drift apart.

## 0:00–0:11  (slide 1, 11.479s)

> Most agents in this hackathon just have an LLM pick a stock and buy a call. Pin Desk's different — it figures out where dealers are pinning the market, and trades that instead.

## 0:11–0:26  (slide 2, 15.4s)

> Over four trading sessions before judging, direction is basically a coin flip. Most entrants are building an LLM that picks a stock and guesses. Pin Desk trades a regime instead — one that's actually there in the data.

## 0:26–0:39  (slide 3, 13.014s)

> Market makers are short the options retail traders are long. So to stay hedged, they buy weakness and sell strength — and that pins price near the strikes with the heaviest open interest. That's really the whole thesis.

## 0:39–0:54  (slide 4, 14.799s)

> This chart's real, by the way — SPY's actual option chain from the live account. Green bars damp price, red bars amplify it, and the flip point is where they cross. Right there, at 780 — that's today's pin.

## 0:54–1:08  (slide 5, 14.0s)

> There's five stages here, and the model only gets one of them. Deterministic code builds the map and proposes the trade. The LLM can only abstain, or shrink it down. Then twelve risk gates get the final say.

## 1:08–1:22  (slide 6, 13.947s)

> Here's that clamp actually working, on a real trade. The deterministic system sized two contracts. The model came back with sixty percent conviction, and cut it down to one. It can never go the other way — only smaller.

## 1:22–1:35  (slide 7, 12.933s)

> Twelve gates, any one can veto. Two exist because the desk caught its own mistakes live — once trying to double a position it already held, once calling a knife-edge regime ‘decided’ when it wasn't.

## 1:35–1:49  (slide 8, 13.447s)

> Every cycle checks itself against Alpaca's official CLI first — a separate process, a separate login — before it trusts its own numbers. Trading API handles orders, Market Data API pulls the chain.

## 1:49–2:01  (slide 9, 12.697s)

> And this isn't simulated. Pin Desk placed a real four-leg order on Alpaca, got filled better than its limit, verified it two independent ways, and closed it back to flat — with zero human intervention.

## 2:01–2:11  (slide 10, 9.696s)

> That verification, live — the desk's own run, then Alpaca's official CLI independently confirming the account, the equity, and zero open positions.

## 2:11–2:14  (slide 11, 2.987s)

> This is the dashboard, running live right now.

## 2:14–2:20  (slide 12, 5.973s)

> Two approved, one stood down, and we're using about twenty-five percent of the risk cap.

## 2:20–2:26  (slide 13, 5.974s)

> Twelve cycles, thirteen proposals, two vetoed — that's the full history, not just a summary.

## 2:26–2:31  (slide 14, 4.986s)

> Even this explanation is pulled from the same code that actually runs the desk.

## 2:31–2:43  (slide 15, 12.507s)

> The competition account's funded, verified, and untouched. Trading goes live Monday. Pin Desk doesn't guess — it reads the market's own hedging pressure, and knows exactly when to just sit still.

**Total runtime: 2:43**