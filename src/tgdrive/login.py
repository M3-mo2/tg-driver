"""One-time interactive MTProto login.

Telegram requires an ``api_id``/``api_hash`` (a personal app registered at
``https://my.telegram.org/apps``) and, once, a login code delivered to a phone.
This module performs that login and persists the resulting **StringSession** to
``~/.hermes/tgdriver/session/<profile>.session`` (mode ``0600``). After that, no
further codes are needed — the session string is reused.

This is the *only* place a phone number or login code is ever read, and neither
is written anywhere except Telegram's own login handshake.
"""

from __future__ import annotations

from pathlib import Path

from tgdrive.core.errors import ConfigError, SessionError
from tgdrive.core.paths import ensure_file_mode, ensure_private_dir
from tgdrive.mtproto.telethon_client import API_HASH_ENV, API_ID_ENV, credentials_from_env


def login(
    session_path: Path,
    *,
    env: dict[str, str],
    phone: str | None = None,
    code_callback=None,
    password_callback=None,
) -> str:
    """Run Telethon's interactive login, persist the session, return it.

    ``code_callback``/``password_callback`` let a caller supply the code/2FA
    password without Telethon reading stdin (used by tests). In normal CLI use
    they are ``None`` and Telethon prompts on the terminal.
    """

    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError as exc:
        raise ConfigError(
            "the 'telethon' package is required to log in: "
            "install it with `pip install 'tgdrive[live]'`"
        ) from exc

    api_id, api_hash = credentials_from_env(env)
    ensure_private_dir(session_path.parent)

    client = TelegramClient(StringSession(), api_id, api_hash)
    try:
        client.start(
            phone=phone,
            code_callback=code_callback,
            password=password_callback,
        )
        if not client.is_user_authorized():
            raise SessionError("login did not result in an authorized session")
        string = client.session.save()
    finally:
        client.disconnect()

    if not string:
        raise SessionError("Telethon returned an empty session string")
    session_path.write_text(string, encoding="utf-8")
    ensure_file_mode(session_path)
    return string


__all__ = ["API_HASH_ENV", "API_ID_ENV", "login"]
