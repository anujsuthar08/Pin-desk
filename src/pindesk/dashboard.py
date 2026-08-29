"""Streamlit dashboard: the demo surface for the desk.

This file contains no trading logic of its own. Every number on screen comes
from the same functions the CLI and the agent loop call — `gamma.py` for the
map, `strategy.py` for the proposal, `risk.py` for the gates, `advisor.py` for
the model's view, `journal.py` for history. A dashboard that recomputed any of
that independently could drift from what the desk actually does; this one
cannot, because it has no independent computation to drift.

Run with:  uv run streamlit run src/pindesk/dashboard.py
"""

from __future__ import annotations

import datetime as dt

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from pindesk.advisor import apply as apply_advice
from pindesk.advisor import consult
from pindesk.agent import run_cycle
from pindesk.alpaca_cli import held_symbols
from pindesk.client import build_clients
from pindesk.config import CHAIN_DIR, UNDERLYINGS
from pindesk.gamma import classify_regime, flip_point, gex_by_strike, gex_profile, pin_strike
from pindesk.journal import load_blotter, read_all, summarise
from pindesk.risk import GATES, MAX_PORTFOLIO_RISK_PCT, BookState, evaluate
from pindesk.strategy import propose

st.set_page_config(
    page_title="Pin Desk",
    page_icon="📌",
    layout="wide",
    initial_sidebar_state="expanded",
)

# A dark, low-chrome theme. Trading screens are read at a glance and often for
# hours: muted surfaces, one accent per state, and numbers that dominate their
# labels rather than competing with them.
THEME = {
    "bg": "#0e1117",
    "surface": "#161a23",
    "border": "#262b36",
    "text": "#e6e9ef",
    "muted": "#8b93a7",
    "green": "#3fb950",
    "red": "#f85149",
    "amber": "#d29922",
    "blue": "#58a6ff",
}

st.markdown(
    f"""
    <style>
      .block-container {{ padding-top: 2.2rem; max-width: 1500px; }}
      #MainMenu, footer {{ visibility: hidden; }}

      .pd-card {{
        background: {THEME["surface"]};
        border: 1px solid {THEME["border"]};
        border-radius: 10px;
        padding: 14px 16px;
        height: 100%;
      }}
      .pd-label {{
        color: {THEME["muted"]};
        font-size: 0.72rem;
        text-transform: uppercase;
        letter-spacing: 0.08em;
        margin-bottom: 4px;
      }}
      .pd-value {{
        font-size: 1.55rem;
        font-weight: 600;
        line-height: 1.15;
        font-variant-numeric: tabular-nums;
      }}
      .pd-sub {{ color: {THEME["muted"]}; font-size: 0.78rem; margin-top: 2px; }}

      .pd-pill {{
        display: inline-block;
        padding: 3px 11px;
        border-radius: 999px;
        font-size: 0.74rem;
        font-weight: 600;
        letter-spacing: 0.04em;
      }}
      .pd-pill-green {{ background: rgba(63,185,80,0.15);  color: {THEME["green"]}; }}
      .pd-pill-red   {{ background: rgba(248,81,73,0.15);   color: {THEME["red"]}; }}
      .pd-pill-amber {{ background: rgba(210,153,34,0.15);  color: {THEME["amber"]}; }}
      .pd-pill-blue  {{ background: rgba(88,166,255,0.15);  color: {THEME["blue"]}; }}
      .pd-pill-muted {{ background: rgba(139,147,167,0.15); color: {THEME["muted"]}; }}

      .pd-gate {{
        display: flex; justify-content: space-between; align-items: center;
        padding: 7px 12px; margin-bottom: 5px; border-radius: 7px;
        background: {THEME["surface"]};
        border-left: 3px solid {THEME["border"]};
        font-size: 0.85rem;
      }}
      .pd-gate-pass {{ border-left-color: {THEME["green"]}; }}
      .pd-gate-fail {{ border-left-color: {THEME["red"]}; }}
      .pd-gate-name {{ font-family: ui-monospace, monospace; }}
      .pd-gate-detail {{ color: {THEME["muted"]}; font-size: 0.78rem; }}

      div[data-testid="stMetricValue"] {{ font-variant-numeric: tabular-nums; }}
      section[data-testid="stSidebar"] {{ background: {THEME["surface"]}; }}
    </style>
    """,
    unsafe_allow_html=True,
)

