"""Guards for a repository that is going public.

The hackathon requires a public GitHub repo, and this project holds live broker
credentials during development. `.env.example` is deliberately force-included in
`.gitignore` (`!.env.example`) so contributors get a template — which makes it
the one file where a pasted secret would ship publicly without ever looking
wrong in a diff.

This caught a real leak once. It stays.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

# Keys whose values must always be blank in the committed template.
SECRET_KEYS = (
    "ALPACA_API_KEY",
    "ALPACA_SECRET_KEY",
    "GROQ_API_KEY",
)

# Alpaca keys are uppercase alphanumeric; live ones start PK/AK. Groq keys
# start gsk_.
CREDENTIAL_SHAPES = (
    re.compile(r"\b[PA]K[A-Z0-9]{16,}\b"),  # Alpaca key id
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),  # Groq key
)


def test_env_example_exists():
    assert (REPO_ROOT / ".env.example").exists(), "the committed template is missing"


def test_env_example_has_no_populated_secrets():
    """Every secret key in the template must have an empty value."""
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key.strip() in SECRET_KEYS:
            assert value.strip() == "", (
                f"{key.strip()} has a value in .env.example, which is committed. "
                "Blank it and rotate the credential."
            )


def test_env_example_contains_no_credential_shaped_strings():
    """Belt and braces: catch a secret pasted under an unexpected key name."""
    text = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    for pattern in CREDENTIAL_SHAPES:
        found = pattern.search(text)
        assert not found, f"credential-shaped string in .env.example: {found.group()[:8]}..."


def test_real_env_is_ignored():
    """.env must be excluded even though .env.example is force-included."""
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    entries = [line.strip() for line in gitignore]
    assert ".env" in entries, ".env is not gitignored"
    assert "!.env.example" in entries, "the template exclusion is missing"
    # The negation must come after the .env rule or it does not apply.
    assert entries.index(".env") < entries.index("!.env.example")


def test_no_secrets_in_tracked_source():
    """No credential-shaped string anywhere in the package or tests."""
    for path in list((REPO_ROOT / "src").rglob("*.py")) + list(
        (REPO_ROOT / "tests").rglob("*.py")
    ):
        text = path.read_text(encoding="utf-8")
        for pattern in CREDENTIAL_SHAPES:
            found = pattern.search(text)
            assert not found, f"credential-shaped string in {path.name}"
