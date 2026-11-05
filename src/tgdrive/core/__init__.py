"""Core value types and services shared by every other module.

Nothing here imports the MTProto implementation. The core is deliberately
transport-agnostic so it stays testable without a network and reusable across
drivers.
"""

from __future__ import annotations

from tgdrive.core.errors import (
    ConfigError,
    NoReply,
    PolicyRefused,
    Refused,
    SessionError,
    ScriptError,
    TelegramRefused,
    TgdriveError,
    exit_code_for,
)
from tgdrive.core.models import Button, Message, Reply, UserInfo
from tgdrive.core.paths import (
    ensure_private_dir,
    logs_dir,
    profile_path,
    profiles_dir,
    session_path,
    state_root,
    transcript_path,
    transcripts_dir,
)
from tgdrive.core.profile import Profile
from tgdrive.core.redact import Redactor
from tgdrive.core.transcript import Transcript

__all__ = [
    "Button",
    "ConfigError",
    "Message",
    "NoReply",
    "PolicyRefused",
    "Profile",
    "Redactor",
    "Refused",
    "Reply",
    "ScriptError",
    "SessionError",
    "TelegramRefused",
    "TgdriveError",
    "Transcript",
    "UserInfo",
    "ensure_private_dir",
    "exit_code_for",
    "logs_dir",
    "profile_path",
    "profiles_dir",
    "session_path",
    "state_root",
    "transcript_path",
    "transcripts_dir",
]