PLOT_LAYOUT = dict(
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    font=dict(color=THEME["text"], size=12),
    xaxis=dict(gridcolor=THEME["border"], zerolinecolor=THEME["border"]),
    yaxis=dict(gridcolor=THEME["border"], zerolinecolor=THEME["border"]),
    margin=dict(t=48, b=28, l=8, r=8),
)


def card(label: str, value: str, sub: str = "") -> str:
    """One metric tile. Value dominates; label and context recede."""
    sub_html = f'<div class="pd-sub">{sub}</div>' if sub else ""
    return (
        f'<div class="pd-card"><div class="pd-label">{label}</div>'
        f'<div class="pd-value">{value}</div>{sub_html}</div>'
    )


def pill(text: str, tone: str) -> str:
    return f'<span class="pd-pill pd-pill-{tone}">{text}</span>'


REGIME_TONE = {"positive_gamma": "green", "negative_gamma": "red", "unknown": "amber"}
REGIME_LABEL = {
    "positive_gamma": "POSITIVE GAMMA",
    "negative_gamma": "NEGATIVE GAMMA",
    "unknown": "UNKNOWN",
}


# --- data access --------------------------------------------------------
# Thin wrappers around the filesystem. Everything past this point is either
# UI or a call into the tested pindesk package — never new logic.


def available_dates() -> list[str]:
    if not CHAIN_DIR.exists():
        return []
    return sorted(p.name for p in CHAIN_DIR.iterdir() if p.is_dir())


def load_chain(symbol: str, date: str) -> pd.DataFrame | None:
    path = CHAIN_DIR / date / f"{symbol}.csv"
    if not path.exists():
        return None
    return pd.read_csv(path)


def market_view(chain: pd.DataFrame, max_dte: int, band: float = 0.06) -> dict:
    spot = float(chain["spot"].iloc[0])
    by_strike = gex_by_strike(chain, max_dte=max_dte)
    profile = gex_profile(chain, band=band, max_dte=max_dte)
    flip = flip_point(profile)
    pin = pin_strike(by_strike, spot)
    return {
        "spot": spot,
        "flip": flip,
        "pin": pin,
        "regime": classify_regime(spot, flip),
        "by_strike": by_strike,
        "net_gex": float(by_strike["gex"].sum()) if not by_strike.empty else 0.0,
        "profile": profile,
    }


# --- charts --------------------------------------------------------------


def gamma_chart(view: dict, symbol: str) -> go.Figure:
    """GEX by strike. Green above the axis is dampening, red below amplifying."""
    by_strike = view["by_strike"]
    colors = [THEME["green"] if g >= 0 else THEME["red"] for g in by_strike["gex"]]

    fig = go.Figure()
    fig.add_bar(
        x=by_strike["strike"],
        y=by_strike["gex"] / 1e9,
        marker_color=colors,
        marker_line_width=0,
        hovertemplate="strike %{x}<br>GEX $%{y:.3f}B<extra></extra>",
    )
    fig.add_vline(x=view["spot"], line_width=2, line_color=THEME["text"],
                  annotation_text="spot", annotation_position="top",
                  annotation_font_color=THEME["text"])
    if view["flip"] is not None:
        fig.add_vline(x=view["flip"], line_dash="dash", line_color=THEME["blue"],
                      annotation_text="flip", annotation_position="top left",
                      annotation_font_color=THEME["blue"])
    if view["pin"] is not None:
        fig.add_vline(x=view["pin"], line_dash="dot", line_color=THEME["amber"],
                      annotation_text="pin", annotation_position="bottom",
                      annotation_font_color=THEME["amber"])
    fig.update_layout(
        title=f"{symbol} — dealer gamma exposure by strike",
        xaxis_title="strike", yaxis_title="GEX ($B per 1% move)",
        height=400, showlegend=False, bargap=0.15, **PLOT_LAYOUT,
    )
    return fig


