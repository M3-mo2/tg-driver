"""The error taxonomy, mapped onto the CLI's stable exit codes.

The CLI is a *test instrument*: its exit codes are a contract scripts branch on,
so they are defined once, here, and never re-derived at a call site.

Exit codes
----------
* ``0`` — ok.
* ``2`` — assertion failed / ``no_reply`` (a step produced no reply in time).
* ``3`` — refused by Telegram (the transport itself said no).
* ``4`` — config / session problem (bad profile, missing session, missing API
  credentials).
"""

from __future__ import annotations


class TgdriveError(Exception):
    """Base class for every error this tool raises on purpose."""

    exit_code: int = 1


class ConfigError(TgdriveError):
    """A profile, credential or path problem. Exit ``4``."""

    exit_code = 4


class SessionError(ConfigError):
    """The MTProto session is missing, invalid or cannot be established."""

    exit_code = 4


class NoReply(TgdriveError):
    """An action produced no reply within the timeout. Never a silent success."""

    exit_code = 2


class Refused(TgdriveError):
    """An assertion or expectation failed. Exit ``2``."""

    exit_code = 2


class PolicyRefused(Refused):
    """A mutating step was refused because the profile did not opt in."""


class TelegramRefused(TgdriveError):
    """Telegram itself refused the action (``FloodWait``, ``UserPrivacy``, ...).

    Carries Telegram's own message so the caller is never told a guess.
    """

    exit_code = 3


class ScriptError(Refused):
    """A ``.tgscript`` is malformed. A bad script fails; it never silently skips."""


def exit_code_for(exc: BaseException) -> int:
    """Return the process exit code for *exc*, defaulting to ``1`` (unknown)."""

    if isinstance(exc, TgdriveError):
        return exc.exit_code
    return 1
