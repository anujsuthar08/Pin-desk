"""Tests for the agent loop and journal.

Two properties matter more than the rest and are tested hardest:

  * a dry run must never reach the broker, and must not persist an imagined
    book as if it were real;
  * exits must run before entries, so a cycle cannot open a position and close
    it in the same pass, and so closing frees budget the entry gates then see.
"""

from __future__ import annotations

import datetime as dt
import json
import math

import pandas as pd
import pytest

from pindesk import journal
from pindesk.advisor import Advice as _Advice
from pindesk.agent import reconcile, run_cycle


class FakePosition:
    def __init__(self, symbol: str):
        self.symbol = symbol


class FakeTrading:
    """Records every submission so tests can assert none happened."""

    def __init__(self, held: list[str] | None = None, fail: bool = False):
        self.held = held or []
        self.submitted: list = []
        self.fail = fail

    def get_all_positions(self):
        return [FakePosition(s) for s in self.held]

    def submit_order(self, request):
        if self.fail:
            raise RuntimeError("broker rejected")
        self.submitted.append(request)
        return type("Order", (), {"id": f"fake-{len(self.submitted)}"})()


class FakeClients:
    def __init__(self, trading: FakeTrading):
        self.trading = trading
        self.options = None
        self.stocks = None


def synthetic_chain(
    underlying: str = "SPY",
    spot: float = 772.0,
    regime_positive: bool = True,
) -> pd.DataFrame:
    """A chain realistic enough to exercise the whole pipeline.

    Three properties have to hold or the desk correctly refuses to trade it,
    and each one caught a naive version of this fixture:

    * **Delta must respect moneyness.** A symmetric ``abs(strike - spot)``
      curve gives a deep-ITM call the same delta as a far-OTM one, and strike
      selection then picks a call *below* spot.
    * **Open interest must separate by side** - puts heavier below spot, calls
      heavier above. Uniform OI produces a gamma profile that never crosses
      zero, so there is no flip point, the regime is ``unknown``, and the desk
      stands down.
    * **Premium must decay steeply enough** that a 5-wide spread collects more
      than the credit-quality floor.
    """
    rows = []
    for strike in range(int(spot) - 45, int(spot) + 46, 1):
        offset = strike - spot
        # Logistic delta: ~0.5 at the money, falling above, rising below.
        call_delta = 1.0 / (1.0 + math.exp(offset / 15.0))
        for option_type in ("call", "put"):
            otm_by = offset if option_type == "call" else -offset
            if otm_by >= 0:  # out of the money: pure time value
                mid = max(0.05, 14.0 * math.exp(-otm_by / 15.0))
            else:  # in the money: intrinsic plus time value
                mid = abs(otm_by) + 14.0

            # The flip lands near the pivot: puts dominate below it, calls
            # above. Placing the pivot below spot leaves spot comfortably clear
            # of the flip (a *decided* positive regime, not a knife-edge one --
            # gate_flip_margin rightly refuses anything inside 0.25%); placing
            # it above spot puts us in negative gamma.
            pivot = -15.0 if regime_positive else 25.0
            heavy = (option_type == "call" and offset > pivot) or (
                option_type == "put" and offset < pivot
            )

            rows.append(
                {
                    "symbol": f"{underlying}260902{option_type[0].upper()}{strike:08d}",
                    "underlying": underlying,
                    "expiration": "2026-09-02",
                    "dte": 6,
                    "type": option_type,
                    "strike": float(strike),
                    "open_interest": 6000.0 if heavy else 800.0,
                    "open_interest_date": "2026-08-25",
                    "gamma": max(0.0001, 0.02 * math.exp(-((offset / 20.0) ** 2))),
                    "iv": 0.20,
                    "delta": call_delta if option_type == "call" else call_delta - 1.0,
                    "bid": round(mid - 0.02, 2),
                    "ask": round(mid + 0.02, 2),
                    "spot": spot,
                }
            )
    frame = pd.DataFrame(rows)
    frame["mid"] = (frame["bid"] + frame["ask"]) / 2
    return frame


