"""Tests for the LLM advisor.

Nearly all of these defend one invariant: **the model can only shrink a
position, never grow one.** That is the entire reason the advisor is safe to
put in a trading loop, and it is not a property that announces itself when it
breaks — a conviction of 1.4 silently becoming a 40% larger position looks like
a good day until it isn't.

The rest cover graceful degradation. The advisor is advisory; if it cannot be
reached, the desk keeps trading deterministically and says so.
"""

from __future__ import annotations

import datetime as dt

import pytest

from pindesk.advisor import Advice, AdvisorView, apply, consult
from pindesk.strategy import Leg, Proposal


def leg(side: str, option_type: str, strike: float, mid: float = 1.0) -> Leg:
    return Leg(
        symbol=f"SPY260904{option_type[0].upper()}{strike:08.0f}",
        side=side,
        option_type=option_type,
        strike=strike,
        mid=mid,
        delta=0.18 if option_type == "call" else -0.18,
        open_interest=10_000,
        bid=mid * 0.95,
        ask=mid * 1.05,
    )


def proposal(**overrides) -> Proposal:
    defaults = dict(
        underlying="SPY",
        structure="iron_condor",
        expiration="2026-09-04",
        dte=8,
        legs=(
            leg("sell", "put", 760.0, 1.50),
            leg("buy", "put", 755.0, 0.95),
            leg("sell", "call", 783.0, 1.20),
            leg("buy", "call", 788.0, 0.45),
        ),
        credit=1.21,
        max_loss=3.79,
        contracts=10,
        spot=772.0,
        pin=780.0,
        flip=768.0,
        regime="positive_gamma",
        rationale="test",
        notes=(),
    )
    return Proposal(**{**defaults, **overrides})


def advice(stance: str = "proceed", conviction: float = 1.0) -> Advice:
    return Advice(
        available=True,
        view=AdvisorView(
            stance=stance, conviction=conviction, concerns=[], rationale="because"
        ),
    )


class TestCannotIncreaseSize:
    """The invariant the whole design rests on."""

    def test_full_conviction_does_not_exceed_deterministic_size(self):
        adjusted, _ = apply(proposal(contracts=10), advice(conviction=1.0))
        assert adjusted is not None
        assert adjusted.contracts == 10

    def test_conviction_above_one_is_rejected_by_the_schema(self):
        """Pydantic is the first line: the model cannot even express >1."""
        with pytest.raises(Exception):
            AdvisorView(stance="proceed", conviction=1.5, rationale="r")

    def test_conviction_above_one_is_clamped_even_if_it_gets_through(self):
        """The second line, in case validation is ever bypassed or loosened."""
        rogue = AdvisorView.model_construct(
            stance="proceed", conviction=9.0, concerns=[], rationale="r"
        )
        adjusted, _ = apply(proposal(contracts=10), Advice(available=True, view=rogue))
        assert adjusted is not None
        assert adjusted.contracts == 10, "advisor must never size above deterministic"

    def test_negative_conviction_cannot_invert_anything(self):
        rogue = AdvisorView.model_construct(
            stance="proceed", conviction=-3.0, concerns=[], rationale="r"
        )
        adjusted, note = apply(proposal(contracts=10), Advice(available=True, view=rogue))
        assert adjusted is None
        assert "below 1" in note

    def test_size_is_never_above_input_across_the_whole_range(self):
        for hundredths in range(0, 101):
            conviction = hundredths / 100
            adjusted, _ = apply(proposal(contracts=7), advice(conviction=conviction))
            if adjusted is not None:
                assert adjusted.contracts <= 7


class TestReducingAndAbstaining:
    def test_half_conviction_halves_the_position(self):
        adjusted, note = apply(proposal(contracts=10), advice("reduce", 0.5))
        assert adjusted is not None
        assert adjusted.contracts == 5
        assert "10 -> 5" in note

    def test_abstain_drops_the_trade(self):
        adjusted, note = apply(proposal(), advice("abstain", 0.0))
        assert adjusted is None
        assert "abstained" in note

    def test_conviction_that_rounds_below_one_contract_drops_the_trade(self):
        """Half of one contract is not half a trade; it is no trade."""
        adjusted, note = apply(proposal(contracts=1), advice("reduce", 0.4))
        assert adjusted is None
        assert "below 1" in note

    def test_reducing_leaves_the_structure_untouched(self):
        """Only size may change — never strikes, expiry, or legs."""
        original = proposal(contracts=10)
        adjusted, _ = apply(original, advice("reduce", 0.6))
        assert adjusted is not None
        assert adjusted.legs == original.legs
        assert adjusted.expiration == original.expiration
        assert adjusted.credit == original.credit
        assert adjusted.structure == original.structure

    def test_risk_falls_with_size(self):
        original = proposal(contracts=10)
        adjusted, _ = apply(original, advice("reduce", 0.5))
        assert adjusted is not None
        assert adjusted.total_risk < original.total_risk


