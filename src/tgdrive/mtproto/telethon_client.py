"""Telethon implementation of the :class:`~tgdrive.mtproto.base.MTProtoClient` seam.

This is the **only** module that imports Telethon. It translates Telethon's
objects into the neutral model at the boundary, so no Telethon type ever escapes
into the driver, the DSL or the CLI.

Credentials (``api_id``/``api_hash``) come from the environment, never from the
profile or the repo. The session is a Telethon ``StringSession`` stored under
``~/.hermes/tgdriver/session/<profile>.session`` (mode ``0600``).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from tgdrive.core.errors import ConfigError, SessionError, TelegramRefused
from tgdrive.core.models import Button, Message, UserInfo
from tgdrive.core.paths import ensure_file_mode, ensure_private_dir
from tgdrive.mtproto.base import MTProtoRefused

API_ID_ENV = "TGDRIVE_API_ID"
API_HASH_ENV = "TGDRIVE_API_HASH"


def credentials_from_env(env: dict[str, str]) -> tuple[int, str]:
    """Read ``api_id``/``api_hash`` from the environment or raise ``ConfigError``."""

    raw_id = env.get(API_ID_ENV)
    raw_hash = env.get(API_HASH_ENV)
    if not raw_id or not raw_hash:
        raise ConfigError(
            "Telegram API credentials are not configured: set "
            f"{API_ID_ENV} and {API_HASH_ENV} (register a personal app at "
            "https://my.telegram.org/apps). This is a one-time requirement."
        )
    try:
        api_id = int(raw_id)
    except ValueError as exc:
        raise ConfigError(f"{API_ID_ENV} must be an integer") from exc
    return api_id, raw_hash


def _require_telethon():
    try:
        import telethon  # noqa: F401
    except ImportError as exc:  # pragma: no cover - exercised only without the extra
        raise ConfigError(
            "the 'telethon' package is required for live runs: "
            "install it with `pip install 'tgdrive[live]'`"
        ) from exc


# -- rich messages ---------------------------------------------------------------
#
# A Telegram *rich* message carries its visible content in ``rich_message`` (a list of
# blocks) while ``text``/``message`` stay EMPTY. Reading only the convenience field made
# every rich screen look blank. These helpers recover the text generically, so a block
# type added in future still yields something rather than silently nothing.

# Attributes a rich text node or block may carry its content in, most specific first.
_TEXT_ATTRS = (
    "text",
    "texts",
    "items",
    "rows",
    "cells",
    "parts",
    "blocks",   # a quote, a list or a details section nests its content here
    "caption",
    "title",
    "content",
    "quote",
    "code",
    "value",
)

#: Inline nodes that carry their words directly under ``text``.
_TEXT_LEAVES = (
    "textplain", "textbold", "textitalic", "textunderline", "textstrike",
    "textfixed", "textcode", "textsubscript", "textsuperscript", "textmark",
    "textmention", "texthashtag", "textcashtag", "textbotcommand", "textemail",
    "texturl", "textphone", "textdate", "textmath", "textanchor",
)

#: Nodes whose content is a list of child nodes under ``texts``.
_TEXT_LISTS = ("textconcat", "textwithentities")

#: Block nodes: a builder for the line(s) they contribute.
_BLOCK_SEPARATORS = {
    "pageblockdivider": "──────────",
    "pageblockanchor": "",
}


def _kind(node: Any) -> str:
    """The node's own tag, lowercased, however the node carries it.

    A ``to_dict`` result keys it under ``_``; a Telethon object is named after its class; a
    plain object may carry ``_`` as an attribute. One fact, three carriers.
    """
    if isinstance(node, dict):
        tag = node.get("_") or node.get("type") or ""
    else:
        tag = (getattr(node, "_", None) or getattr(node, "type", None)
               or type(node).__name__)
    return str(tag).replace("TL", "", 1).lower() if tag else ""


def _attr(node: Any, name: str) -> Any:
    """One field, from a dict by key or from an object by attribute."""
    if isinstance(node, dict):
        return node.get(name)
    return getattr(node, name, None)


def _flatten(node: Any, depth: int = 0) -> str:
    """The visible text of any rich node, tag by tag.

    A list is concatenated with no separator (inline runs), except list items, which are
    lines of their own. Nothing is dropped silently: an unrecognised node falls back to the
    attribute probe so new Telegram nodes degrade to the old behaviour.
    """

    if node is None or depth > 12:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, (int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return "".join(_flatten(x, depth + 1) for x in node)

    kind = _kind(node)

    # -- inline -------------------------------------------------------------
    if kind in _TEXT_LISTS:
        parts = _attr(node, "texts") or []
        return "".join(_flatten(p, depth + 1) for p in parts)
    if kind in _TEXT_LEAVES:
        inner = _attr(node, "text")
        if isinstance(inner, str):
            return inner
        return _flatten(inner, depth + 1)

    # -- blocks -------------------------------------------------------------
    if kind == "pageblocklist":
        lines = [_flatten(item, depth + 1) for item in _attr(node, "items") or []]
        return "\n".join(line for line in lines if line)
    if kind == "pageblocktable":
        rows = []
        for row in _attr(node, "rows") or []:
            cells = _attr(row, "cells") or row
            rows.append(" | ".join(_flatten(c, depth + 1) for c in cells))
        return "\n".join(rows)
    if kind in _BLOCK_SEPARATORS:
        return _BLOCK_SEPARATORS[kind]
    if kind.startswith("pageblock"):
        # paragraph, heading, quote, details, preformatted, photo/video caption: the body
        # is under ``blocks`` for the container kinds and under ``text`` for the leaves.
        body = _flatten(_attr(node, "text"), depth + 1)
        if not body:
            inner = _attr(node, "blocks")
            lines = [_flatten(b, depth + 1) for b in inner or []]
            body = "\n".join(line for line in lines if line)
        if not body:
            body = _flatten(_attr(node, "caption"), depth + 1)
        return body

    # -- anything else: the old probe, which never returns None ------------
    if isinstance(node, dict):
        for attr in _TEXT_ATTRS:
            got = _flatten(node[attr], depth + 1) if attr in node else ""
            if got.strip():
                return got
        return ""

    for attr in _TEXT_ATTRS:
        value = getattr(node, attr, None)
        if value is None:
            continue
        if isinstance(value, (str, list, tuple, int, float)) or hasattr(value, "__dict__"):
            got = _flatten(value, depth + 1)
            if got.strip():
                return got
    return ""


def _visible_text(msg: Any) -> str:
    """The visible text of a message, rich or plain.

    Plain messages keep using ``message``/``text``; a rich message is flattened block by
    block (blank blocks dropped) so the screen reads as it looks.
    """

    plain = getattr(msg, "message", "") or getattr(msg, "text", "") or ""
    if plain:
        return plain
    rich = getattr(msg, "rich_message", None)
    if rich is None:
        return ""
    lines: list[str] = []
    title = _flatten(_attr(rich, "title")).strip()
    if title:
        lines.append(title)
    for block in _attr(rich, "blocks") or []:
        got = _flatten(block).strip()
        if got:
            lines.append(got)
    return "\n".join(lines)


class TelethonClient:
    """A thin, model-translating wrapper over ``telethon.TelegramClient``."""

    def __init__(
        self,
        *,
        api_id: int,
        api_hash: str,
        session_path: Path,
        session_string: str | None = None,
        client_factory: Any | None = None,
    ) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        self._session_path = session_path
        self._session_string = session_string
        self._client_factory = client_factory
        self._client: Any | None = None

    # -- lifecycle -------------------------------------------------------------

    async def __aenter__(self) -> "TelethonClient":
        _require_telethon()
        from telethon import TelegramClient
        from telethon.sessions import StringSession

        factory = self._client_factory or TelegramClient
        session = StringSession(self._session_string or "")
        # No session string yet -> Telethon writes to the given file path is not
        # used; we persist the string ourselves after connect.
        self._client = factory(
            session,
            self._api_id,
            self._api_hash,
            connection_retries=3,
            request_retries=3,
        )
        try:
            await self._client.connect()
        except Exception as exc:  # pragma: no cover - network path
            raise SessionError(f"could not connect to Telegram: {exc}") from exc
        if not await self._client.is_user_authorized():
            await self._client.disconnect()
            self._client = None
            raise SessionError(
                "MTProto session is not authorized; run `tgdrive login` first"
            )
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            try:
                self._persist_session()
            finally:
                await self._client.disconnect()
                self._client = None

    def _persist_session(self) -> None:
        if self._client is None:
            return
        string = self._client.session.save()
        if string:
            ensure_private_dir(self._session_path.parent)
            self._session_path.write_text(string, encoding="utf-8")
            ensure_file_mode(self._session_path)

    def session_secret(self) -> str | None:
        if self._session_string:
            return self._session_string
        try:
            if self._session_path.is_file():
                return self._session_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return None

    # -- translations ----------------------------------------------------------

    def _user_info(self, entity: Any) -> UserInfo:
        return UserInfo(
            id=int(getattr(entity, "id", 0)),
            username=getattr(entity, "username", None),
            first_name=getattr(entity, "first_name", None),
            is_bot=bool(getattr(entity, "bot", False)),
            is_self=bool(getattr(entity, "is_self", False)),
        )

    def _to_message(self, msg: Any, base_row: int = 0) -> Message:
        buttons: list[Button] = []
        grid = getattr(msg, "buttons", None) or []
        idx = 0
        for r, row in enumerate(grid):
            for c, btn in enumerate(row):
                data = getattr(btn, "data", None)
                url = getattr(btn, "url", None)
                if data is not None:
                    kind = "callback"
                elif url is not None:
                    kind = "url"
                elif getattr(btn, "query", None) is not None:
                    kind = "switch_inline"
                else:
                    kind = "other"
                if isinstance(data, (bytes, bytearray)):
                    data = data.decode("utf-8", errors="replace")
                buttons.append(
                    Button(
                        index=idx,
                        label=getattr(btn, "text", "") or "",
                        kind=kind,
                        data=data,
                        row=r,
                        col=c,
                        url=url,
                    )
                )
                idx += 1
        sender = getattr(msg, "sender", None)
        from_ = self._user_info(sender) if sender is not None else None
        ts = getattr(msg, "date", None) or datetime.now(timezone.utc)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        edit = getattr(msg, "edit_date", None)
        if edit is not None and edit.tzinfo is None:
            edit = edit.replace(tzinfo=timezone.utc)
        reply_to = getattr(msg, "reply_to_msg_id", None)
        return Message(
            id=int(getattr(msg, "id", 0)),
            text=_visible_text(msg),
            buttons=buttons,
            ts=ts,
            from_=from_,
            out=bool(getattr(msg, "out", False)),
            reply_to=reply_to,
            edit_date=edit,
        )

    # -- seam ------------------------------------------------------------------

    async def get_me(self) -> UserInfo:
        me = await self._client.get_me()  # type: ignore[union-attr]
        return self._user_info(me)

    async def resolve(self, peer: str) -> UserInfo:
        try:
            entity = await self._client.get_entity(peer)  # type: ignore[union-attr]
        except Exception as exc:
            raise MTProtoRefused(f"could not resolve peer {peer!r}: {exc}") from exc
        return self._user_info(entity)

    async def send_message(self, peer: str, text: str) -> Message:
        try:
            sent = await self._client.send_message(peer, text)  # type: ignore[union-attr]
        except Exception as exc:
            raise _translate(exc) from exc
        return self._to_message(sent)

    async def get_messages(self, peer: str, *, limit: int = 30, min_id: int = 0) -> list[Message]:
        fetched = await self._client.get_messages(peer, limit=limit, min_id=min_id)  # type: ignore[union-attr]
        return [self._to_message(m) for m in fetched]

    async def press_callback(self, peer: str, message_id: int, data: bytes) -> None:
        try:
            msg = await self._client.get_messages(peer, ids=message_id)  # type: ignore[union-attr]
            if msg is None:
                raise MTProtoRefused(
                    f"message {message_id} no longer exists in the chat"
                )
            await msg.click(data=data)
        except MTProtoRefused:
            raise
        except Exception as exc:
            raise _translate(exc) from exc

    async def get_commands(self, peer: str) -> list[str]:
        """Best-effort fetch of the bot's command list. Never raises for no info."""

        try:
            from telethon.tl import functions, types

            result = await self._client(  # type: ignore[union-attr]
                functions.bots.GetBotCommandsRequest(
                    scope=types.BotCommandScopeDefault(),
                    lang_code="",
                )
            )
        except MTProtoRefused:
            raise
        except Exception:
            return []
        commands: list[str] = []
        for entry in getattr(result, "commands", []) or []:
            name = getattr(entry, "command", None)
            if name:
                commands.append(name)
        return commands


def _translate(exc: Exception) -> MTProtoRefused:
    """Map a Telethon exception to a neutral refusal carrying Telegram's text."""

    text = str(exc) or exc.__class__.__name__
    retry_after = getattr(exc, "seconds", None)
    return MTProtoRefused(text, retry_after=retry_after)


def build_client(
    api_id: int,
    api_hash: str,
    session_path: Path,
    session_string: str | None = None,
) -> TelethonClient:
    return TelethonClient(
        api_id=api_id,
        api_hash=api_hash,
        session_path=session_path,
        session_string=session_string,
    )


__all__ = [
    "API_HASH_ENV",
    "API_ID_ENV",
    "TelethonClient",
    "build_client",
    "credentials_from_env",
    "TelegramRefused",
]