def profile_chart(view: dict, symbol: str) -> go.Figure:
    """Net GEX swept across hypothetical spot — the flip point made visible.

    This is the curve the flip point is interpolated from, so showing it makes
    the regime call auditable rather than asking the viewer to trust a number.
    """
    profile = view.get("profile")
    if profile is None or profile.empty:
        return go.Figure()

    fig = go.Figure()
    fig.add_scatter(
        x=profile["spot"], y=profile["gex"] / 1e9,
        mode="lines", line=dict(color=THEME["blue"], width=2.5),
        fill="tozeroy", fillcolor="rgba(88,166,255,0.08)",
        hovertemplate="spot %{x:.2f}<br>net GEX $%{y:.2f}B<extra></extra>",
    )
    fig.add_hline(y=0, line_color=THEME["muted"], line_width=1)
    fig.add_vline(x=view["spot"], line_width=2, line_color=THEME["text"],
                  annotation_text="spot", annotation_font_color=THEME["text"])
    if view["flip"] is not None:
        fig.add_vline(x=view["flip"], line_dash="dash", line_color=THEME["amber"],
                      annotation_text="flip", annotation_font_color=THEME["amber"])
    fig.update_layout(
        title=f"{symbol} — net dealer gamma vs hypothetical spot",
        xaxis_title="spot", yaxis_title="net GEX ($B per 1% move)",
        height=300, showlegend=False, **PLOT_LAYOUT,
    )
    return fig


def veto_chart(tally: dict[str, int]) -> go.Figure:
    fig = go.Figure(
        go.Bar(
            x=list(tally.values()), y=list(tally.keys()), orientation="h",
            marker_color=THEME["red"], marker_line_width=0,
            hovertemplate="%{y}: %{x}<extra></extra>",
        )
    )
    fig.update_layout(
        title="Vetoes by rule (all history)", xaxis_title="count",
        height=max(220, 44 * len(tally)), showlegend=False, **PLOT_LAYOUT,
    )
    return fig


# --- sidebar --------------------------------------------------------------

dates = available_dates()
if not dates:
    st.error("No recorded chains in data/chains/. Run `uv run pindesk record` first.")
    st.stop()

with st.sidebar:
    st.markdown("### \U0001F4CC Pin Desk")
    st.caption("Dealer-gamma options desk on Alpaca")
    st.divider()

    # --- data selection ---
    selected_date = st.selectbox("Chain date", dates, index=len(dates) - 1)
    selected_symbol = st.selectbox("Underlying", list(UNDERLYINGS))

    # --- map tuning ---
    with st.expander("Map settings", expanded=True):
        max_dte = st.slider(
            "Max DTE", 1, 45, 7,
            help="Expiries included in the gamma map. Shorter windows track "
                 "near-term pinning; longer ones show structural positioning.",
        )
        band = st.slider(
            "Spot sweep band (%)", 2, 15, 6,
            help="How far either side of spot the flip-point search sweeps.",
        ) / 100
        top_n = st.slider("Strikes in the table", 5, 30, 10)

    # --- strategy tuning ---
    with st.expander("Strategy", expanded=False):
        nav = st.number_input(
            "Account NAV ($)", value=100_000.0, step=1_000.0, min_value=1_000.0
        )
        short_delta = st.slider(
            "Short-leg delta", 0.05, 0.40, 0.18, step=0.01,
            help="Further out = higher win rate, thinner credit.",
        )
        wing_width = st.slider(
            "Wing width ($)", 1.0, 25.0, 5.0, step=1.0,
            help="Distance from short to long leg. Caps the loss.",
        )

    # --- ai layer ---
    with st.expander("AI advisor", expanded=False):
        use_advisor = st.checkbox("Consult LLM advisor", value=False)
        st.caption(
            "A live Groq call costing a fraction of a cent. Off by default so "
            "browsing never spends money. The model can only shrink or veto a "
            "trade — never enlarge one."
        )

    st.divider()

    # --- live actions ---
    st.markdown("**Run a cycle**")
    st.caption("Fetches live chains and runs the full pipeline. Submits nothing.")
    if st.button("▶  Dry run now", width="stretch", type="primary"):
        st.session_state["cycle_pending"] = True

    show_raw = st.toggle("Show raw JSON in tables", value=False)

    st.divider()
    st.caption(f"data/chains/{selected_date}  ·  {len(dates)} day(s) recorded")