class TestGracefulDegradation:
    def test_unavailable_advisor_leaves_the_proposal_intact(self):
        """An API outage must not stop the desk."""
        original = proposal(contracts=10)
        adjusted, note = apply(original, Advice(available=False, view=None, error="timeout"))
        assert adjusted is original
        assert "advisor skipped" in note
        assert "timeout" in note

    def test_missing_api_key_is_reported_not_raised(self, monkeypatch):
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        result = consult(proposal())
        assert not result.available
        assert "GROQ_API_KEY" in (result.error or "")

    def test_api_failure_is_caught_not_raised(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "test-key")

        class Exploding:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        raise RuntimeError("connection reset")

        result = consult(proposal(), client=Exploding())
        assert not result.available
        assert "connection reset" in (result.error or "")

    def test_empty_content_is_handled(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "test-key")

        class Empty:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        message = type("M", (), {"content": None})()
                        choice = type("C", (), {"message": message})()
                        return type("R", (), {"choices": [choice]})()

        result = consult(proposal(), client=Empty())
        assert not result.available

    def test_malformed_json_is_handled(self, monkeypatch):
        """The model returning non-JSON, or JSON that fails validation, must
        degrade to unavailable rather than raise into the trading loop."""
        monkeypatch.setenv("GROQ_API_KEY", "test-key")

        class Garbled:
            class chat:
                class completions:
                    @staticmethod
                    def create(**kwargs):
                        message = type("M", (), {"content": "not json at all"})()
                        choice = type("C", (), {"message": message})()
                        return type("R", (), {"choices": [choice]})()

        result = consult(proposal(), client=Garbled())
        assert not result.available


def _fake_groq_client(captured: dict, view: AdvisorView):
    class Fake:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    captured.update(kwargs)
                    message = type("M", (), {"content": view.model_dump_json()})()
                    choice = type("C", (), {"message": message})()
                    return type("R", (), {"choices": [choice]})()

    return Fake()


class TestConsultWiring:
    def test_sends_the_numbers_the_model_needs(self, monkeypatch):
        """The prompt must carry spot, flip, pin and the legs, or the model
        is guessing rather than reading."""
        monkeypatch.setenv("GROQ_API_KEY", "test-key")
        captured: dict = {}
        client = _fake_groq_client(
            captured, AdvisorView(stance="proceed", conviction=1.0, rationale="ok")
        )

        consult(proposal(), net_gex=1.98e9, client=client)
        content = captured["messages"][1]["content"]
        assert captured["messages"][0]["role"] == "system"
        assert "772.00" in content  # spot
        assert "768.00" in content  # flip
        assert "780.00" in content  # pin
        assert "1.98B" in content  # net gamma
        assert "iron_condor" in content
        assert captured["model"] == "openai/gpt-oss-120b"
        assert captured["response_format"]["type"] == "json_schema"
        assert captured["response_format"]["json_schema"]["strict"] is True

    def test_uses_a_bounded_output(self, monkeypatch):
        monkeypatch.setenv("GROQ_API_KEY", "test-key")
        captured: dict = {}
        client = _fake_groq_client(
            captured, AdvisorView(stance="proceed", conviction=1.0, rationale="ok")
        )

        consult(proposal(), client=client)
        assert captured["max_tokens"] <= 4000
        assert "risk advisor" in captured["messages"][0]["content"]

    def test_strict_schema_requires_every_field(self, monkeypatch):
        """Groq's strict mode needs every property in `required` — Pydantic's
        own model_json_schema() would omit `concerns` since it has a default."""
        monkeypatch.setenv("GROQ_API_KEY", "test-key")
        captured: dict = {}
        client = _fake_groq_client(
            captured, AdvisorView(stance="proceed", conviction=1.0, rationale="ok")
        )

        consult(proposal(), client=client)
        schema = captured["response_format"]["json_schema"]["schema"]
        assert set(schema["required"]) == {"stance", "conviction", "concerns", "rationale"}
        assert schema["additionalProperties"] is False


class TestSchema:
    def test_stance_is_constrained(self):
        with pytest.raises(Exception):
            AdvisorView(stance="buy_everything", conviction=1.0, rationale="r")

    def test_concerns_defaults_to_empty(self):
        view = AdvisorView(stance="proceed", conviction=1.0, rationale="r")
        assert view.concerns == []
