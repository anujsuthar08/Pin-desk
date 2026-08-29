"""Command line entry points.

    pindesk check     one-shot go/no-go on open-interest availability
    pindesk record    snapshot every underlying's chain to data/chains/
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

# Windows consoles default to a legacy codepage that can't render em dashes
# and other punctuation used in the output below.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import pandas as pd

from .chain import build_chain
from .client import build_clients
from .config import CHAIN_DIR, UNDERLYINGS
from .gamma import (
    classify_regime,
    flip_point,
    gex_by_strike,
    gex_profile,
    pin_strike,
)
from .agent import run_cycle
from .exits import RULES as EXIT_RULES
from .exits import Position, evaluate_exit
from .journal import summarise
from .risk import GATES, MAX_PORTFOLIO_RISK_PCT, BookState, evaluate
from .strategy import Leg, propose


def latest_chain_path(symbol: str, date: str | None = None):
    """Newest recorded chain for a symbol, or a specific date's if given."""
    if date:
        candidate = CHAIN_DIR / date / f"{symbol}.csv"
        return candidate if candidate.exists() else None
    matches = sorted(CHAIN_DIR.glob(f"*/{symbol}.csv"), key=lambda p: p.parent.name)
    return matches[-1] if matches else None


def cmd_check(args: argparse.Namespace) -> int:
    """Answer the one question the whole design rests on: is open interest real?

    Alpaca does not expose OI on the market-data snapshot, and historical OI
    is reportedly unavailable. If the contracts endpoint does not populate it
    either, the gamma map falls back to a volume-weighted approximation.
    """
    clients = build_clients()
    underlying = args.symbol
    print(f"Fetching {underlying} chain ...", flush=True)
    frame = build_chain(clients, underlying)

    if frame.empty:
        print("FAIL: no contracts returned at all.")
        return 1

    total = len(frame)
    with_oi = int(frame["open_interest"].notna().sum())
    nonzero_oi = int((frame["open_interest"].fillna(0) > 0).sum())
    with_gamma = int(frame["gamma"].notna().sum())
    oi_dates = sorted({str(d) for d in frame["open_interest_date"].dropna().unique()})

    print(f"\ncontracts            {total}")
    print(f"open_interest set    {with_oi} ({with_oi / total:.0%})")
    print(f"open_interest > 0    {nonzero_oi} ({nonzero_oi / total:.0%})")
    print(f"gamma present        {with_gamma} ({with_gamma / total:.0%})")
    print(f"open_interest_date   {', '.join(oi_dates) or '(none)'}")
    print(f"spot                 {frame['spot'].iloc[0]}")

    ok = nonzero_oi / total > 0.5 and with_gamma / total > 0.5
    print(
        "\nGO — build the gamma map on open interest."
        if ok
        else "\nFALLBACK — OI or gamma too sparse; drive the map off same-day volume."
    )
    return 0 if ok else 2


def cmd_record(args: argparse.Namespace) -> int:
    """Write today's chains to disk.

    Historical open interest cannot be fetched after the fact, so every day we
    do not record is a day of history that does not exist. This runs daily
    from now until the competition ends.
    """
    clients = build_clients()
    out_dir = CHAIN_DIR / dt.date.today().isoformat()
    out_dir.mkdir(parents=True, exist_ok=True)

    failures = 0
    for underlying in args.symbols:
        try:
            frame = build_chain(clients, underlying)
        except Exception as exc:  # one bad ticker must not lose the others
            print(f"{underlying}: FAILED — {exc}", file=sys.stderr)
            failures += 1
            continue
        if frame.empty:
            print(f"{underlying}: no contracts", file=sys.stderr)
            failures += 1
            continue
        path = out_dir / f"{underlying}.csv"
        frame.to_csv(path, index=False)
        print(f"{underlying}: {len(frame):>5} contracts -> {path}")

    return 1 if failures == len(args.symbols) else 0