# --- header ---------------------------------------------------------------

head_left, head_right = st.columns([3, 2])
with head_left:
    st.markdown("## Pin Desk")
    st.caption(
        "Maps dealer gamma positioning, sells defined-risk premium around the "
        "pin, and lets a deterministic risk kernel veto anything the model proposes."
    )
with head_right:
    cli_symbols, cli_error = held_symbols()
    infra = []
    infra.append(
        pill("ALPACA CLI", "green") if cli_error is None else pill("CLI OFFLINE", "amber")
    )
    infra.append(pill("ADVISOR ON", "blue") if use_advisor else pill("DETERMINISTIC", "muted"))
    st.markdown(
        f'<div style="text-align:right; padding-top:18px;">{" ".join(infra)}</div>',
        unsafe_allow_html=True,
    )
    if cli_error is None and cli_symbols is not None:
        st.markdown(
            f'<div class="pd-sub" style="text-align:right;">'
            f"broker holds {len(cli_symbols)} leg(s)</div>",
            unsafe_allow_html=True,
        )

# Run the cycle above the tabs so its result is visible regardless of tab.
if st.session_state.pop("cycle_pending", False):
    try:
        with st.spinner("Fetching live chains and running the full pipeline..."):
            result = run_cycle(
                build_clients(),
                underlyings=UNDERLYINGS,
                nav=nav,
                max_dte=max_dte,
                live=False,
                use_advisor=use_advisor,
            )
        st.success(result.summary)
        cyc = st.columns(4)
        cyc[0].metric("Opened", len(result.opened))
        cyc[1].metric("Stood down", len(result.stood_down))
        cyc[2].metric("Vetoed", len(result.vetoed))
        cyc[3].metric("Book risk", f"${result.book_risk:,.0f}")
        for underlying, rules in result.vetoed:
            st.warning(f"**{underlying}** vetoed — {', '.join(rules)}")
        with st.expander("Cycle notes"):
            for err in result.errors:
                st.write(f"• {err}")
    except Exception as exc:
        st.error(f"Live cycle failed: {exc}")

tab_map, tab_decision, tab_book, tab_about = st.tabs(
    ["Gamma Map", "Decision & Risk", "Blotter & Journal", "About"]
)


# --- tab: gamma map ---------------------------------------------------

with tab_map:
    chain = load_chain(selected_symbol, selected_date)
    if chain is None:
        st.warning(f"No recorded chain for {selected_symbol} on {selected_date}.")
    else:
        view = market_view(chain, max_dte, band=band)
        regime = view["regime"]
        flip = view["flip"]

        cards = st.columns(5)
        cards[0].markdown(card("Spot", f"{view['spot']:,.2f}", selected_symbol),
                          unsafe_allow_html=True)
        cards[1].markdown(
            card(
                "Flip point",
                f"{flip:,.2f}" if flip else "—",
                f"{(view['spot'] - flip) / view['spot'] * 100:+.2f}% from spot"
                if flip else "none in band",
            ),
            unsafe_allow_html=True,
        )
        cards[2].markdown(
            card("Pin strike", f"{view['pin']:,.2f}" if view["pin"] else "—",
                 "heaviest positive gamma"),
            unsafe_allow_html=True,
        )
        cards[3].markdown(
            card("Net GEX", f"${view['net_gex'] / 1e9:,.2f}B", "per 1% move"),
            unsafe_allow_html=True,
        )
        cards[4].markdown(
            card("Regime", pill(REGIME_LABEL[regime], REGIME_TONE[regime]),
                 f"DTE ≤ {max_dte}"),
            unsafe_allow_html=True,
        )

        st.write("")
        if regime == "positive_gamma":
            st.success(
                "**Dealers dampen moves here.** Hedging flow leans against price, "
                "so the tape tends to hold a range — the desk sells premium "
                "around the pin."
            )
        elif regime == "negative_gamma":
            st.error(
                "**Dealers amplify moves here.** Hedging flow leans with price, "
                "so moves extend — the desk stands down rather than selling "
                "premium into it."
            )
        else:
            st.warning(
                "No flip point inside the swept band — regime undetermined, so "
                "the desk stands down. Widen the sweep in the sidebar to look "
                "further out."
            )

        chart_l, chart_r = st.columns([3, 2])
        with chart_l:
            st.plotly_chart(gamma_chart(view, selected_symbol), width="stretch")
        with chart_r:
            st.plotly_chart(profile_chart(view, selected_symbol), width="stretch")
            st.caption(
                "The swept curve the flip point is interpolated from — where it "
                "crosses zero is the regime boundary."
            )

        with st.expander(f"Heaviest {top_n} strikes by |GEX|", expanded=False):
            top = view["by_strike"].reindex(
                view["by_strike"]["gex"].abs().sort_values(ascending=False).index
            ).head(top_n).copy()
            top["side"] = top["gex"].map(lambda g: "dampening" if g >= 0 else "amplifying")
            top["gex ($B)"] = (top["gex"] / 1e9).round(3)
            st.dataframe(
                top[["strike", "gex ($B)", "open_interest", "side"]].rename(
                    columns={"open_interest": "open interest"}
                ),
                width="stretch", hide_index=True,
                column_config={
                    "gex ($B)": st.column_config.NumberColumn(format="%.3f"),
                    "open interest": st.column_config.NumberColumn(format="%d"),
                },
            )
            if show_raw:
                st.json(top.to_dict(orient="records"))


