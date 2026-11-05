"""Unit tests for the profile schema and policy validation."""

from __future__ import annotations

import pytest

from tgdrive.core.errors import ConfigError
from tgdrive.core.profile import Policy, Profile


def test_minimal_profile_normalizes_username() -> None:
    p = Profile.from_dict("p", {"username": "@SomeBot"})
    assert p.username == "SomeBot"
    assert p.peer == "@SomeBot"


def test_default_policy_is_safe() -> None:
    p = Profile.from_dict("p", {"username": "b"})
    assert p.policy.allow_mutating is False
    assert p.policy.max_sends_per_run >= 1
    assert p.policy.default_timeout_s > 0


def test_policy_round_trips() -> None:
    p = Profile.from_dict(
        "p",
        {
            "username": "b",
            "policy": {
                "allow_mutating": True,
                "min_send_interval_s": 2.5,
                "max_sends_per_run": 5,
                "default_timeout_s": 9,
            },
        },
    )
    assert p.policy.allow_mutating is True
    assert p.policy.min_send_interval_s == 2.5
    assert p.policy.max_sends_per_run == 5
    assert p.policy.default_timeout_s == 9.0


def test_missing_username_is_error() -> None:
    with pytest.raises(ConfigError):
        Profile.from_dict("p", {"display_name": "x"})


def test_unknown_top_level_key_is_error() -> None:
    with pytest.raises(ConfigError, match="unknown key"):
        Profile.from_dict("p", {"username": "b", "colour": "red"})


def test_unknown_policy_key_is_error() -> None:
    with pytest.raises(ConfigError, match="unknown key"):
        Profile.from_dict("p", {"username": "b", "policy": {"nope": 1}})


@pytest.mark.parametrize("key", ["api_id", "api_hash", "token", "session", "phone", "password"])
def test_secrets_are_refused_in_profile(key: str) -> None:
    with pytest.raises(ConfigError, match="must not contain secret"):
        Profile.from_dict("p", {"username": "b", key: "x"})


def test_bad_operator_id_is_error() -> None:
    with pytest.raises(ConfigError):
        Profile.from_dict("p", {"username": "b", "operator_user_id": "abc"})


def test_bad_policy_values_are_errors() -> None:
    with pytest.raises(ConfigError):
        Policy.from_dict({"min_send_interval_s": -1})
    with pytest.raises(ConfigError):
        Policy.from_dict({"max_sends_per_run": 0})
    with pytest.raises(ConfigError):
        Policy.from_dict({"default_timeout_s": 0})


def test_example_dict_has_placeholders_only() -> None:
    p = Profile.from_dict("example", {"username": "@bot", "display_name": "Example"})
    d = p.to_example_dict()
    assert d["username"] == "bot"
    assert "api_hash" not in d and "api_id" not in d
    assert d["policy"]["allow_mutating"] is False
