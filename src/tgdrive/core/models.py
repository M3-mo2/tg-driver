"""The small, transport-neutral data model the driver speaks in.

Nothing here knows Telethon, aiogram, HTTP or Telegram's wire format. A driver
implementation translates its transport into these objects once, at the seam.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

ButtonKind = Literal["callback", "url", "switch_inline", "other"]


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

    def to_dict(self, redact: bool = True) -> dict[str, Any]:
        return {
            "id": self.id,
            "text": self.text,
            "buttons": [b.to_dict(redact=redact) for b in self.buttons],
            "ts": self.ts.isoformat(),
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


@dataclass(slots=True)
class Reply:
    """The outcome of an action: what arrived, and whether anything did.

    ``no_reply`` is the honesty flag. A mutating action that times out is never
    reported as success; it is a :class:`~tgdrive.core.errors.NoReply`.
    """

    messages: list[Message] = field(default_factory=list)
    no_reply: bool = False
    sent_at: datetime | None = None
    received_at: datetime | None = None

    @property
    def text(self) -> str:
        return self.messages[-1].text if self.messages else ""

    @property
    def last(self) -> Message | None:
        return self.messages[-1] if self.messages else None

    def to_dict(self, redact: bool = True) -> dict[str, Any]:
        return {
            "no_reply": self.no_reply,
            "sent_at": self.sent_at.isoformat() if self.sent_at else None,
            "received_at": self.received_at.isoformat() if self.received_at else None,
            "messages": [m.to_dict(redact=redact) for m in self.messages],
        }
