"""A scripted, in-memory :class:`~tgdrive.mtproto.base.MTProtoClient`.

This is the injected double that lets the entire driver, DSL and CLI be exercised
with **no network**. It models a bot by a handler function (or a fixed scripted
queue) so a test can pin exactly what "the bot" replies and which buttons it
shows.

The fake is intentionally part of the shipping package (not ``tests/``) so the
contract tests and any downstream tool can reuse it — the same way the bot's own
repo shares one fake engine and one fake bot across its tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Awaitable, Callable

from tgdrive.core.models import Button, Message, UserInfo
from tgdrive.mtproto.base import MTProtoRefused

# A screen: text plus buttons. The handler maps an inbound (text|callback) to one.
Screen = tuple[str, list[Button]]
ScreenHandler = Callable[[str], Screen | None]


def button(label: str, data: str, index: int = 0, row: int = 0, col: int = 0) -> Button:
    return Button(index=index, label=label, kind="callback", data=data, row=row, col=col)


def url_button(label: str, url: str, index: int = 0, row: int = 0, col: int = 0) -> Button:
    return Button(index=index, label=label, kind="url", url=url, row=row, col=col)


@dataclass
class FakeMTProtoClient:
    """An async client whose replies are decided by ``handler``.

    ``handler`` receives the inbound trigger — a message text for a send, or the
    button's ``callback_data`` (prefixed ``cb:``) for a press — and returns the
    screen the bot displays, or ``None`` for silence.
    """

    handler: ScreenHandler | None = None
    me: UserInfo = field(
        default_factory=lambda: UserInfo(id=1000, username="operator", first_name="Op", is_bot=False)
    )
    peer: UserInfo = field(
        default_factory=lambda: UserInfo(id=2000, username="target_bot", first_name="Bot", is_bot=True)
    )
    latency_s: float = 0.0
    fail_resolve: bool = False
    fail_callback: str | None = None
    session_string: str | None = "fake-session-not-a-real-secret"
    commands: list[str] = field(default_factory=list)
    # How the bot answers a button: ``True`` (default) edits the pressed message
    # in place — the same id, new content, ``edit_date`` set — exactly what the
    # measured target bot does. ``False`` appends a fresh message each time (the
    # old double; kept so a test can pin the difference).
    edit_in_place: bool = True

    # -- recorded interactions (assertion surface for tests) -------------------
    sent: list[tuple[str, str]] = field(default_factory=list)
    pressed: list[tuple[str, int, bytes]] = field(default_factory=list)

    _queue: list[Message] = field(default_factory=list)
    _next_id: int = 500
    _msgs: dict[int, Message] = field(default_factory=dict)
    _entered: bool = False

    # -- lifecycle -------------------------------------------------------------

    async def __aenter__(self) -> "FakeMTProtoClient":
        self._entered = True
        if self.handler is None:
            self.handler = lambda _t: None
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._entered = False

    # -- helpers ---------------------------------------------------------------

    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id

    def _emit_screen(self, screen: Screen, *, edit_id: int | None = None) -> Message:
        text, buttons = screen
        now = datetime.now(timezone.utc)
        if edit_id is not None and self.edit_in_place and edit_id in self._msgs:
            msg = self._msgs[edit_id]
            msg.text = text
            msg.buttons = list(buttons)
            # An edit keeps the creation ``ts`` and sets ``edit_date``. This is
            # the exact shape the measured target bot produces.
            msg.edit_date = now
            return msg
        msg = Message(
            id=self._new_id(),
            text=text,
            buttons=list(buttons),
            ts=now,
            from_=self.peer,
            out=False,
        )
        self._msgs[msg.id] = msg
        self._queue.append(msg)
        return msg

    def push(self, text: str, buttons: list[Button] | None = None) -> Message:
        """Inject an unsolicited message (as if the bot spoke on its own)."""

        return self._emit_screen((text, buttons or []))

    def push_edit(self, message_id: int, text: str, buttons: list[Button] | None = None) -> Message:
        """Edit an existing message in place (same id, ``edit_date`` set)."""

        return self._emit_screen((text, buttons or []), edit_id=message_id)

    # -- seam ------------------------------------------------------------------

    async def get_me(self) -> UserInfo:
        return self.me

    async def resolve(self, peer: str) -> UserInfo:
        if self.fail_resolve:
            raise MTProtoRefused(f"cannot resolve {peer}")
        expected = f"@{self.peer.username}"
        if peer.lstrip("@").lower() != self.peer.username.lower().lstrip("@"):
            raise MTProtoRefused(
                f"peer {peer!r} does not match this fake's bot {expected!r}"
            )
        return self.peer

    async def send_message(self, peer: str, text: str) -> Message:
        await self.resolve(peer)
        self.sent.append((peer, text))
        out = Message(
            id=self._new_id(),
            text=text,
            ts=datetime.now(timezone.utc),
            from_=self.me,
            out=True,
        )
        self._msgs[out.id] = out
        screen = self.handler(text) if self.handler else None
        if screen is not None:
            self._emit_screen(screen)
        return out

    async def get_messages(self, peer: str, *, limit: int = 30, min_id: int = 0) -> list[Message]:
        await self.resolve(peer)
        items = sorted(self._msgs.values(), key=lambda m: m.id)
        items = [m for m in items if m.id > min_id]
        # A real transport returns FRESH objects on every fetch; it never hands the
        # caller the store's own instances. Returning them here would let an
        # in-place edit mutate a copy the caller already holds — a same-id edit
        # would then compare equal to itself and stay invisible, which is exactly
        # the defect the live drive found.
        return [replace(m, buttons=list(m.buttons)) for m in items[-limit:]]

    async def press_callback(self, peer: str, message_id: int, data: bytes) -> None:
        if self.fail_callback is not None:
            raise MTProtoRefused(self.fail_callback)
        await self.resolve(peer)
        self.pressed.append((peer, message_id, data))
        trigger = "cb:" + data.decode("utf-8", errors="replace")
        screen = self.handler(trigger) if self.handler else None
        if screen is not None:
            # A real inline bot edits the message the button lives on. The fake
            # mirrors that by default so navigation tests exercise the edit path.
            self._emit_screen(screen, edit_id=message_id)

    async def get_commands(self, peer: str) -> list[str]:
        await self.resolve(peer)
        return list(self.commands)

    def session_secret(self) -> str | None:
        return self.session_string
