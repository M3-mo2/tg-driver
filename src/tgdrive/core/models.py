"""The small, transport-neutral data model the driver speaks in.

Nothing here knows Telethon, aiogram, HTTP or Telegram's wire format. A driver
implementation translates its transport into these objects once, at the seam.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

ButtonKind = Literal["callback", "url", "switch_inline", "other"]

# The honest verdict of an action that expected the screen to move. ``no_reply``
# (the old verdict) is gone: an edit of the same message is a real response.
TapOutcome = Literal["new_message", "edited", "no_change", "refused"]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class UserInfo:
    """Who a message came from. ``id`` is provided by the transport."""

    id: int
    username: str | None = None
    first_name: str | None = None
    is_bot: bool = True
    is_self: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "username": self.username,
            "first_name": self.first_name,
            "is_bot": self.is_bot,
            "is_self": self.is_self,
        }


@dataclass(slots=True)
class Button:
    """One inline button on a screen.

    ``index`` is the flat position across the whole keyboard (row-major), which
    is what ``tap --index`` addresses. ``kind`` distinguishes a callback from a
    URL; ``data`` carries the callback payload (already redacted when rendered).
    """

    index: int
    label: str
    kind: ButtonKind = "other"
    data: str | None = None
    row: int = 0
    col: int = 0
    url: str | None = None

    def to_dict(self, redact: bool = True) -> dict[str, Any]:
        data = self.data
        if data is not None and redact:
            data = _summarize(data)
        return {
            "index": self.index,
            "label": self.label,
            "kind": self.kind,
            "data": data,
            "row": self.row,
            "col": self.col,
            "url": self.url,
        }


def _summarize(data: str, limit: int = 120) -> str:
    if len(data) <= limit:
        return data
    return data[:limit] + f"…(+{len(data) - limit})"


@dataclass(slots=True)
class Message:
    """A message observed in the chat, whether inbound or our own."""

    id: int
    text: str
    buttons: list[Button] = field(default_factory=list)
    ts: datetime = field(default_factory=utcnow)
    from_: UserInfo | None = None
    out: bool = False
    raw: dict[str, Any] | None = None
    reply_to: int | None = None
    edit_date: datetime | None = None

    def to_dict(self, redact: bool = True) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "buttons": [b.to_dict(redact=redact) for b in self.buttons],
            "ts": self.ts.isoformat(),
            "edit_date": self.edit_date.isoformat() if self.edit_date else None,
            "from": self.from_.to_dict() if self.from_ else None,
            "out": self.out,
            "reply_to": self.reply_to,
        }

    def has_button(self, label: str) -> bool:
        return any(b.label == label for b in self.buttons)

    def matches(self, text: str | None) -> bool:
        if text is None:
            return True
        return text in self.text

    def content_fingerprint(self) -> tuple:
        """The screen content that can change without the id changing.

        Deliberately excludes ``ts`` (a message's creation time is fixed) but
        **includes** ``edit_date``: an in-place edit is a real change even when
        text and buttons happen to be byte-identical.
        """

        return (
            self.id,
            self.text,
            tuple((b.index, b.label, b.kind, b.data, b.url) for b in self.buttons),
            self.edit_date.isoformat() if self.edit_date else None,
        )


@dataclass(slots=True)
class Screen:
    """The driver's notion of "what the bot is showing right now".

    A screen is the latest inbound message plus the moment it was last touched.
    An **edit in place** — same ``id``, new text/buttons/``edit_date`` — is a new
    screen. This is the model that lets the driver observe a bot which never
    sends a second message (see ``docs/ARCHITECTURE.md``).
    """

    message: Message
    seen_at: datetime

    @property
    def id(self) -> int:
        return self.message.id

    @property
    def text(self) -> str:
        return self.message.text

    @property
    def buttons(self) -> list[Button]:
        return list(self.message.buttons)

    @property
    def edit_date(self) -> datetime | None:
        return self.message.edit_date

    def fingerprint(self) -> tuple:
        return self.message.content_fingerprint()

    def has_button(self, label: str) -> bool:
        return self.message.has_button(label)

    def to_dict(self, redact: bool = True) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "buttons": [b.to_dict(redact=redact) for b in self.buttons],
            "edit_date": self.edit_date.isoformat() if self.edit_date else None,
            "seen_at": self.seen_at.isoformat(),
            "ts": self.message.ts.isoformat(),
        }



@dataclass(slots=True)
class Reply:
    """The outcome of an action: what arrived, and how the screen moved.

    ``outcome`` is the honest classification. For an action that expected the
    screen to change it is one of ``new_message`` / ``edited`` / ``no_change``;
    a Telegram refusal is :class:`~tgdrive.core.errors.TelegramRefused`, raised
    rather than returned. ``no_reply`` remains only as a convenience mirror of
    ``outcome == "no_change"`` — an **edit is never a no-reply**.
    """

    messages: list[Message] = field(default_factory=list)
    no_reply: bool = False
    outcome: TapOutcome | None = None
    sent_at: datetime | None = None
    received_at: datetime | None = None
    before: Screen | None = None
    after: Screen | None = None

    @property
    def text(self) -> str:
        return self.messages[-1].text if self.messages else ""

    @property
    def last(self) -> Message | None:
        return self.messages[-1] if self.messages else None

    @property
    def changed(self) -> bool:
        """True when the screen moved: a new message or an in-place edit."""

        return self.outcome in {"new_message", "edited"}

    @property
    def screen(self) -> Screen | None:
        return self.after

    def to_dict(self, redact: bool = True) -> dict[str, Any]:
        return {
            "no_reply": self.no_reply,
            "outcome": self.outcome,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "before": self.before.to_dict(redact=redact) if self.before else None,
            "after": self.after.to_dict(redact=redact) if self.after else None,
            "messages": [m.to_dict(redact=redact) for m in self.messages],
        }
