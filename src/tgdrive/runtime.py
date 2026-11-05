"""Build a live :class:`~tgdrive.mtproto.base.MTProtoClient` from a profile.

The CLI's only remaining coupling point: this factory reads the API credentials
from the environment and the session file from the state dir, then constructs the
Telethon transport. It is the function the CLI injects into
:class:`~tgdrive.driver.Driver` — tests inject a fake factory instead.
"""

from __future__ import annotations

import os
from pathlib import Path

from tgdrive.core.errors import SessionError
from tgdrive.core.paths import session_path
from tgdrive.core.profile import Profile
from tgdrive.mtproto.telethon_client import build_client, credentials_from_env


def live_client_factory(profile: Profile, sess_path: Path | None = None):
    """Return a factory compatible with :class:`~tgdrive.driver.Driver`."""

    env = dict(os.environ)

    def factory(prof: Profile, _session_path: Path | None) -> object:
        api_id, api_hash = credentials_from_env(env)
        path = sess_path or session_path(prof.name)
        if not path.is_file() or path.stat().st_size == 0:
            raise SessionError(
                f"no session at {path} — run `tgdrive login --profile {prof.name}`"
            )
        session_string = path.read_text(encoding="utf-8").strip()
        return build_client(api_id, api_hash, path, session_string=session_string)

    return factory