# --- tab: decision & risk ---------------------------------------------

with tab_decision:
    book = BookState(nav=nav, open_risk=0.0, positions_by_underlying={})
    overview_rows = []
    detail_by_symbol = {}

    for symbol in UNDERLYINGS:
        chain = load_chain(symbol, selected_date)
        if chain is None:
            overview_rows.append({"underlying": symbol, "status": "no data"})
            continue
        view = market_view(chain, max_dte, band=band)
        proposal = propose(
            chain, spot=view["spot"], pin=view["pin"], flip=view["flip"],
            regime=view["regime"], nav=nav,
            short_delta=short_delta, wing_width=wing_width,
        )
        if proposal is None:
            overview_rows.append({
                "underlying": symbol, "status": "stood down",
                "regime": view["regime"], "contracts": 0, "risk": 0.0,
            })
            continue

        verdict = evaluate(proposal, book)
        detail_by_symbol[symbol] = (proposal, verdict, view)
        overview_rows.append({
            "underlying": symbol,
            "status": "approved" if verdict.approved else "vetoed",
            "regime": view["regime"],
            "structure": proposal.structure,
            "contracts": proposal.contracts,
            "credit": proposal.total_credit,
            "risk": proposal.total_risk,
        })
        if verdict.approved:
            book = BookState(
                nav=book.nav,
                open_risk=book.open_risk + proposal.total_risk,
                positions_by_underlying={
                    **(book.positions_by_underlying or {}),
                    symbol: book.positions_in(symbol) + 1,
                },
            )

    cap = nav * MAX_PORTFOLIO_RISK_PCT
    used = book.open_risk / cap if cap else 0.0
    approved_n = sum(1 for r in overview_rows if r.get("status") == "approved")
    vetoed_n = sum(1 for r in overview_rows if r.get("status") == "vetoed")
    stood_n = sum(1 for r in overview_rows if r.get("status") == "stood down")

    top = st.columns(4)
    top[0].markdown(card("Approved", str(approved_n), "passed all gates"),
                    unsafe_allow_html=True)
    top[1].markdown(card("Vetoed", str(vetoed_n), "refused by the kernel"),
                    unsafe_allow_html=True)
    top[2].markdown(card("Stood down", str(stood_n), "wrong regime"),
                    unsafe_allow_html=True)
    top[3].markdown(
        card("Book risk", f"${book.open_risk:,.0f}",
             f"{used:.0%} of ${cap:,.0f} cap"),
        unsafe_allow_html=True,
    )
    st.progress(min(used, 1.0))

    st.write("")
    st.dataframe(
        pd.DataFrame(overview_rows), width="stretch", hide_index=True,
        column_config={
            "credit": st.column_config.NumberColumn("credit", format="$%.0f"),
            "risk": st.column_config.NumberColumn("at risk", format="$%.0f"),
        },
    )

    st.divider()
    st.markdown(f"#### {selected_symbol}")

    if selected_symbol not in detail_by_symbol:
        st.info(
            f"{selected_symbol} produced no proposal at these settings - either "
            "the regime is wrong or sizing rounded below one contract."
        )
    else:
        proposal, verdict, view = detail_by_symbol[selected_symbol]

        meta = st.columns(4)
        meta[0].markdown(card("Structure", proposal.structure.replace("_", " "),
                              f"{proposal.dte}d to expiry"), unsafe_allow_html=True)
        meta[1].markdown(card("Contracts", str(proposal.contracts),
                              "deterministic size"), unsafe_allow_html=True)
        meta[2].markdown(card("Credit", f"${proposal.total_credit:,.0f}",
                              f"${proposal.credit:.2f}/spread"), unsafe_allow_html=True)
        meta[3].markdown(card("At risk", f"${proposal.total_risk:,.0f}",
                              f"{proposal.total_risk / nav:.2%} of NAV"),
                         unsafe_allow_html=True)

        st.write("")
        legs_df = pd.DataFrame([
            {"side": l.side, "type": l.option_type, "strike": l.strike,
             "delta": l.delta, "mid": l.mid, "open interest": l.open_interest}
            for l in proposal.legs
        ])
        st.dataframe(
            legs_df, width="stretch", hide_index=True,
            column_config={
                "delta": st.column_config.NumberColumn(format="%.3f"),
                "mid": st.column_config.NumberColumn(format="$%.2f"),
                "open interest": st.column_config.NumberColumn(format="%d"),
            },
        )
        st.caption(proposal.rationale)

        final_proposal = proposal
        if use_advisor:
            st.divider()
            st.markdown("#### AI advisor")
            with st.spinner("Consulting..."):
                advice = consult(proposal, net_gex=view["net_gex"])
            if advice.available and advice.view:
                a1, a2 = st.columns([1, 3])
                tone = {"proceed": "green", "reduce": "amber", "abstain": "red"}
                a1.markdown(
                    card("Stance", pill(advice.view.stance.upper(),
                                        tone.get(advice.view.stance, "muted")),
                         f"conviction {advice.view.conviction:.2f}"),
                    unsafe_allow_html=True,
                )
                a2.write(advice.view.rationale)
                for c in advice.view.concerns:
                    a2.markdown(f"- {c}")
                adjusted, note = apply_advice(proposal, advice)
                if adjusted is None:
                    st.error(f"Advisor declined - {note}")
                    final_proposal = None
                else:
                    final_proposal = adjusted
                    if adjusted.contracts != proposal.contracts:
                        st.warning(
                            f"Size cut {proposal.contracts} -> {adjusted.contracts} "
                            "contracts. The model can only shrink a position, "
                            "never enlarge one."
                        )
                    else:
                        st.success("Full deterministic size retained.")
            else:
                st.warning(
                    f"Advisor unavailable ({advice.error}). Trading "
                    "deterministically - an outage must not halt the desk."
                )

        st.divider()
        st.markdown("#### Risk kernel")
        if final_proposal is None:
            st.info("No structure survived the advisor step; gates not evaluated.")
        else:
            final_verdict = evaluate(final_proposal, book)
            failed = {v.rule: v.detail for v in final_verdict.vetoes}
            passed_n = len(GATES) - len(failed)

            if final_verdict.approved:
                st.markdown(pill(f"APPROVED - {passed_n}/{len(GATES)} GATES PASSED",
                                 "green"), unsafe_allow_html=True)
            else:
                st.markdown(pill(f"VETOED - {len(failed)}/{len(GATES)} GATES FAILED",
                                 "red"), unsafe_allow_html=True)
            st.write("")

            # Every gate, always - the record shows what was checked, not
            # only what failed.
            for gate in GATES:
                name = gate.__name__.replace("gate_", "")
                if name in failed:
                    st.markdown(
                        f'<div class="pd-gate pd-gate-fail">'
                        f'<span class="pd-gate-name">FAIL {name}</span>'
                        f'<span class="pd-gate-detail">{failed[name]}</span></div>',
                        unsafe_allow_html=True,
                    )
                else:
                    doc = (gate.__doc__ or "").strip().splitlines()[0]
                    st.markdown(
                        f'<div class="pd-gate pd-gate-pass">'
                        f'<span class="pd-gate-name">PASS {name}</span>'
                        f'<span class="pd-gate-detail">{doc}</span></div>',
                        unsafe_allow_html=True,
                    )


