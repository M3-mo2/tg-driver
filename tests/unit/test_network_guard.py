"""Guard test: the suite's socket blocker is real, so ``no network`` is proven.

The autouse ``_forbid_network`` fixture in ``conftest.py`` replaces
``socket.create_connection`` and ``socket.getaddrinfo``. This test asserts those
replacements actually fire — otherwise the "tests pass with no network" claim
would be vacuous.
"""

from __future__ import annotations

import socket

import pytest


def test_create_connection_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="forbidden"):
        socket.create_connection(("1.1.1.1", 443), 0.1)


def test_getaddrinfo_is_blocked() -> None:
    with pytest.raises(RuntimeError, match="forbidden"):
        socket.getaddrinfo("example.invalid", 443)
