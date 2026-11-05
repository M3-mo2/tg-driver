"""The driver: the one place behaviour lives.

:class:`Driver` owns the MTProto session and a pull-based message pump. It turns
the narrow transport seam into the verbs the spec asks for — ``send``, ``start``,
``commands``, ``last``, ``transcript``, ``buttons``, ``tap``, ``wait_for`` — and
enforces the safety rules (wrong-bot guard, mutating policy, rate limits) in one
place so neither the CLI nor the DSL can bypass them.

Honesty rules, stated as code:

* an action that produces no inbound reply in time returns a reply with
  ``no_reply=True`` — it is never silently treated as success;
* a tap Telegram refuses is re-raised as :class:`TelegramRefused` carrying
  Telegram's own message;
* every mutation appends to the transcript with ``sent_at``/``received_at``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tgdrive.core.errors import (
    ConfigError,
    NoReply,
    PolicyRefused,
    Refused,
    TelegramRefused,
)
from tgdrive.core.models import Button, Message, Reply, utcnow
from tgdrive.core.profile import Profile
from tgdrive.core.redact import Redactor
from tgdrive.core.transcript import Transcript
from tgdrive.mtproto.base import MTProtoClient, MTProtoRefused

ClientFactory = Callable[[Profile, Path | None], MTProtoClient]
Predicate = Callable[[Message], bool]

_POLL_INTERVAL_S = 0.05
_MAX_FETCH = 100


class Driver:
    """Drive one bot, as defined by one :class:`~tgdrive.core.profile.Profile`.

    ``client_factory`` is the injection seam: production passes the Telethon
    builder, tests pass a factory returning a
    :class:`~tgdrive.mtproto.fake.FakeMTProtoClient`. The driver itself never
    names a transport.
    """

    def __init__(
        self,
        profile: Profile,
        *,
        client_factory: ClientFactory | None = None,
        client: MTProtoClient | None = None,
        transcript: Transcript | None = None,
        redactor: Redactor | None = None,
        confirm_mutating: Callable[[str], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if client is None and client_factory is None:
            raise ConfigError("Driver needs a client or a client_factory")
        self.profile = profile
        self._client_factory = client_factory
        self._client: MTProtoClient | None = client
        self._own_client = client is None
        self.redactor = redactor or Redactor()
        self.transcript = transcript or Transcript(redactor=self.redactor)
        self._confirm_mutating = confirm_mutating
        self._clock = clock

        self._inbound: list[Message] = []
        self._all: list[Message] = []
        self._last_seen_id = 0
        self._started = False
        self._last_send_at: float | None = None
        self._send_count = 0
        self._me = None

    # -- lifecycle -------------------------------------------------------------

    async def __aenter__(self) -> "Driver":
        if self._client is None:
            assert self._client_factory is not None
            session_path = _default_session_path(self.profile.name)
            self._client = self._client_factory(self.profile, session_path)
        await self._client.__aenter__()
        if self._client.session_secret():
            self.redactor.add_secret(self._client.session_secret())
        self._me = await self._client.get_me()
        self.transcript.meta(
            event="start",
            profile=self.profile.name,
            target=self.profile.peer,
            operator_user_id=self._me.id,
        )
        self._started = True
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._client is not None:
            try:
                await self._client.__aexit__(exc_type, exc, tb)
            finally:
                if self._own_client:
                    self._client = None

    @property
    def me(self):
        return self._me

    # -- read ------------------------------------------------------------------

    def last(self, n: int = 1) -> list[Message]:
        """The last *n* inbound (bot) messages, oldest first."""

        if n <= 0:
            return []
        return self._inbound[-n:]

    def transcript_messages(self) -> list[Message]:
        """Every message seen this run, in order."""

        return list(self._all)

    def last_screen(self) -> Message | None:
        return self._inbound[-1] if self._inbound else None

    def buttons(self) -> list[Button]:
        screen = self.last_screen()
        return list(screen.buttons) if screen else []

    def button(self, *, index: int | None = None, label: str | None = None) -> Button:
        screen = self.last_screen()
        if screen is None:
            raise Refused("no screen: nothing has been received yet")
        if index is not None:
            if index < 0 or index >= len(screen.buttons):
                raise Refused(
                    f"button index {index} out of range "
                    f"(screen has {len(screen.buttons)} button(s))"
                )
            return screen.buttons[index]
        if label is not None:
            matches = [b for b in screen.buttons if b.label == label]
            if not matches:
                raise Refused(f"no button labelled {label!r} on the latest screen")
            if len(matches) > 1:
                raise Refused(
                    f"button label {label!r} is ambiguous ({len(matches)} matches); "
                    "use --index"
                )
            return matches[0]
        raise Refused("specify a button index or label")

    # -- act -------------------------------------------------------------------

    async def send(
        self,
        text: str,
        *,
        timeout: float | None = None,
        expect_reply: bool = True,
        reply_to: int | None = None,
    ) -> Reply:
        """Send *text* to the bot and collect its reply (if any) within *timeout*."""

        self._check_send_budget()
        await self._rate_limit()
        assert self._client is not None
        sent_at = utcnow()
        self.transcript.event("send", text=text, reply_to=reply_to)
        try:
            out = await self._client.send_message(self.profile.peer, text)
        except MTProtoRefused as exc:
            self.transcript.result({"action": "send", "ok": False, "error": str(exc)})
            raise TelegramRefused(str(exc)) from exc
        self._send_count += 1
        self._last_send_at = self._clock()
        self._record(out, inbound=False)
        self.transcript.event("sent", message_id=out.id, sent_at=sent_at.isoformat())

        reply = Reply(sent_at=sent_at)
        if expect_reply:
            to = self._timeout(timeout)
            got = await self._pump(to, wait_for_inbound=True)
            reply.messages = got
            reply.no_reply = not got
            reply.received_at = utcnow() if got else None
            self.transcript.result(
                {
                    "action": "send",
                    "ok": bool(got),
                    "no_reply": not got,
                    "received": len(got),
                }
            )
        return reply

    async def start(self, *, timeout: float | None = None) -> Reply:
        """Send ``/start`` and collect the opening screen."""

        return await self.send("/start", timeout=timeout)

    async def commands(self) -> list[str]:
        """Return the bot's advertised command list (without the leading ``/``)."""

        assert self._client is not None
        getter = getattr(self._client, "get_commands", None)
        if getter is None:
            return []
        return await getter(self.profile.peer)

    async def tap(
        self,
        *,
        index: int | None = None,
        label: str | None = None,
        mutating: bool = False,
        timeout: float | None = None,
    ) -> Reply:
        """Press an inline button by index or exact label."""

        if mutating:
            self._authorize_mutating(label if label is not None else f"index {index}")
        btn = self.button(index=index, label=label)
        if btn.kind == "url":
            raise Refused(f"button {btn.label!r} is a URL button; there is no callback to press")
        if btn.data is None:
            raise Refused(f"button {btn.label!r} carries no callback data")
        screen = self.last_screen()
        assert screen is not None and self._client is not None

        sent_at = utcnow()
        self.transcript.event(
            "tap",
            index=btn.index,
            label=btn.label,
            data=btn.data,
            mutating=mutating,
            on_message_id=screen.id,
        )
        try:
            await self._client.press_callback(self.profile.peer, screen.id, btn.data.encode())
        except MTProtoRefused as exc:
            self.transcript.result({"action": "tap", "ok": False, "error": str(exc)})
            raise TelegramRefused(str(exc)) from exc

        reply = Reply(sent_at=sent_at)
        to = self._timeout(timeout)
        got = await self._pump(to, wait_for_inbound=True)
        reply.messages = got
        reply.no_reply = not got
        reply.received_at = utcnow() if got else None
        self.transcript.result(
            {
                "action": "tap",
                "ok": bool(got),
                "no_reply": not got,
                "label": btn.label,
            }
        )
        return reply

    async def wait_for(
        self,
        predicate: Predicate,
        *,
        timeout: float | None = None,
    ) -> Message:
        """Wait until a message satisfies *predicate*; raise :class:`NoReply` on timeout."""

        to = self._timeout(timeout)
        deadline = self._clock() + to
        assert self._client is not None
        while True:
            got = await self._pump(0.0, wait_for_inbound=False)
            for msg in got:
                if predicate(msg):
                    self.transcript.result(
                        {"action": "wait_for", "ok": True, "message_id": msg.id}
                    )
                    return msg
            if self._clock() >= deadline:
                self.transcript.result({"action": "wait_for", "ok": False, "no_reply": True})
                raise NoReply(f"no message matched within {to}s")
            await asyncio.sleep(_POLL_INTERVAL_S)

    async def wait_text(
        self,
        *,
        contains: str | None = None,
        regex: str | None = None,
        timeout: float | None = None,
    ) -> Message:
        import re as _re

        pattern = _re.compile(regex) if regex else None

        def match(msg: Message) -> bool:
            if contains is not None and contains not in msg.text:
                return False
            if pattern is not None and not pattern.search(msg.text):
                return False
            return True

        return await self.wait_for(match, timeout=timeout)

    # -- capture ---------------------------------------------------------------

    async def refresh(self) -> list[Message]:
        """Pull any messages not yet seen, without sending anything.

        Used by read-only CLI commands (``read``, ``buttons``) so they see the
        current screen without triggering a bot action.
        """

        return await self._pump(0.0, wait_for_inbound=False)

    def capture(self, name: str) -> Message | None:
        """Snapshot the current screen into the transcript under *name*."""

        screen = self.last_screen()
        self.transcript.capture(name, screen)
        return screen

    # -- internals -------------------------------------------------------------

    def _timeout(self, timeout: float | None) -> float:
        if timeout is not None:
            return timeout
        return self.profile.policy.default_timeout_s

    def _check_send_budget(self) -> None:
        if self._send_count >= self.profile.policy.max_sends_per_run:
            raise PolicyRefused(
                f"send cap reached ({self.profile.policy.max_sends_per_run}); "
                "raise policy.max_sends_per_run to send more in one run"
            )

    async def _rate_limit(self) -> None:
        interval = self.profile.policy.min_send_interval_s
        if self._last_send_at is None or interval <= 0:
            return
        elapsed = self._clock() - self._last_send_at
        if elapsed < interval:
            await asyncio.sleep(interval - elapsed)

    def _authorize_mutating(self, what: str) -> None:
        if not self.profile.policy.allow_mutating:
            raise PolicyRefused(
                f"refusing mutating step ({what}): profile {self.profile.name!r} has "
                "policy.allow_mutating=false. Set it true to create real state."
            )
        if self._confirm_mutating is not None and not self._confirm_mutating(what):
            raise PolicyRefused(f"mutating step ({what}) declined at the confirmation gate")

    def _record(self, msg: Message, *, inbound: bool) -> None:
        self._all.append(msg)
        if msg.id > self._last_seen_id:
            self._last_seen_id = msg.id
        if inbound:
            self._inbound.append(msg)
        self.transcript.message(msg, direction="in" if inbound else "out")

    async def _pump(self, timeout: float, *, wait_for_inbound: bool) -> list[Message]:
        """Fetch new messages for up to *timeout* seconds.

        Returns the inbound messages that arrived. When ``wait_for_inbound`` is
        false the call is a single non-blocking drain.
        """

        assert self._client is not None
        deadline = self._clock() + max(timeout, 0.0)
        collected: list[Message] = []
        first = True
        while True:
            fetched = await self._client.get_messages(
                self.profile.peer, limit=_MAX_FETCH, min_id=self._last_seen_id
            )
            new = sorted((m for m in fetched if m.id > self._last_seen_id), key=lambda m: m.id)
            for msg in new:
                self._record(msg, inbound=not msg.out)
                if not msg.out:
                    collected.append(msg)
            if collected or not wait_for_inbound:
                return collected
            if self._clock() >= deadline or (not first and timeout <= 0):
                return collected
            first = False
            await asyncio.sleep(min(_POLL_INTERVAL_S, max(deadline - self._clock(), 0.0)))


def _default_session_path(profile_name: str) -> Path:
    from tgdrive.core.paths import session_path

    return session_path(profile_name)