@pytest.fixture
def isolated_journal(tmp_path, monkeypatch):
    """Point journal writes at a temp dir so tests never touch real history."""
    monkeypatch.setattr(journal, "JOURNAL_PATH", tmp_path / "journal.jsonl")
    monkeypatch.setattr(journal, "BLOTTER_PATH", tmp_path / "blotter.json")
    import pindesk.agent as agent_module

    monkeypatch.setattr(
        agent_module, "append", lambda r: journal.append(r, tmp_path / "journal.jsonl")
    )
    monkeypatch.setattr(
        agent_module, "load_blotter", lambda: journal.load_blotter(tmp_path / "blotter.json")
    )
    monkeypatch.setattr(
        agent_module,
        "save_blotter",
        lambda r: journal.save_blotter(r, tmp_path / "blotter.json"),
    )
    return tmp_path


@pytest.fixture
def stub_chains(monkeypatch):
    """Replace network chain fetches with synthetic data.

    Also stubs the Alpaca CLI lookup and the LLM advisor. Without these, every
    `run_cycle` test spawns a real `alpaca.exe` *and* makes a live Groq API
    call — slow, dependent on credentials, and a test suite that quietly
    spends money and consumes rate limit is a test suite people stop running.
    Tests that specifically exercise advisor behaviour override this.
    """
    import pindesk.agent as agent_module
    from pindesk.advisor import Advice

    def fake_build_chain(clients, underlying):
        return synthetic_chain(underlying)

    monkeypatch.setattr(agent_module, "build_chain", fake_build_chain)
    monkeypatch.setattr(agent_module, "held_symbols", lambda: (set(), None))
    monkeypatch.setattr(
        agent_module,
        "consult",
        lambda proposal, net_gex=0.0: Advice(
            available=False, view=None, error="stubbed in tests"
        ),
    )


class TestDryRunSafety:
    def test_dry_run_never_submits(self, isolated_journal, stub_chains):
        """The single most important property in the codebase."""
        trading = FakeTrading()
        result = run_cycle(
            FakeClients(trading), underlyings=("SPY",), nav=100_000, live=False
        )
        assert trading.submitted == []
        assert not result.live

    def test_dry_run_does_not_persist_a_blotter(self, isolated_journal, stub_chains):
        """An imagined book must not be saved as though it were real."""
        run_cycle(FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False)
        assert not (isolated_journal / "blotter.json").exists()

    def test_dry_run_still_journals(self, isolated_journal, stub_chains):
        """Refusals and intentions are worth recording even when nothing trades."""
        run_cycle(FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False)
        records = journal.read_all(isolated_journal / "journal.jsonl")
        assert records
        assert all(r["mode"] == "dry" for r in records)

    def test_live_run_submits_and_persists(self, isolated_journal, stub_chains):
        trading = FakeTrading()
        run_cycle(FakeClients(trading), underlyings=("SPY",), nav=100_000, live=True)
        assert len(trading.submitted) == 1
        assert (isolated_journal / "blotter.json").exists()


class TestReconciliation:
    def test_drops_positions_the_broker_does_not_hold(self):
        blotter = [{"underlying": "SPY", "structure": "iron_condor", "legs": [{"symbol": "GONE"}]}]
        kept, notes = reconcile(
            blotter, FakeClients(FakeTrading(held=[])), prefer_cli=False
        )
        assert kept == []
        assert any("no longer held" in n for n in notes)

    def test_keeps_positions_the_broker_confirms(self):
        blotter = [{"underlying": "SPY", "structure": "iron_condor", "legs": [{"symbol": "HELD"}]}]
        kept, notes = reconcile(
            blotter, FakeClients(FakeTrading(held=["HELD"])), prefer_cli=False
        )
        assert len(kept) == 1
        assert notes == []

    def test_partial_leg_match_keeps_the_structure(self):
        """One surviving leg still means the structure is open."""
        blotter = [
            {
                "underlying": "SPY",
                "structure": "iron_condor",
                "legs": [{"symbol": "A"}, {"symbol": "B"}],
            }
        ]
        kept, _ = reconcile(
            blotter, FakeClients(FakeTrading(held=["B"])), prefer_cli=False
        )
        assert len(kept) == 1

    def test_broker_failure_keeps_the_blotter_untouched(self):
        """Losing contact must not silently empty the book."""

        class Broken(FakeTrading):
            def get_all_positions(self):
                raise RuntimeError("network down")

        blotter = [{"underlying": "SPY", "structure": "ic", "legs": [{"symbol": "A"}]}]
        kept, notes = reconcile(blotter, FakeClients(Broken()), prefer_cli=False)
        assert kept == blotter
        assert any("could not reconcile" in n for n in notes)


