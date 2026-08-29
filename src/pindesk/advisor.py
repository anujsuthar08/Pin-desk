"""The model's seat at the desk — deliberately a small one.

The architectural claim of this project is that an LLM asked to be careful is
not a risk control, and that a deterministic gate that rejects the order is. So
the model is given real influence over *whether* and *how much* the desk trades,
and no influence at all over anything it could get catastrophically wrong.

Its entire action space is:

  * ``abstain`` — drop this trade, or
  * a ``conviction`` dial in [0, 1] that scales position size.

That is all. It cannot choose strikes, move an expiration, change the structure,
widen a wing, or raise size. **Conviction is clamped at 1.0**, so the model can
only ever make the desk *more* conservative than the deterministic system had
already decided — never less. The risk kernel then runs afterwards regardless,
and can still veto whatever survives.

If the model is unreachable, slow, or returns something malformed, the desk
carries on deterministically and records that it did. An advisory layer that can
halt trading by failing is not advisory, and an options desk should not go dark
because an API had a bad minute.

Runs on Groq (free, hosted, OpenAI-compatible) rather than a paid API. Nothing
about the safety design is provider-specific — the clamp lives in ``apply()``,
not in ``consult()``, so swapping the model or the host is a one-function change.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from typing import Literal

from pydantic import BaseModel, Field

from .strategy import Proposal

# Groq: free, hosted, OpenAI-compatible. gpt-oss-120b supports strict JSON
# schema mode and has reasoning capability, which matters for a judgement call
# rather than pure extraction. Swap providers by changing this one function's
# transport (consult()) — the schema, the clamp, and apply() do not change.
MODEL = "openai/gpt-oss-120b"
MAX_TOKENS = 2000
TIMEOUT_SECONDS = 30.0
MAX_RETRIES = 1

SYSTEM_PROMPT = """\
You are the risk advisor on an autonomous options desk. The desk sells \
defined-risk iron condors around the "pin" implied by dealer gamma positioning, \
and only ever does so when net dealer gamma is positive (dealers hedge against \
price moves, damping them).

A deterministic system has already chosen the underlying, the strikes, the \
expiration and a maximum position size. Those decisions are not yours to make \
and you cannot change them.

Your job is narrow and specific: judge whether this particular trade deserves \
the full size the deterministic system allotted it, and say so.

You have exactly two levers:
  - stance: "proceed" (take it), "reduce" (take it smaller), "abstain" (skip it)
  - conviction: a multiplier in [0.0, 1.0] applied to position size

You cannot increase size. A conviction of 1.0 means "full allotted size" — it \
is a ceiling, not a target. Reaching for 1.0 by default defeats the purpose of \
your being here.

Reasons to reduce or abstain include: spot sitting very close to a short strike; \
a flip point so near spot that the regime could invert on a small move; thin \
open interest on the legs; a pin that looks incidental rather than structural; \
credit that looks poor for the width; or an unusually wide gap between spot and \
the pin. Reasons NOT to reduce include: general market anxiety, macro opinions, \
news you are speculating about, or a desire to seem prudent. You are reading \
this book, not the world.

Be concrete. Cite the numbers you were given. If nothing is wrong, say so \
plainly and proceed — false caution has a cost too."""


class AdvisorView(BaseModel):
    """The model's structured verdict. Nothing here can enlarge a position."""

    stance: Literal["proceed", "reduce", "abstain"] = Field(
        description="proceed = full allotted size; reduce = smaller; abstain = skip"
    )
    conviction: float = Field(
        ge=0.0,
        le=1.0,
        description="Size multiplier in [0,1]. 1.0 is the deterministic ceiling.",
    )
    concerns: list[str] = Field(
        default_factory=list,
        description="Specific, numeric concerns. Empty if there are none.",
    )
    rationale: str = Field(description="One or two sentences, citing the numbers.")


