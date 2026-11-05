"""The profile: everything the driver knows about a bot, and nothing else.

A profile is the *only* thing that binds the tool to a bot. It carries:

* ``username`` — the bot's ``@username`` (may be written with or without ``@``).
* ``display_name`` — a human label, for output only.
* ``operator_user_id`` — the operator's own numeric Telegram id (optional).
* ``policy`` — the safety switches (see :class:`Policy`).

Because a bot is added by adding a *file*, not a plugin, the tool stays generic
by construction. No target-bot name, module, path or credential may appear in the
code — that is enforced by ``tests/test_no_coupling.py``.

The schema is validated on load, so a typo in a profile is a loud error, not a
silent default.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from tgdrive.core.errors import ConfigError


def _normalize_username(raw: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError("profile field 'username' must be a non-empty string")
    return raw.strip().lstrip("@")


@dataclass(slots=True)
class Policy:
    """The safety switches a profile opts into.

    Defaults are the *safe* ones: no state may be created unless the operator
    said so in the profile. The DSL marks a mutating step explicitly
    (``tap --mutating``); intent is never guessed from a button's label.
    """

    allow_mutating: bool = False
    min_send_interval_s: float = 1.0
    max_sends_per_run: int = 50
    default_timeout_s: float = 30.0

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Policy":
        data = data or {}
        allowed = {
            "allow_mutating",
            "min_send_interval_s",
            "max_sends_per_run",
            "default_timeout_s",
        }
        unknown = set(data) - allowed
        if unknown:
            raise ConfigError(
                f"profile policy has unknown key(s): {', '.join(sorted(unknown))}"
            )
        policy = cls(
            allow_mutating=bool(data.get("allow_mutating", False)),
            min_send_interval_s=float(data.get("min_send_interval_s", 1.0)),
            max_sends_per_run=int(data.get("max_sends_per_run", 50)),
            default_timeout_s=float(data.get("default_timeout_s", 30.0)),
        )
        if policy.min_send_interval_s < 0:
            raise ConfigError("policy.min_send_interval_s must be >= 0")
        if policy.max_sends_per_run < 1:
            raise ConfigError("policy.max_sends_per_run must be >= 1")
        if policy.default_timeout_s <= 0:
            raise ConfigError("policy.default_timeout_s must be > 0")
        return policy

    def to_dict(self) -> dict[str, Any]:
        return {
            "allow_mutating": self.allow_mutating,
            "min_send_interval_s": self.min_send_interval_s,
            "max_sends_per_run": self.max_sends_per_run,
            "default_timeout_s": self.default_timeout_s,
        }


# Keys that must never appear in a profile: prompts for them, but they belong in
# the environment / session store, not in a file that is easy to commit.
_FORBIDDEN_KEYS = {
    "api_id",
    "api_hash",
    "token",
    "bot_token",
    "password",
    "phone",
    "session",
    "session_string",
}


@dataclass(slots=True)
class Profile:
    """A loaded, validated profile."""

    name: str
    username: str
    display_name: str = ""
    operator_user_id: int | None = None
    policy: Policy = field(default_factory=Policy)
    path: Path | None = None

    @property
    def peer(self) -> str:
        """The peer string the transport resolves. Always ``@``-prefixed."""

        return f"@{self.username}"

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any], path: Path | None = None) -> "Profile":
        if not isinstance(data, dict):
            raise ConfigError("profile file must contain a YAML mapping")

        forbidden = _FORBIDDEN_KEYS & set(data)
        if forbidden:
            raise ConfigError(
                "profile must not contain secret(s): "
                + ", ".join(sorted(forbidden))
                + " — api_id/api_hash live in the environment, sessions in "
                "~/.hermes/tgdriver/session/"
            )

        allowed = {"username", "display_name", "operator_user_id", "policy"}
        unknown = set(data) - allowed
        if unknown:
            raise ConfigError(
                f"profile has unknown key(s): {', '.join(sorted(unknown))}"
            )

        if "username" not in data:
            raise ConfigError("profile is missing required field 'username'")

        op_id = data.get("operator_user_id")
        if op_id is not None:
            try:
                op_id = int(op_id)
            except (TypeError, ValueError) as exc:
                raise ConfigError("profile field 'operator_user_id' must be an int") from exc

        return cls(
            name=name,
            username=_normalize_username(data["username"]),
            display_name=str(data.get("display_name", "") or ""),
            operator_user_id=op_id,
            policy=Policy.from_dict(data.get("policy")),
            path=path,
        )

    @classmethod
    def load(cls, name: str, path: Path) -> "Profile":
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"profile {name!r} not found at {path}") from exc
        except yaml.YAMLError as exc:
            raise ConfigError(f"profile {name!r} is not valid YAML: {exc}") from exc
        if raw is None:
            raise ConfigError(f"profile {name!r} at {path} is empty")
        return cls.from_dict(name, raw, path=path)

    def to_example_dict(self) -> dict[str, Any]:
        """A serialisable view with placeholders only — safe to commit."""

        return {
            "username": self.username,
            "display_name": self.display_name,
            "operator_user_id": self.operator_user_id,
            "policy": self.policy.to_dict(),
        }