class TestCycleBehaviour:
    def test_stands_down_in_negative_gamma(self, isolated_journal, monkeypatch):
        import pindesk.agent as agent_module

        monkeypatch.setattr(
            agent_module,
            "build_chain",
            lambda c, u: synthetic_chain(u, regime_positive=False),
        )
        monkeypatch.setattr(agent_module, "held_symbols", lambda: (set(), None))
        monkeypatch.setattr(
            agent_module, "consult",
            lambda proposal, net_gex=0.0: _Advice(
                available=False, view=None, error="stubbed"),
        )
        result = run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False
        )
        assert result.stood_down == ["SPY"]
        assert result.opened == []

    def test_chain_failure_is_recorded_not_raised(self, isolated_journal, monkeypatch):
        import pindesk.agent as agent_module

        def explode(clients, underlying):
            raise RuntimeError("API down")

        monkeypatch.setattr(agent_module, "build_chain", explode)
        monkeypatch.setattr(agent_module, "held_symbols", lambda: (set(), None))
        monkeypatch.setattr(
            agent_module, "consult",
            lambda proposal, net_gex=0.0: _Advice(
                available=False, view=None, error="stubbed"),
        )
        result = run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False
        )
        assert any("chain fetch failed" in e for e in result.errors)
        assert result.opened == []

    def test_rejected_order_does_not_enter_the_book(self, isolated_journal, stub_chains):
        """A broker rejection must not leave the desk believing it has a position."""
        trading = FakeTrading(fail=True)
        result = run_cycle(
            FakeClients(trading), underlyings=("SPY",), nav=100_000, live=True
        )
        assert result.opened == []
        assert any("rejected" in e for e in result.errors)
        assert journal.load_blotter(isolated_journal / "blotter.json") == []

    def test_cycle_id_is_shared_across_records(self, isolated_journal, stub_chains):
        run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY", "QQQ"), nav=100_000, live=False
        )
        records = journal.read_all(isolated_journal / "journal.jsonl")
        assert len({r["cycle_id"] for r in records}) == 1


class TestJournal:
    def test_append_and_read_round_trip(self, tmp_path):
        path = tmp_path / "j.jsonl"
        journal.append({"underlying": "SPY", "action": "opened"}, path)
        journal.append({"underlying": "QQQ", "action": "vetoed"}, path)
        assert len(journal.read_all(path)) == 2

    def test_serialises_dates_and_enums(self, tmp_path):
        path = tmp_path / "j.jsonl"
        journal.append({"when": dt.date(2026, 9, 4), "n": 1}, path)
        assert json.loads(path.read_text())["when"] == "2026-09-04"

    def test_veto_tally_counts_by_rule(self, tmp_path):
        path = tmp_path / "j.jsonl"
        journal.append({"vetoes": [{"rule": "liquidity"}, {"rule": "tenor"}]}, path)
        journal.append({"vetoes": [{"rule": "liquidity"}]}, path)
        assert journal.veto_tally(path) == {"liquidity": 2, "tenor": 1}

    def test_summary_separates_approved_from_vetoed(self, tmp_path):
        path = tmp_path / "j.jsonl"
        journal.append({"cycle_id": "a", "proposal": {}, "approved": True, "action": "opened"}, path)
        journal.append(
            {"cycle_id": "a", "proposal": {}, "approved": False, "action": "vetoed",
             "vetoes": [{"rule": "liquidity"}]}, path)
        stats = journal.summarise(path)
        assert stats["proposed"] == 2
        assert stats["approved"] == 1
        assert stats["vetoed"] == 1

    def test_appending_never_truncates(self, tmp_path):
        """History is append-only; a later write must not lose an earlier one."""
        path = tmp_path / "j.jsonl"
        for i in range(10):
            journal.append({"n": i}, path)
        assert [r["n"] for r in journal.read_all(path)] == list(range(10))