# Groq's strict JSON-schema mode requires every property in `required` and
# `additionalProperties: false`. Pydantic's own model_json_schema() omits
# fields that carry a default (concerns) from `required`, so this is built by
# hand rather than derived — the model must always emit all four fields, even
# an empty concerns array. Bounds and the enum are still re-checked by
# AdvisorView.model_validate() below regardless of what the API enforces.
_STRICT_SCHEMA = {
    "type": "object",
    "properties": {
        "stance": {"type": "string", "enum": ["proceed", "reduce", "abstain"]},
        "conviction": {"type": "number", "minimum": 0.0, "maximum": 1.0},
        "concerns": {"type": "array", "items": {"type": "string"}},
        "rationale": {"type": "string"},
    },
    "required": ["stance", "conviction", "concerns", "rationale"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Advice:
    """What the advisor concluded, and whether it was actually consulted."""

    available: bool
    view: AdvisorView | None
    error: str | None = None

    @property
    def summary(self) -> str:
        if not self.available:
            return f"advisor unavailable ({self.error}); proceeding deterministically"
        assert self.view is not None
        return (
            f"{self.view.stance} @ conviction {self.view.conviction:.2f} — "
            f"{self.view.rationale}"
        )


def _describe(proposal: Proposal, net_gex: float) -> str:
    """The desk's state, as numbers, with no leading interpretation."""
    legs = "\n".join(
        f"  {leg.side:<4} {leg.option_type:<4} strike {leg.strike:,.1f}  "
        f"delta {leg.delta:+.3f}  mid ${leg.mid:.2f}  open interest {leg.open_interest:,.0f}"
        for leg in proposal.legs
    )
    width = proposal.credit + proposal.max_loss
    pin_text = f"{proposal.pin:,.2f}" if proposal.pin is not None else "none identified"
    flip_text = f"{proposal.flip:,.2f}" if proposal.flip is not None else "none in band"
    distance = (
        f"{(proposal.spot - proposal.flip) / proposal.spot * 100:+.2f}%"
        if proposal.flip is not None
        else "n/a"
    )

    return f"""\
Underlying: {proposal.underlying}
Spot: {proposal.spot:,.2f}
Gamma flip point: {flip_text}  (spot is {distance} from it)
Pin strike: {pin_text}
Net dealer gamma: ${net_gex / 1e9:,.2f}B per 1% move
Regime: {proposal.regime}

Proposed structure: {proposal.structure}, expiring {proposal.expiration} \
({proposal.dte} days out)
{legs}

Credit ${proposal.credit:.2f} against ${proposal.max_loss:.2f} max loss on a \
${width:.2f} wide spread (credit is {proposal.credit / width:.1%} of width).
Deterministic size: {proposal.contracts} contracts, \
${proposal.total_risk:,.0f} at risk, ${proposal.total_credit:,.0f} credit.

Should this trade take its full allotted size?"""


def consult(proposal: Proposal, net_gex: float = 0.0, client=None) -> Advice:
    """Ask the model for a view. Never raises.

    Any failure — missing key, timeout, malformed output, network — returns an
    unavailable Advice rather than propagating, because the caller is a trading
    loop and must keep running.
    """
    if not os.getenv("GROQ_API_KEY", "").strip() and client is None:
        return Advice(available=False, view=None, error="GROQ_API_KEY not set")

    try:
        if client is None:
            import groq

            client = groq.Groq(timeout=TIMEOUT_SECONDS, max_retries=MAX_RETRIES)

        response = client.chat.completions.create(
            model=MODEL,
            max_tokens=MAX_TOKENS,
            messages=[
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _describe(proposal, net_gex)},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "advisor_view",
                    "strict": True,
                    "schema": _STRICT_SCHEMA,
                },
            },
        )
        raw = response.choices[0].message.content
        if not raw:
            return Advice(available=False, view=None, error="empty response")
        view = AdvisorView.model_validate(json.loads(raw))
        return Advice(available=True, view=view)

    except Exception as exc:  # a trading loop must not die because an API did
        return Advice(available=False, view=None, error=f"{type(exc).__name__}: {exc}")


def apply(proposal: Proposal, advice: Advice) -> tuple[Proposal | None, str]:
    """Fold the advice into the proposal, one way only.

    Returns the adjusted proposal and a note for the journal. Returns None when
    the advisor abstained or scaled the position below one contract — both mean
    "do not trade this", and the desk treats them identically.

    The clamp is the safety property: whatever the model returns, size cannot
    come out above what the deterministic system already approved.
    """
    if not advice.available or advice.view is None:
        return proposal, f"advisor skipped: {advice.error}"

    view = advice.view
    if view.stance == "abstain":
        return None, f"advisor abstained: {view.rationale}"

    # Clamp defensively. Pydantic already bounds this, but the invariant that
    # the model cannot size up is too important to rest on validation alone.
    conviction = max(0.0, min(1.0, view.conviction))
    sized = int(proposal.contracts * conviction)

    if sized < 1:
        return None, (
            f"advisor conviction {conviction:.2f} sized "
            f"{proposal.contracts} contracts below 1"
        )

    if sized == proposal.contracts:
        return proposal, f"advisor proceeded at full size: {view.rationale}"

    return (
        replace(proposal, contracts=sized),
        f"advisor cut {proposal.contracts} -> {sized} contracts "
        f"(conviction {conviction:.2f}): {view.rationale}",
    )