def cmd_map(args: argparse.Namespace) -> int:
    """Print the dealer gamma map for one underlying.

    Reads a recorded chain by default rather than hitting the API, so the map
    can be inspected outside market hours and reproduced from history.
    """
    chain_path = latest_chain_path(args.symbol, args.date)
    if chain_path is None:
        print(
            f"No recorded chain for {args.symbol}"
            + (f" on {args.date}" if args.date else "")
            + ". Run `pindesk record` first.",
            file=sys.stderr,
        )
        return 1

    chain = pd.read_csv(chain_path)
    spot = float(chain["spot"].iloc[0])
    by_strike = gex_by_strike(chain, max_dte=args.max_dte)
    profile = gex_profile(chain, max_dte=args.max_dte)
    flip = flip_point(profile)
    pin = pin_strike(by_strike, spot)
    regime = classify_regime(spot, flip)

    print(f"\n{args.symbol}  ({chain_path.parent.name}, dte <= {args.max_dte})")
    print(f"  spot            {spot:,.2f}")
    print(f"  flip point      {flip:,.2f}" if flip else "  flip point      none in band")
    if flip:
        print(f"  spot vs flip    {(spot - flip) / spot * 100:+.2f}%")
    print(f"  pin strike      {pin:,.2f}" if pin else "  pin strike      none")
    print(f"  net GEX         ${by_strike['gex'].sum() / 1e9:,.2f}B per 1% move")
    print(f"  regime          {regime}")
    print(
        "\n  Dealers dampen moves here. Range-bound; sell premium around the pin."
        if regime == "positive_gamma"
        else "\n  Dealers amplify moves here. Trending; do not sell premium."
    )

    heaviest = by_strike.reindex(by_strike["gex"].abs().sort_values(ascending=False).index)
    print(f"\n  heaviest strikes by |GEX|")
    for _, row in heaviest.head(args.top).iterrows():
        marker = " <- pin" if pin is not None and row["strike"] == pin else ""
        print(
            f"    {row['strike']:>9,.1f}  {row['gex'] / 1e9:>+7.2f}B"
            f"  oi={row['open_interest']:>10,.0f}{marker}"
        )
    print()
    return 0


def cmd_propose(args: argparse.Namespace) -> int:
    """Run the full decision for every underlying and show the reasoning.

    Underlyings are evaluated in sequence against a running book, so the
    portfolio-level gates see the risk already committed by earlier approvals
    rather than each trade being judged in isolation.
    """
    book = BookState(nav=args.nav, open_risk=0.0, positions_by_underlying={})
    approved: list = []
    stood_down: list[str] = []
    vetoed: list = []

    for symbol in args.symbols:
        chain_path = latest_chain_path(symbol, args.date)
        if chain_path is None:
            print(f"{symbol}: no recorded chain; run `pindesk record`", file=sys.stderr)
            continue

        chain = pd.read_csv(chain_path)
        spot = float(chain["spot"].iloc[0])
        by_strike = gex_by_strike(chain, max_dte=args.max_dte)
        flip = flip_point(gex_profile(chain, max_dte=args.max_dte))
        pin = pin_strike(by_strike, spot)
        regime = classify_regime(spot, flip)

        proposal = propose(
            chain, spot=spot, pin=pin, flip=flip, regime=regime, nav=args.nav
        )
        verdict = evaluate(proposal, book)

        print(f"\n{'=' * 62}")
        print(f"{symbol}   spot {spot:,.2f}   regime {regime}")
        if flip is not None:
            print(f"        flip {flip:,.2f}   pin {pin if pin else float('nan'):,.2f}")

        if proposal is None:
            print("\n  STOOD DOWN — dealers amplify moves here; not selling premium.")
            stood_down.append(symbol)
            continue

        print(f"\n  proposed  {proposal.structure} {proposal.expiration} ({proposal.dte}d)")
        for leg in proposal.legs:
            print(
                f"    {leg.side:<4} {leg.option_type:<4} {leg.strike:>8,.1f}"
                f"  delta {leg.delta:+.3f}  mid {leg.mid:>6.2f}"
                f"  oi {leg.open_interest:>9,.0f}"
            )
        print(
            f"    credit ${proposal.credit:.2f}  max loss ${proposal.max_loss:.2f}"
            f"  x{proposal.contracts}"
            f"  -> ${proposal.total_risk:,.0f} at risk / ${proposal.total_credit:,.0f} credit"
        )
        print(f"\n  {proposal.rationale}")

        print(f"\n  risk kernel: {len(GATES)} gates checked")
        if verdict.approved:
            print("    all passed")
            approved.append(proposal)
            book = BookState(
                nav=book.nav,
                open_risk=book.open_risk + proposal.total_risk,
                positions_by_underlying={
                    **(book.positions_by_underlying or {}),
                    proposal.underlying: book.positions_in(proposal.underlying) + 1,
                },
            )
        else:
            for veto in verdict.vetoes:
                print(f"    VETO [{veto.rule}] {veto.detail}")
            vetoed.append((symbol, verdict))
        print(f"\n  {verdict.summary}")

    print(f"\n{'=' * 62}")
    print(
        f"approved {len(approved)}   vetoed {len(vetoed)}   stood down {len(stood_down)}"
    )
    print(
        f"book risk ${book.open_risk:,.0f} of "
        f"${book.nav * MAX_PORTFOLIO_RISK_PCT:,.0f} cap "
        f"({book.open_risk / (book.nav * MAX_PORTFOLIO_RISK_PCT):.0%} used)"
    )
    print("Nothing was sent to a broker. This is a dry run.\n")
    return 0


