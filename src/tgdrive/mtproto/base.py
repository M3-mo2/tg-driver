"""The transport seam: the *only* interface the driver depends on.

The driver never imports Telethon, aiogram or ``httpx``. It speaks to an
:class:`MTProtoClient` — a narrow protocol — and every implementation is injected
at this seam. That is what makes "another bot = another profile" true: swapping
the bot changes data, never code, and the driver is testable against a fake with
no network.

Implementations: :mod:`tgdrive.mtproto.telethon_client` (real) and
:mod:`tgdrive.mtproto.fake` (tests).
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from tgdrive.core.models import Message, UserInfo


class MTProtoError(Exception):
    """Base error from a transport implementation, before driver translation."""


class MTProtoRefused(MTProtoError):
    """The transport reports Telegram refused the action; carries its text."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@runtime_checkable
class MTProtoClient(Protocol):
    """A logged-in user client that can talk to one or more bot peers.

    All methods are async. ``__aenter__`` establishes the session; ``__aexit__``
    tears it down.
    """

    async def __aenter__(self) -> "MTProtoClient": ...

    async def __aexit__(self, exc_type, exc, tb) -> None: ...

    async def get_me(self) -> UserInfo:
        """Return the logged-in user (the operator's own account)."""

    async def resolve(self, peer: str) -> UserInfo:
        """Resolve a ``@username`` to its entity, raising if it is not a bot/chat."""

    async def send_message(self, peer: str, text: str) -> Message:
        """Send *text* to *peer* and return the resulting (outbound) message."""

    async def get_messages(self, peer: str, *, limit: int = 30, min_id: int = 0) -> list[Message]:
        """Return up to *limit* messages with id greater than *min_id*, oldest first."""

    async def press_callback(self, peer: str, message_id: int, data: bytes) -> None:
        """Press an inline callback button (Telegram's ``GetBotCallbackAnswer``)."""

    async def get_commands(self, peer: str) -> list[str]:
        """Return the bot's advertised commands (without the leading ``/``).

        Best-effort: return an empty list when Telegram does not report any.
        """

    def session_secret(self) -> str | None:
        """A value the redactor must scrub from logs (session string), or ``None``."""
