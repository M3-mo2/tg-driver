"""Unit tests for redaction — the never-log-a-secret guarantee."""

from __future__ import annotations

from tgdrive.core.redact import REDACTED, Redactor


def test_literal_secret_is_removed() -> None:
    r = Redactor(secrets=["deadbeefdeadbeefdeadbeefdeadbeef", "1234567890abcdef1234567890abcdef"])
    out = r.redact("hash=deadbeefdeadbeefdeadbeefdeadbeef done")
    assert "deadbeefdeadbeefdeadbeefdeadbeef" not in out
    assert REDACTED in out


def test_add_secret_after_construction() -> None:
    r = Redactor()
    r.add_secret("SUPERSECRETSESSIONSTRINGVALUE")
    assert "SUPERSECRETSESSIONSTRINGVALUE" not in r.redact("x SUPERSECRETSESSIONSTRINGVALUE y")


def test_bearer_token_pattern() -> None:
    out = Redactor().redact("Authorization: Bearer abcdefghijklmnopqrstuvwxyz")
    assert "abcdefghijklmnopqrstuvwxyz" not in out
    assert "Bearer" in out


def test_bot_token_pattern() -> None:
    out = Redactor().redact("token 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw")
    assert "123456789:" not in out


def test_phone_pattern() -> None:
    out = Redactor().redact("my number is +20 100 123 4567 ok")
    assert "+20 100 123 4567" not in out


def test_api_hash_assignment_pattern() -> None:
    out = Redactor().redact("api_hash = 0123456789abcdef0123456789abcdef")
    assert "0123456789abcdef0123456789abcdef" not in out


def test_key_value_pattern() -> None:
    out = Redactor().redact("session: someopaquevalue")
    assert "someopaquevalue" not in out


def test_redact_obj_walks_structures() -> None:
    r = Redactor(secrets=["topsecretvalue123"])
    got = r.redact_obj({"a": ["topsecretvalue123", {"b": "topsecretvalue123"}]})
    assert got["a"][0] == REDACTED
    assert got["a"][1]["b"] == REDACTED


def test_ordinary_text_is_untouched() -> None:
    text = "Welcome to the demo bot. Choose Workspaces or Settings."
    assert Redactor().redact(text) == text