def cmd_manage(args: argparse.Namespace) -> int:
    """Evaluate exit rules against open positions.

    Positions are read from a JSON blotter rather than the broker so the logic
    can be exercised against any recorded day, including days already past.
    """
    blotter_path = Path(args.blotter)
    if not blotter_path.exists():
        print(
            f"No blotter at {blotter_path}. Nothing open to manage.",
            file=sys.stderr,
        )
        return 1

    records = json.loads(blotter_path.read_text(encoding="utf-8"))
    if not records:
        print("Blotter is empty; no open positions.")
        return 0

    today = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    closing, holding, total_pnl = [], [], 0.0

    for record in records:
        symbol = record["underlying"]
        chain_path = latest_chain_path(symbol, args.date)
        if chain_path is None:
            print(f"{symbol}: no recorded chain to mark against", file=sys.stderr)
            continue

        chain = pd.read_csv(chain_path)
        spot = float(chain["spot"].iloc[0])
        flip = flip_point(gex_profile(chain, max_dte=args.max_dte))
        regime = classify_regime(spot, flip)

        position = Position(
            underlying=record["underlying"],
            structure=record["structure"],
            expiration=record["expiration"],
            legs=tuple(Leg(**leg) for leg in record["legs"]),
            entry_credit=record["entry_credit"],
            contracts=record["contracts"],
            opened_on=dt.date.fromisoformat(record["opened_on"]),
        )
        decision = evaluate_exit(position, chain, spot, regime, today)
        total_pnl += decision.pnl

        print(f"\n{'=' * 62}")
        print(f"{symbol}  {position.structure} exp {position.expiration}")
        print(
            f"  entry credit ${position.entry_credit:.2f} x{position.contracts}"
            f"   now ${decision.cost_to_close:.2f} to close"
        )
        print(f"  spot {spot:,.2f}   regime {regime}   {position.dte_on(today)}d left")
        print(f"  unrealised P&L ${decision.pnl:+,.0f}")
        for note in decision.notes:
            print(f"  note: {note}")

        print(f"\n  exit rules: {len(EXIT_RULES)} checked")
        if decision.signals:
            for signal in decision.signals:
                flag = "URGENT " if signal.urgent else ""
                print(f"    {flag}FIRE [{signal.rule}] {signal.detail}")
            closing.append(decision)
        else:
            print("    none fired")
            holding.append(decision)
        print(f"\n  {decision.summary}")

    print(f"\n{'=' * 62}")
    print(f"closing {len(closing)}   holding {len(holding)}")
    print(f"book P&L ${total_pnl:+,.0f}")
    print("Nothing was sent to a broker. This is a dry run.\n")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    """One cycle of the agent loop.

    Dry by default. `--live` is the only path that reaches the broker, and it
    prints what it is about to do before doing it.
    """
    clients = build_clients()
    if args.live:
        account = clients.trading.get_account()
        print(f"LIVE on account {account.account_number}  equity ${float(account.equity):,.2f}")
        if not str(account.account_number).startswith("PA"):
            print("Refusing: account number does not look like a paper account.", file=sys.stderr)
            return 2
    else:
        print("DRY RUN — nothing will be sent to the broker. Pass --live to trade.")

    result = run_cycle(
        clients,
        underlyings=tuple(args.symbols),
        nav=args.nav,
        max_dte=args.max_dte,
        live=args.live,
        use_advisor=not args.no_advisor,
        max_contracts=args.max_contracts,
    )

    print(f"\ncycle {result.cycle_id}   {result.started_at:%Y-%m-%d %H:%M:%S}")
    print(f"{result.summary}")

    for underlying in result.opened:
        print(f"  OPENED      {underlying}")
    for underlying in result.closed:
        print(f"  CLOSED      {underlying}")
    for underlying in result.held:
        print(f"  held        {underlying}")
    for underlying in result.stood_down:
        print(f"  stood down  {underlying}")
    for underlying in result.advisor_declined:
        print(f"  DECLINED    {underlying} (advisor)")
    for underlying, rules in result.vetoed:
        print(f"  VETOED      {underlying} :: {', '.join(rules)}")
    for error in result.errors:
        print(f"  ! {error}", file=sys.stderr)

    if result.closed:
        print(f"\nrealised P&L this cycle  ${result.realised_pnl:+,.0f}")
    print(
        f"book risk ${result.book_risk:,.0f} of "
        f"${args.nav * MAX_PORTFOLIO_RISK_PCT:,.0f} cap"
    )
    if not args.live:
        print("\nNothing was sent. This was a dry run.")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    """What the desk has done and refused to do, across all cycles."""
    stats = summarise()
    if not stats["records"]:
        print("No journal yet. Run `pindesk run` first.")
        return 0

    print(f"\ncycles run        {stats['cycles']}")
    print(f"decisions logged  {stats['records']}")
    print(f"proposals made    {stats['proposed']}")
    print(f"  approved        {stats['approved']}")
    print(f"  vetoed          {stats['vetoed']}")

    if stats["actions"]:
        print("\nactions")
        for action, count in sorted(stats["actions"].items(), key=lambda kv: -kv[1]):
            print(f"  {action:<14} {count}")

    if stats["vetoes_by_rule"]:
        print("\nvetoes by rule")
        for rule, count in stats["vetoes_by_rule"].items():
            print(f"  {rule:<20} {count}")
    else:
        print("\nno vetoes recorded yet")
    print()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="pindesk")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="go/no-go on open-interest availability")
    check.add_argument("--symbol", default="SPY")
    check.set_defaults(func=cmd_check)

    record = sub.add_parser("record", help="snapshot chains to data/chains/")
    record.add_argument("--symbols", nargs="+", default=list(UNDERLYINGS))
    record.set_defaults(func=cmd_record)

    gmap = sub.add_parser("map", help="dealer gamma map from a recorded chain")
    gmap.add_argument("--symbol", default="SPY")
    gmap.add_argument("--date", default=None, help="YYYY-MM-DD; defaults to latest")
    gmap.add_argument("--max-dte", type=int, default=7, dest="max_dte")
    gmap.add_argument("--top", type=int, default=8)
    gmap.set_defaults(func=cmd_map)

    prop = sub.add_parser("propose", help="full decision + risk verdict (dry run)")
    prop.add_argument("--symbols", nargs="+", default=list(UNDERLYINGS))
    prop.add_argument("--date", default=None, help="YYYY-MM-DD; defaults to latest")
    prop.add_argument("--max-dte", type=int, default=7, dest="max_dte")
    prop.add_argument("--nav", type=float, default=100_000.0)
    prop.set_defaults(func=cmd_propose)

    manage = sub.add_parser("manage", help="exit rules against open positions (dry run)")
    manage.add_argument("--blotter", default="data/blotter.json")
    manage.add_argument("--date", default=None, help="YYYY-MM-DD; defaults to today")
    manage.add_argument("--max-dte", type=int, default=7, dest="max_dte")
    manage.set_defaults(func=cmd_manage)

    run = sub.add_parser("run", help="one cycle of the agent loop")
    run.add_argument("--symbols", nargs="+", default=list(UNDERLYINGS))
    run.add_argument("--max-dte", type=int, default=7, dest="max_dte")
    run.add_argument("--nav", type=float, default=100_000.0)
    run.add_argument(
        "--live", action="store_true",
        help="actually submit orders; omit for a dry run")
    run.add_argument(
        "--no-advisor", action="store_true", dest="no_advisor",
        help="skip the LLM advisor and run purely deterministically")
    run.add_argument(
        "--max-contracts", type=int, default=None, dest="max_contracts",
        help="hard ceiling on contracts per structure; only ever shrinks a "
             "position. Use for supervised live tests and reduced-size days.")
    run.set_defaults(func=cmd_run)

    report = sub.add_parser("report", help="journal summary: what ran, what was vetoed")
    report.set_defaults(func=cmd_report)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
