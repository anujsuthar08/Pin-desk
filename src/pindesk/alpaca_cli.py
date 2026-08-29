"""Alpaca's official CLI as a data source for position reconciliation.

The event requires using Alpaca's MCP server or CLI rather than REST alone, and
this is where that requirement is met by doing real work — not by shelling out
to a command whose output is discarded. Reconciliation is the natural fit: the
loop needs an authoritative list of what the broker actually holds, that list is
exactly what `alpaca position list` returns, and sourcing it from a separate
process is a genuine independence win. A REST client that is mid-outage,
mis-authenticated, or holding a stale cache cannot quietly agree with itself.

Auth is by environment variable (`ALPACA_API_KEY` / `ALPACA_SECRET_KEY`), which
the CLI reads directly. That matters: the OAuth flow (`alpaca profile login`)
opens a browser, which a scheduled loop cannot do. Env vars keep the whole thing
non-interactive.

If the binary is missing, times out, or returns something unparseable, the
caller falls back to the REST path. An options desk should not go dark because a
subprocess did — the same principle the LLM advisor follows.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import REPO_ROOT

# Vendored alongside the repo so a fresh clone works without a Go toolchain
# or a system-wide install; falls back to whatever is on PATH.
BUNDLED_BINARY = REPO_ROOT / "tools" / "alpaca.exe"
TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class CliResult:
    """Outcome of one CLI invocation, including why it failed."""

    available: bool
    payload: object | None = None
    error: str | None = None
    binary: str | None = None


def find_binary() -> str | None:
    """Locate the CLI: bundled copy first, then PATH."""
    if BUNDLED_BINARY.exists():
        return str(BUNDLED_BINARY)
    found = shutil.which("alpaca")
    return found


def _credentialed_env() -> dict[str, str]:
    """The CLI reads these directly; no profile or browser login needed."""
    env = dict(os.environ)
    for name in ("ALPACA_API_KEY", "ALPACA_SECRET_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            env[name] = value
    return env


def run(args: list[str], binary: str | None = None) -> CliResult:
    """Invoke the CLI and parse its JSON. Never raises.

    Every failure mode — missing binary, non-zero exit, timeout, malformed
    JSON — returns an unavailable result so the caller can fall back rather
    than crash mid-cycle.
    """
    resolved = binary or find_binary()
    if resolved is None:
        return CliResult(available=False, error="alpaca CLI not found")

    try:
        completed = subprocess.run(
            [resolved, *args],
            capture_output=True,
            text=True,
            env=_credentialed_env(),
            timeout=TIMEOUT_SECONDS,
            cwd=str(REPO_ROOT),
        )
    except subprocess.TimeoutExpired:
        return CliResult(
            available=False, error=f"timed out after {TIMEOUT_SECONDS}s", binary=resolved
        )
    except OSError as exc:
        return CliResult(available=False, error=f"could not run: {exc}", binary=resolved)

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[:200]
        return CliResult(
            available=False,
            error=f"exit {completed.returncode}: {detail}",
            binary=resolved,
        )

    try:
        payload = json.loads(completed.stdout or "null")
    except json.JSONDecodeError as exc:
        return CliResult(available=False, error=f"unparseable JSON: {exc}", binary=resolved)

    # The CLI reports auth failures as a JSON body with exit code 0, so a
    # successful return code alone is not proof the command worked.
    if isinstance(payload, dict) and payload.get("error"):
        return CliResult(available=False, error=str(payload["error"])[:200], binary=resolved)

    return CliResult(available=True, payload=payload, binary=resolved)


def held_symbols(binary: str | None = None) -> tuple[set[str] | None, str | None]:
    """Symbols the broker currently holds, via `alpaca position list`.

    Returns (symbols, error). A None symbol set means the CLI could not answer
    and the caller should fall back to REST — distinct from an empty set, which
    is a real answer meaning the account is flat.
    """
    result = run(["position", "list"], binary=binary)
    if not result.available:
        return None, result.error

    payload = result.payload
    if payload is None:
        return set(), None
    if not isinstance(payload, list):
        return None, f"expected a list of positions, got {type(payload).__name__}"

    symbols = {
        str(p["symbol"])
        for p in payload
        if isinstance(p, dict) and p.get("symbol")
    }
    return symbols, None


def account_number(binary: str | None = None) -> tuple[str | None, str | None]:
    """Account number via `alpaca account get`, for the live-run safety check."""
    result = run(["account", "get"], binary=binary)
    if not result.available:
        return None, result.error
    if not isinstance(result.payload, dict):
        return None, "unexpected account payload"
    number = result.payload.get("account_number")
    return (str(number) if number else None), None
