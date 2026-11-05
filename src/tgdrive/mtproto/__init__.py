"""Concrete MTProto transports.

The driver depends only on :mod:`tgdrive.mtproto.base` (the protocol). Real code
lives in :mod:`tgdrive.mtproto.telethon_client`; tests use
:mod:`tgdrive.mtproto.fake`.
"""

from __future__ import annotations

__all__ = ["base", "fake", "telethon_client"]
