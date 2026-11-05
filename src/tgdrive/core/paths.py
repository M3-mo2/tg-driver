"""Runtime-state layout: the one place that knows *where things live*.

State lives under ``~/.hermes/tgdriver`` rather than inside the project or under
``~/.ssh``: this container has measured that a recreate **lost ``~/.ssh``** while
``~/.hermes`` survived. Credentials and sessions belong where they survive.

Layout::

    ~/.hermes/tgdriver/            mode 0700
      session/<profile>.session    mode 0600  — the MTProto session (a secret)
      profiles/<profile>.yaml      mode 0600  — @username + policy
      transcripts/<name>.jsonl     append-only ground truth
      logs/

Every path function is pure (it only builds a :class:`~pathlib.Path`); the
``ensure_*`` helpers are the only ones that touch the filesystem, and they always
create with restrictive permissions.
"""

from __future__ import annotations

import os
from pathlib import Path

from tgdrive.core.errors import ConfigError

STATE_DIR_NAME = "tgdriver"
_DIR_MODE = 0o700
_FILE_MODE = 0o600


def state_root(env: dict[str, str] | None = None) -> Path:
    """Return the state root.

    ``TGDRIVE_HOME`` overrides ``~/.hermes/tgdriver`` — the seam that lets tests
    (and a second operator) point at an isolated directory without touching the
    code.
    """

    env = os.environ if env is None else env
    override = env.get("TGDRIVE_HOME")
    if override:
        return Path(override).expanduser()
    return Path(env.get("HERMES_HOME", "~/.hermes")).expanduser() / STATE_DIR_NAME


def session_path(profile: str, root: Path | None = None) -> Path:
    return (root or state_root()) / "session" / f"{profile}.session"


def profiles_dir(root: Path | None = None) -> Path:
    return (root or state_root()) / "profiles"


def profile_path(profile: str, root: Path | None = None) -> Path:
    return profiles_dir(root) / f"{profile}.yaml"


def transcripts_dir(root: Path | None = None) -> Path:
    return (root or state_root()) / "transcripts"


def transcript_path(name: str, root: Path | None = None) -> Path:
    if not name.endswith(".jsonl"):
        name = f"{name}.jsonl"
    return transcripts_dir(root) / name


def logs_dir(root: Path | None = None) -> Path:
    return (root or state_root()) / "logs"


def ensure_private_dir(path: Path) -> Path:
    """Create *path* (and parents) as a directory with mode ``0700``."""

    path.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
    try:
        os.chmod(path, _DIR_MODE)
    except OSError:
        pass
    return path


def ensure_state_root(root: Path | None = None) -> Path:
    """Create the full state layout with restrictive permissions and return it."""

    root = root or state_root()
    ensure_private_dir(root)
    for child in ("session", "profiles", "transcripts", "logs"):
        ensure_private_dir(root / child)
    return root


def require_profile_file(profile: str, root: Path | None = None) -> Path:
    """Return the profile file for *profile* or raise :class:`ConfigError`."""

    p = profile_path(profile, root)
    if not p.is_file():
        raise ConfigError(
            f"profile {profile!r} not found at {p} "
            f"(create it, or run `tgdrive profiles list`)"
        )
    return p


def ensure_file_mode(path: Path) -> None:
    """Force ``0600`` on a sensitive file (best effort)."""

    try:
        if path.exists():
            os.chmod(path, _FILE_MODE)
    except OSError:
        pass