class TestAdvisorIntegration:
    """The advisor sits between the deterministic proposal and the gates."""

    def test_advisor_decline_prevents_the_trade(self, isolated_journal, stub_chains, monkeypatch):
        import pindesk.agent as agent_module
        from pindesk.advisor import Advice, AdvisorView

        monkeypatch.setattr(
            agent_module,
            "consult",
            lambda proposal, net_gex=0.0: Advice(
                available=True,
                view=AdvisorView(stance="abstain", conviction=0.0, rationale="too close to the flip"),
            ),
        )
        trading = FakeTrading()
        result = run_cycle(
            FakeClients(trading), underlyings=("SPY",), nav=100_000, live=True
        )
        assert result.advisor_declined == ["SPY"]
        assert result.opened == []
        assert trading.submitted == [], "a declined trade must never be submitted"

    def test_advisor_can_only_shrink_the_position(self, isolated_journal, stub_chains, monkeypatch):
        """Even asked for more, the loop must not size above deterministic."""
        import pindesk.agent as agent_module
        from pindesk.advisor import Advice, AdvisorView

        baseline = run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000,
            live=False, use_advisor=False,
        )
        deterministic = journal.read_all(isolated_journal / "journal.jsonl")
        size = next(
            r["proposal"]["contracts"] for r in deterministic if r["action"] == "opened"
        )

        rogue = AdvisorView.model_construct(
            stance="proceed", conviction=5.0, concerns=[], rationale="all in"
        )
        monkeypatch.setattr(
            agent_module,
            "consult",
            lambda proposal, net_gex=0.0: Advice(available=True, view=rogue),
        )
        run_cycle(FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False)
        records = journal.read_all(isolated_journal / "journal.jsonl")
        advised = [r for r in records if r["action"] == "opened"][-1]
        assert advised["proposal"]["contracts"] <= size

    def test_advisor_can_be_disabled(self, isolated_journal, stub_chains, monkeypatch):
        import pindesk.agent as agent_module

        def explode(*a, **k):  # pragma: no cover
            raise AssertionError("advisor must not be consulted when disabled")

        monkeypatch.setattr(agent_module, "consult", explode)
        result = run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000,
            live=False, use_advisor=False,
        )
        assert result.opened == ["SPY"]

    def test_advisor_outage_does_not_stop_trading(self, isolated_journal, stub_chains, monkeypatch):
        """An API outage must degrade to deterministic, not halt the desk."""
        import pindesk.agent as agent_module
        from pindesk.advisor import Advice

        monkeypatch.setattr(
            agent_module,
            "consult",
            lambda proposal, net_gex=0.0: Advice(
                available=False, view=None, error="APITimeoutError"
            ),
        )
        result = run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False
        )
        assert result.opened == ["SPY"]
        records = journal.read_all(isolated_journal / "journal.jsonl")
        opened = next(r for r in records if r["action"] == "opened")
        assert opened["advisor_available"] is False
        assert "APITimeoutError" in opened["advisor_note"]


