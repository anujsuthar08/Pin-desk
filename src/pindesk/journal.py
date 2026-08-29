"""Durable record of what the desk did, and what it refused to do.

Append-only JSONL, one record per underlying per cycle. This is not logging in
the diagnostic sense — it is the deliverable. A week of these answers "what
were your risk gates" with evidence rather than description, and it is the only
place the refusals survive: an order that was never placed leaves no trace at
the broker, so if the veto is not written down here it did not happen.

Records are appended, never rewritten. The blotter beside it holds current
state and is rewritten every cycle; the journal holds history and is not.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
from pathlib import Path
from typing import Any, Iterator

from .config import DATA_DIR

JOURNAL_PATH = DATA_DIR / "journal.jsonl"
BLOTTER_PATH = DATA_DIR / "blotter.json"


def _plain(value: Any) -> Any:
    """Make dataclasses, dates and enums JSON-safe without losing detail."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {k: _plain(v) for k, v in dataclasses.asdict(value).items()}
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    if hasattr(value, "value"):  # enums
        return value.value
    return value


def append(record: dict[str, Any], path: Path = JOURNAL_PATH) -> None:
    """Add one record. Opened in append mode so a crash cannot truncate history."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(_plain(record), separators=(",", ":")) + "\n")


def read_all(path: Path = JOURNAL_PATH) -> list[dict[str, Any]]:
    """Every record written so far, oldest first."""
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def iter_records(path: Path = JOURNAL_PATH) -> Iterator[dict[str, Any]]:
    if not path.exists():
        return iter(())
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def load_blotter(path: Path = BLOTTER_PATH) -> list[dict[str, Any]]:
    """Structures currently believed open."""
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def save_blotter(records: list[dict[str, Any]], path: Path = BLOTTER_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(_plain(records), indent=2) + "\n", encoding="utf-8"
    )


def veto_tally(path: Path = JOURNAL_PATH) -> dict[str, int]:
    """How often each gate refused something, across all history.

    The headline number for the write-up: proposals made versus proposals
    allowed, and which rule did the refusing.
    """
    tally: dict[str, int] = {}
    for record in iter_records(path):
        for veto in record.get("vetoes") or []:
            rule = veto.get("rule", "unknown")
            tally[rule] = tally.get(rule, 0) + 1
    return dict(sorted(tally.items(), key=lambda kv: -kv[1]))


def summarise(path: Path = JOURNAL_PATH) -> dict[str, Any]:
    """Counts the demo and the one-pager both need."""
    records = read_all(path)
    actions: dict[str, int] = {}
    for record in records:
        action = record.get("action", "unknown")
        actions[action] = actions.get(action, 0) + 1

    # `is not None`, not truthiness: a stand-down writes proposal=None, while
    # a proposal that happens to serialise empty is still a proposal made.
    proposed = sum(1 for r in records if r.get("proposal") is not None)
    approved = sum(1 for r in records if r.get("approved"))
    return {
        "cycles": len({r.get("cycle_id") for r in records if r.get("cycle_id")}),
        "records": len(records),
        "proposed": proposed,
        "approved": approved,
        "vetoed": proposed - approved,
        "actions": actions,
        "vetoes_by_rule": veto_tally(path),
    }
