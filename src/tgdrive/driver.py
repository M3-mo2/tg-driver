"""The driver: the one place behaviour lives.

:class:`Driver` owns the MTProto session and a pull-based message pump. It turns
the narrow transport seam into the verbs the spec asks for — ``send``, ``start``,
``commands``, ``last``, ``screen``, ``buttons``, ``tap``, ``wait_for``,
``wait_changed`` — and enforces the safety rules (wrong-bot guard, mutating
policy, rate limits) in one place so neither the CLI nor the DSL can bypass them.

The driver's unit of observation is a **screen**, not "the newest message":

* a screen is the latest inbound message's ``(id, text, buttons, edit_date, ts)``;
* a change is **any** difference in that tuple — including an **edit in place**,
  where the bot mutates the message it already sent instead of sending a new one.

Honesty rules, stated as code:

* a ``tap`` is classified as ``new_message`` / ``edited`` / ``no_change``, and a
  Telegram refusal is re-raised as :class:`TelegramRefused` carrying Telegram's
  own text. ``no_reply`` survives only as a synonym for ``no_change``; an edit is
  **never** a no-reply;
* ``read`` has a floor: it never returns messages older than the driver's own
  start (or the last action) unless asked to;
* every mutation appends to the transcript with ``sent_at``/``received_at``.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

from tgdrive.core.errors import (
    ConfigError,
    NoChange,
    NoReply,
    PolicyRefused,
    Refused,
    TelegramRefused,
)
from tgdrive.core.models import Button, Message, Reply, Screen, TapOutcome, utcnow
from tgdrive.core.profile import Profile
from tgdrive.core.redact import Redactor
from tgdrive.core.transcript import Transcript
from tgdrive.mtproto.base import MTProtoClient, MTProtoRefused

ClientFactory = Callable[[Profile, Path | None], MTProtoClient]
Predicate = Callable[[Message], bool]

_POLL_INTERVAL_S = 0.05
_MAX_FETCH = 100
# A small grace when filtering "since the session started": Telegram's server
# clock and ours can differ by a few seconds, and we must not drop the opening
# screen because of it.
_FLOOR_GRACE = timedelta(seconds=10)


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
        recorder: Transcript | None = None,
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
        self.recorder = recorder or Transcript(redactor=self.redactor)
        self._confirm_mutating = confirm_mutating
        self._clock = clock

        # ``_observations`` is every inbound screen state in arrival order — a
        # new message, or an edit of an existing one. ``_inbound`` holds the
        # current state of each distinct message id, for ``read``.
        self._observations: list[Message] = []
        self._inbound: dict[int, Message] = {}
        self._known: dict[int, Message] = {}
        self._all: list[Message] = []
        self._seen: dict[int, Any] = {}
        self._last_seen_id = 0
        self._started = False
        self._last_send_at: float | None = None
        self._send_count = 0
        self._me = None
        self._floor = utcnow()
        self._last_action_at = self._floor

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
        self._floor = utcnow() - _FLOOR_GRACE
        self._last_action_at = self._floor
        self.recorder.meta(
            event="start",
            profile=self.profile.name,
            target=self.profile.peer,
            operator_user_id=self._me.id,
            session_floor=self._floor.isoformat(),
        )
        # Prime the screen model: ingest whatever the chat currently shows
        # *without* recording pre-session history as if it happened this run.
        await self._sync()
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

    @property
    def floor(self):
        """The timestamp before which messages are "history", not this run."""

        return self._floor

    # -- read ------------------------------------------------------------------

    def last(self, n: int = 1) -> list[Message]:
        """The last *n* inbound screens observed, oldest first."""

        if n <= 0:
            return []
        return self._observations[-n:]

    def transcript(self) -> list[Message]:
        """Every message seen this run, in order, as structured objects."""

        return list(self._all)

    def screen(self) -> Screen | None:
        """The current screen: the latest inbound message plus when it was seen."""

        if self._observations:
            msg = self._observations[-1]
            return Screen(message=msg, seen_at=self._seen.get(msg.id, msg.ts))
        latest = self._latest_inbound()
        if latest is None:
            return None
        return Screen(message=latest, seen_at=self._seen.get(latest.id, latest.ts))

    def last_screen(self) -> Message | None:
        return self._observations[-1] if self._observations else self._latest_inbound()

    def _latest_inbound(self) -> Message | None:
        if not self._inbound:
            return None
        return max(self._inbound.values(), key=lambda m: m.id)

    def buttons(self) -> list[Button]:
        screen = self.screen()
        return screen.buttons if screen else []

    def button(self, *, index: int | None = None, label: str | None = None) -> Button:
        screen = self.screen()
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

    def read_messages(
        self,
        *,
        last: int | None = None,
        since: Any = None,
        min_id: int | None = None,
    ) -> list[Message]:
        """Inbound messages for ``read``, floored to the attached screen by default.

        The default window is **since the screen the driver attached to**: the id of
        the newest inbound message at first sight. A message from days ago sits well
        below it and stays excluded (the stale-history defect), while the screen the
        user is currently inside — created before this process started — is included.
        Flooring on the process start time instead made ``read`` return nothing for a
        screen ``screen`` could plainly see.

        ``since`` may be a ``datetime`` (an explicit window, which also lifts the id
        floor), the string ``"action"`` (the last send or tap), or ``None`` for the
        default. ``min_id`` overrides the id floor explicitly.
        """

        # Two rules, both wanted, and they pull opposite ways:
        #   * a message from days ago must not come back (the stale-history defect);
        #   * the screen the user is inside - created before this process attached -
        #     must come back, because reading it is the entire point.
        # So: drop what predates this run, and always keep the newest inbound message,
        # which *is* the screen the user is looking at.
        floor: Any = self._floor
        if since == "action":
            floor = self._last_action_at - _FLOOR_GRACE
        elif since is not None:
            floor = since
        current_id = self._latest_inbound().id if self._latest_inbound() is not None else None
        into = [
            m
            for m in sorted(self._inbound.values(), key=lambda m: m.id)
            if ((m.edit_date or m.ts) >= floor or (current_id is not None and m.id == current_id))
            and (min_id is None or m.id >= min_id)
        ]
        if last:
            into = into[-last:]
        return into

    # -- act -------------------------------------------------------------------

    async def send(
        self,
        text: str,
        *,
        timeout: float | None = None,
        expect_reply: bool = True,
        reply_to: int | None = None,
    ) -> Reply:
        """Send *text* to the bot and classify how the screen moves."""

        self._check_send_budget()
        await self._rate_limit()
        assert self._client is not None
        before = self.screen()
        sent_at = utcnow()
        self.recorder.event("send", text=text, reply_to=reply_to)
        try:
            out = await self._client.send_message(self.profile.peer, text)
        except MTProtoRefused as exc:
            self.recorder.result({"action": "send", "ok": False, "error": str(exc)})
            raise TelegramRefused(str(exc)) from exc
        self._send_count += 1
        self._last_send_at = self._clock()
        self._last_action_at = sent_at
        self._record(out, inbound=False)
        self.recorder.event("sent", message_id=out.id, sent_at=sent_at.isoformat())

        reply = Reply(sent_at=sent_at, before=before)
        if expect_reply:
            to = self._timeout(timeout)
            changed = await self._settle(before, to)
            after = self.screen()
            reply.after = after
            reply.messages = [m for m in changed if not m.out]
            reply.outcome = _classify(before, after)
            reply.no_reply = reply.outcome == "no_change"
            reply.received_at = utcnow() if reply.outcome != "no_change" else None
            self.recorder.result(
                {
                    "action": "send",
                    "ok": reply.outcome != "no_change",
                    "outcome": reply.outcome,
                    "no_change": reply.outcome == "no_change",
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
        """Press an inline button by index or exact label, then classify."""

        if mutating:
            self._authorize_mutating(label if label is not None else f"index {index}")
        btn = self.button(index=index, label=label)
        if btn.kind == "url":
            raise Refused(f"button {btn.label!r} is a URL button; there is no callback to press")
        if btn.data is None:
            raise Refused(f"button {btn.label!r} carries no callback data")
        before = self.screen()
        assert before is not None and self._client is not None

        sent_at = utcnow()
        self._last_action_at = sent_at
        self.recorder.event(
            "tap",
            index=btn.index,
            label=btn.label,
            data=btn.data,
            mutating=mutating,
            on_message_id=before.id,
        )
        try:
            await self._client.press_callback(self.profile.peer, before.id, btn.data.encode())
        except MTProtoRefused as exc:
            self.recorder.result({"action": "tap", "ok": False, "outcome": "refused",
                                  "error": str(exc)})
            raise TelegramRefused(str(exc)) from exc

        reply = Reply(sent_at=sent_at, before=before)
        to = self._timeout(timeout)
        changed = await self._settle(before, to)
        after = self.screen()
        reply.after = after
        reply.messages = [m for m in changed if not m.out]
        reply.outcome = _classify(before, after)
        reply.no_reply = reply.outcome == "no_change"
        reply.received_at = utcnow() if reply.outcome != "no_change" else None
        self.recorder.result(
            {
                "action": "tap",
                "ok": reply.outcome != "no_change",
                "outcome": reply.outcome,
                "no_change": reply.outcome == "no_change",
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
        """Wait until an inbound message satisfies *predicate*; raise :class:`NoReply`."""

        to = self._timeout(timeout)
        deadline = self._clock() + to
        while True:
            for msg in await self._sync():
                if not msg.out and predicate(msg):
                    self.recorder.result(
                        {"action": "wait_for", "ok": True, "message_id": msg.id}
                    )
                    return msg
            if self._clock() >= deadline:
                self.recorder.result({"action": "wait_for", "ok": False, "no_change": True})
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

    async def wait_changed(
        self,
        *,
        changed: bool = True,
        contains: str | None = None,
        has_button: str | None = None,
        no_button: str | None = None,
        button_count: int | None = None,
        buttons_at_least: int | None = None,
        timeout: float | None = None,
    ) -> Screen:
        """Wait until the screen changes (and satisfies any conditions).

        Captures a baseline of the current screen, then polls until its
        fingerprint differs — a new id, or an in-place edit (text/buttons/
        ``edit_date``). On expiry raises :class:`NoChange` truthfully.
        """

        to = self._timeout(timeout)
        deadline = self._clock() + to
        baseline = self.screen()
        while True:
            await self._sync()
            current = self.screen()
            if current is not None:
                moved = (
                    not changed
                    or baseline is None
                    or current.fingerprint() != baseline.fingerprint()
                )
                if moved and _conditions_met(
                    current,
                    contains=contains,
                    has_button=has_button,
                    no_button=no_button,
                    button_count=button_count,
                    buttons_at_least=buttons_at_least,
                ):
                    self.recorder.result(
                        {"action": "wait_changed", "ok": True, "screen_id": current.id}
                    )
                    return current
            if self._clock() >= deadline:
                self.recorder.result(
                    {"action": "wait_changed", "ok": False, "no_change": True}
                )
                raise NoChange(f"screen did not change within {to}s")
            await asyncio.sleep(min(_POLL_INTERVAL_S, max(deadline - self._clock(), 0.0)))

    # -- capture ---------------------------------------------------------------

    async def refresh(self) -> list[Message]:
        """Pull any messages not yet seen, without sending anything.

        Used by read-only CLI commands (``read``, ``buttons``, ``screen``) so they
        see the current screen without triggering a bot action.
        """

        return await self._sync()

    def capture(self, name: str) -> Screen | None:
        """Snapshot the current screen into the transcript under *name*."""

        screen = self.screen()
        self.recorder.capture(name, screen)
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

    def _is_fresh(self, msg: Message) -> bool:
        return (msg.edit_date or msg.ts) >= self._floor

    def _record(self, msg: Message, *, inbound: bool) -> None:
        self._all.append(msg)
        if msg.id > self._last_seen_id:
            self._last_seen_id = msg.id
        if inbound:
            self._inbound.append(msg)
        self.recorder.message(msg, direction="in" if inbound else "out")

    def _ingest_new(self, msg: Message) -> None:
        """Store a message seen for the first time; record it only if this run."""

        self._known[msg.id] = msg
        self._seen[msg.id] = utcnow()
        if msg.id > self._last_seen_id:
            self._last_seen_id = msg.id
        if self._is_fresh(msg):
            self._all.append(msg)
            self.recorder.message(msg, direction="in" if not msg.out else "out")
        if not msg.out:
            self._inbound[msg.id] = msg
            self._observations.append(msg)

    def _ingest_edit(self, msg: Message) -> None:
        """An existing id was edited in place: update state, record the edit."""

        self._known[msg.id] = msg
        self._seen[msg.id] = utcnow()
        if not msg.out:
            self._inbound[msg.id] = msg
            self._observations.append(msg)
        self._all.append(msg)
        self.recorder.message(msg, direction="in" if not msg.out else "out")

    async def _sync(self) -> list[Message]:
        """Fetch the latest window; return inbound messages that are new or edited.

        The window is re-fetched (not ``min_id``-bounded) precisely so an
        **edit in place** — same id, new content, ``edit_date`` set — is visible.
        """

        assert self._client is not None
        try:
            fetched = await self._client.get_messages(
                self.profile.peer, limit=_MAX_FETCH, min_id=0
            )
        except MTProtoRefused as exc:
            # The driver never leaks a transport type. A refusal while fetching —
            # e.g. the wrong-bot guard, which now fires at session entry because
            # `__aenter__` primes the screen — is Telegram's own text, restated.
            raise TelegramRefused(str(exc)) from exc
        changed: list[Message] = []
        for msg in sorted(fetched, key=lambda m: m.id):
            existing = self._known.get(msg.id)
            if existing is None:
                self._ingest_new(msg)
                if not msg.out:
                    changed.append(msg)
            elif existing.content_fingerprint() != msg.content_fingerprint():
                self._ingest_edit(msg)
                changed.append(msg)
        return changed

    async def _settle(self, before: Screen | None, timeout: float) -> list[Message]:
        """Poll until the screen differs from *before*, or *timeout* elapses."""

        deadline = self._clock() + max(timeout, 0.0)
        collected: list[Message] = []
        while True:
            collected.extend(await self._sync())
            current = self.screen()
            if current is not None:
                if before is None:
                    return collected
                if current.fingerprint() != before.fingerprint():
                    return collected
            if self._clock() >= deadline:
                return collected
            await asyncio.sleep(min(_POLL_INTERVAL_S, max(deadline - self._clock(), 0.0)))


def _classify(before: Screen | None, after: Screen | None) -> TapOutcome:
    if after is None:
        return "no_change"
    if before is None:
        return "new_message"
    if after.id != before.id:
        return "new_message"
    if after.fingerprint() != before.fingerprint():
        return "edited"
    return "no_change"


def _conditions_met(
    screen: Screen,
    *,
    contains: str | None,
    has_button: str | None,
    no_button: str | None,
    button_count: int | None,
    buttons_at_least: int | None,
) -> bool:
    if contains is not None and contains not in screen.text:
        return False
    if has_button is not None and not screen.has_button(has_button):
        return False
    if no_button is not None and screen.has_button(no_button):
        return False
    if button_count is not None and len(screen.buttons) != button_count:
        return False
    if buttons_at_least is not None and len(screen.buttons) < buttons_at_least:
        return False
    return True


def _default_session_path(profile_name: str) -> Path:
    from tgdrive.core.paths import session_path

    return session_path(profile_name)