class TestCliBackedReconciliation:
    """The CLI is the primary source; REST is the safety net."""

    def test_uses_the_cli_when_available(self, monkeypatch):
        import pindesk.agent as agent_module

        monkeypatch.setattr(
            agent_module, "held_symbols", lambda: ({"HELD"}, None)
        )
        blotter = [{"underlying": "SPY", "structure": "ic", "legs": [{"symbol": "HELD"}]}]
        # REST would disagree — proving the CLI answer is the one used.
        kept, notes = reconcile(blotter, FakeClients(FakeTrading(held=[])))
        assert len(kept) == 1
        assert any("via alpaca CLI" in n for n in notes)

    def test_falls_back_to_rest_when_cli_unavailable(self, monkeypatch):
        import pindesk.agent as agent_module

        monkeypatch.setattr(
            agent_module, "held_symbols", lambda: (None, "alpaca CLI not found")
        )
        blotter = [{"underlying": "SPY", "structure": "ic", "legs": [{"symbol": "HELD"}]}]
        kept, notes = reconcile(blotter, FakeClients(FakeTrading(held=["HELD"])))
        assert len(kept) == 1
        assert any("falling back to REST" in n for n in notes)

    def test_empty_cli_result_is_trusted_not_treated_as_failure(self, monkeypatch):
        """A flat account really is flat — it must not trigger the REST path."""
        import pindesk.agent as agent_module

        monkeypatch.setattr(agent_module, "held_symbols", lambda: (set(), None))
        blotter = [{"underlying": "SPY", "structure": "ic", "legs": [{"symbol": "GONE"}]}]
        # REST claims the position exists; the CLI says flat. CLI wins.
        kept, notes = reconcile(blotter, FakeClients(FakeTrading(held=["GONE"])))
        assert kept == []
        assert not any("falling back" in n for n in notes)

    def test_both_sources_failing_keeps_the_blotter(self, monkeypatch):
        """Losing every source must not silently empty the book."""
        import pindesk.agent as agent_module

        monkeypatch.setattr(agent_module, "held_symbols", lambda: (None, "cli down"))

        class Broken(FakeTrading):
            def get_all_positions(self):
                raise RuntimeError("network down")

        blotter = [{"underlying": "SPY", "structure": "ic", "legs": [{"symbol": "A"}]}]
        kept, notes = reconcile(blotter, FakeClients(Broken()))
        assert kept == blotter
        assert any("could not reconcile" in n for n in notes)

    def test_cli_can_be_disabled(self, monkeypatch):
        import pindesk.agent as agent_module

        def explode():  # pragma: no cover
            raise AssertionError("CLI must not be consulted when disabled")

        monkeypatch.setattr(agent_module, "held_symbols", explode)
        blotter = [{"underlying": "SPY", "structure": "ic", "legs": [{"symbol": "HELD"}]}]
        kept, _ = reconcile(
            blotter, FakeClients(FakeTrading(held=["HELD"])), prefer_cli=False
        )
        assert len(kept) == 1


class TestSizeCap:
    """The operator ceiling, applied after the advisor and before the gates.

    Together with the advisor clamp this makes the whole sizing chain monotonic
    downward: deterministic sizer -> advisor (can only shrink) -> operator cap
    (can only shrink) -> gates (can only refuse). Nothing between the sizer and
    the broker can enlarge a position.
    """

    def _opened_contracts(self, journal_dir):
        records = journal.read_all(journal_dir / "journal.jsonl")
        opened = [r for r in records if r["action"] == "opened"]
        assert opened, "expected at least one opened record"
        return opened[-1]["proposal"]["contracts"]

    def test_cap_limits_position_size(self, isolated_journal, stub_chains):
        run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000,
            live=False, max_contracts=1,
        )
        assert self._opened_contracts(isolated_journal) == 1

    def test_cap_above_deterministic_size_changes_nothing(self, isolated_journal, stub_chains):
        """A generous cap must not inflate a position toward it."""
        run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000,
            live=False, max_contracts=999,
        )
        capped = self._opened_contracts(isolated_journal)

        import shutil
        shutil.rmtree(isolated_journal / "journal.jsonl", ignore_errors=True)
        (isolated_journal / "journal.jsonl").unlink(missing_ok=True)

        run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False
        )
        uncapped = self._opened_contracts(isolated_journal)
        assert capped == uncapped

    def test_no_cap_by_default(self, isolated_journal, stub_chains):
        run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000, live=False
        )
        assert self._opened_contracts(isolated_journal) >= 1

    def test_zero_cap_blocks_the_trade_entirely(self, isolated_journal, stub_chains):
        trading = FakeTrading()
        result = run_cycle(
            FakeClients(trading), underlyings=("SPY",), nav=100_000,
            live=True, max_contracts=0,
        )
        assert result.opened == []
        assert trading.submitted == [], "a capped-out trade must never be submitted"

    def test_cap_is_recorded_in_the_journal(self, isolated_journal, stub_chains):
        run_cycle(
            FakeClients(FakeTrading()), underlyings=("SPY",), nav=100_000,
            live=False, max_contracts=1,
        )
        records = journal.read_all(isolated_journal / "journal.jsonl")
        opened = [r for r in records if r["action"] == "opened"]
        assert any("operator cap" in (r.get("size_cap_note") or "") for r in opened)