# --- tab: blotter & journal ---------------------------------------------

with tab_book:
    st.subheader("Open positions (blotter)")
    blotter = load_blotter()
    if not blotter:
        st.info("No open positions.")
    else:
        rows = [
            {
                "underlying": p["underlying"],
                "structure": p["structure"],
                "expiration": p["expiration"],
                "contracts": p["contracts"],
                "entry credit": p["entry_credit"],
                "opened on": p["opened_on"],
            }
            for p in blotter
        ]
        st.dataframe(pd.DataFrame(rows), width='stretch', hide_index=True)

    st.divider()
    st.subheader("Journal — every decision, including refusals")
    stats = summarise()
    if stats["records"] == 0:
        st.info("No journal entries yet. Run `pindesk run` or the live-cycle button.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Cycles run", stats["cycles"])
        c2.metric("Proposals made", stats["proposed"])
        c3.metric("Approved", stats["approved"])
        c4.metric("Vetoed", stats["vetoed"])

        if stats["vetoes_by_rule"]:
            st.plotly_chart(veto_chart(stats["vetoes_by_rule"]), width='stretch')

        with st.expander(f"Recent journal entries (last 25 of {stats['records']})"):
            records = read_all()[-25:][::-1]
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "time": r.get("timestamp", "")[:19],
                            "underlying": r.get("underlying"),
                            "action": r.get("action"),
                            "regime": r.get("regime"),
                            "mode": r.get("mode"),
                        }
                        for r in records
                    ]
                ),
                width='stretch',
                hide_index=True,
            )


