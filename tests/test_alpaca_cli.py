"""Tests for the Alpaca CLI integration.

The CLI is the event's hard requirement (MCP or CLI, not REST alone), so it
does real work here: it is the authoritative source for position
reconciliation. That makes two properties worth defending.

First, **an empty result and an unavailable result must never be confused**.
An empty set means the account is genuinely flat; `None` means the CLI could
not answer. Collapsing those would let a broken subprocess silently convince
the desk it holds nothing, which would drop every open position from the
blotter and orphan real positions at the broker.

Second, **failure must fall back, not crash**. A missing binary, a timeout, or
malformed output should hand the loop back to REST rather than end the cycle.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from pindesk import alpaca_cli
from pindesk.alpaca_cli import CliResult, account_number, find_binary, held_symbols, run


class FakeCompleted:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def stub_subprocess(monkeypatch, *, stdout="", returncode=0, stderr="", raises=None):
    def fake_run(*args, **kwargs):
        if raises is not None:
            raise raises
        return FakeCompleted(returncode=returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(subprocess, "run", fake_run)


@pytest.fixture
def binary(monkeypatch):
    """Pretend a binary exists so tests exercise parsing, not discovery."""
    monkeypatch.setattr(alpaca_cli, "find_binary", lambda: "/fake/alpaca")
    return "/fake/alpaca"


class TestBinaryDiscovery:
    def test_prefers_the_bundled_binary(self, monkeypatch, tmp_path):
        fake = tmp_path / "alpaca.exe"
        fake.write_text("")
        monkeypatch.setattr(alpaca_cli, "BUNDLED_BINARY", fake)
        assert find_binary() == str(fake)

    def test_falls_back_to_path(self, monkeypatch, tmp_path):
        monkeypatch.setattr(alpaca_cli, "BUNDLED_BINARY", tmp_path / "missing.exe")
        monkeypatch.setattr(alpaca_cli.shutil, "which", lambda n: "/usr/bin/alpaca")
        assert find_binary() == "/usr/bin/alpaca"

    def test_returns_none_when_absent_everywhere(self, monkeypatch, tmp_path):
        monkeypatch.setattr(alpaca_cli, "BUNDLED_BINARY", tmp_path / "missing.exe")
        monkeypatch.setattr(alpaca_cli.shutil, "which", lambda n: None)
        assert find_binary() is None


class TestRun:
    def test_parses_json_on_success(self, monkeypatch, binary):
        stub_subprocess(monkeypatch, stdout='[{"symbol": "SPY260904C00783000"}]')
        result = run(["position", "list"])
        assert result.available
        assert result.payload == [{"symbol": "SPY260904C00783000"}]

    def test_missing_binary_is_unavailable_not_an_exception(self, monkeypatch):
        monkeypatch.setattr(alpaca_cli, "find_binary", lambda: None)
        result = run(["position", "list"])
        assert not result.available
        assert "not found" in (result.error or "")

    def test_nonzero_exit_is_captured(self, monkeypatch, binary):
        stub_subprocess(monkeypatch, returncode=1, stderr="boom")
        result = run(["position", "list"])
        assert not result.available
        assert "exit 1" in (result.error or "")

    def test_timeout_is_caught(self, monkeypatch, binary):
        stub_subprocess(
            monkeypatch, raises=subprocess.TimeoutExpired(cmd="alpaca", timeout=30)
        )
        result = run(["position", "list"])
        assert not result.available
        assert "timed out" in (result.error or "")

    def test_os_error_is_caught(self, monkeypatch, binary):
        stub_subprocess(monkeypatch, raises=OSError("permission denied"))
        result = run(["position", "list"])
        assert not result.available
        assert "could not run" in (result.error or "")

    def test_malformed_json_is_caught(self, monkeypatch, binary):
        stub_subprocess(monkeypatch, stdout="not json")
        result = run(["position", "list"])
        assert not result.available
        assert "unparseable" in (result.error or "")

    def test_auth_error_body_with_zero_exit_is_still_a_failure(self, monkeypatch, binary):
        """The CLI reports auth failures as JSON with exit code 0, so a clean
        return code is not on its own proof the command worked."""
        stub_subprocess(
            monkeypatch,
            returncode=0,
            stdout=json.dumps({"code": 0, "error": "authentication required"}),
        )
        result = run(["account", "get"])
        assert not result.available
        assert "authentication required" in (result.error or "")


class TestHeldSymbols:
    def test_returns_symbols_from_positions(self, monkeypatch, binary):
        stub_subprocess(
            monkeypatch,
            stdout=json.dumps([{"symbol": "AAA"}, {"symbol": "BBB"}]),
        )
        symbols, error = held_symbols()
        assert symbols == {"AAA", "BBB"}
        assert error is None

    def test_empty_account_is_an_empty_set_not_none(self, monkeypatch, binary):
        """A flat account is a real answer and must not read as a failure."""
        stub_subprocess(monkeypatch, stdout="[]")
        symbols, error = held_symbols()
        assert symbols == set()
        assert error is None

    def test_unavailable_is_none_not_an_empty_set(self, monkeypatch):
        """The distinction that stops a broken CLI wiping the blotter."""
        monkeypatch.setattr(alpaca_cli, "find_binary", lambda: None)
        symbols, error = held_symbols()
        assert symbols is None
        assert error

    def test_unexpected_payload_shape_is_unavailable(self, monkeypatch, binary):
        stub_subprocess(monkeypatch, stdout=json.dumps({"unexpected": "shape"}))
        symbols, error = held_symbols()
        assert symbols is None
        assert "expected a list" in (error or "")

    def test_entries_without_symbols_are_skipped(self, monkeypatch, binary):
        stub_subprocess(
            monkeypatch, stdout=json.dumps([{"symbol": "AAA"}, {"qty": "1"}])
        )
        symbols, _ = held_symbols()
        assert symbols == {"AAA"}


class TestAccountNumber:
    def test_reads_the_account_number(self, monkeypatch, binary):
        stub_subprocess(monkeypatch, stdout=json.dumps({"account_number": "PA123"}))
        number, error = account_number()
        assert number == "PA123"
        assert error is None

    def test_unavailable_returns_an_error(self, monkeypatch):
        monkeypatch.setattr(alpaca_cli, "find_binary", lambda: None)
        number, error = account_number()
        assert number is None
        assert error