# --- tab: about ---------------------------------------------------------

with tab_about:
    st.markdown(
        f"""
### The thesis

Market makers are short the options retail is long. To stay hedged they buy
weakness and sell strength — which pins price near the strikes carrying the
heaviest open interest. This desk maps that pressure across the chain, finds
the strike price where net dealer gamma flips sign, and sells defined-risk
premium around the pin **only** while dealers are long gamma (the range-bound
regime). When the flip point crosses spot, the desk stands down rather than
selling premium into a trending, dealer-short-gamma market.

The map's key input — open interest — is a dated, end-of-day figure, not the
free options feed's 15-minute-delayed quote. That is a deliberate choice: the
single biggest constraint on this event does not bind this strategy.

### The risk kernel — {len(GATES)} deterministic gates

Every proposal is scored against all {len(GATES)} gates below; the check does
not stop at the first failure, so the record shows how badly a trade failed,
not just that it did.
"""
    )
    gate_table = pd.DataFrame(
        {
            "gate": [g.__name__.replace("gate_", "") for g in GATES],
            "refuses when": [
                (g.__doc__ or "").strip().splitlines()[0] for g in GATES
            ],
        }
    )
    st.dataframe(gate_table, width='stretch', hide_index=True)

    st.markdown(
        """
### The AI layer — a bounded seat, not the driver

The model sits between the deterministic proposal and the risk kernel above.
Its entire action space is **abstain, or a conviction dial in [0, 1]** that
scales position size. It cannot choose strikes, move an expiration, or change
the structure — and conviction is clamped at 1.0, so it can only ever make the
desk *more* conservative than the deterministic system already decided, never
less. If the model is unreachable, the desk trades deterministically and
records that it did.

### Alpaca infrastructure

- **Trading API** for account state, option contracts (open interest), and
  multi-leg (`mleg`) order construction and submission.
- **Market Data API** for option snapshots (greeks, IV, quotes).
- **CLI-driven scheduled loop** (`pindesk run`) for the autonomous cycle, and
  this **dashboard's live-cycle button** for an interactive, on-demand run —
  covering the MCP-or-CLI requirement twice over.
- Every order is a defined-risk multi-leg structure; the risk kernel makes
  uncovered short legs structurally unreachable before Alpaca would reject one.
"""
    )
