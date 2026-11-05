"""Shared, network-free fixtures.

Everything here uses an injected fake transport or pure functions. Importing the
test suite must never open a socket — the live test is the only exception and it
is gated behind an env flag (see ``test_live.py``).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:  # allow running without an editable install
    sys.path.insert(0, str(SRC))

from tgdrive.core.profile import Policy, Profile  # noqa: E402
from tgdrive.driver import Driver  # noqa: E402
from tgdrive.mtproto.fake import Button, FakeMTProtoClient, button  # noqa: E402


def make_profile(**over) -> Profile:
    base = dict(
        name="example",
        username="target_bot",
        display_name="Example",
        operator_user_id=1000,
        policy=Policy(min_send_interval_s=0.0, max_sends_per_run=50, default_timeout_s=1.0),
    )
    base.update(over)
    return Profile(**base)


class FakeBot:
    """A tiny scripted bot: a root menu with two buttons, each opening a screen.

    The callback data scheme is ``open:<slug>`` and ``back``. Text triggers are
    ``/start`` and anything else echoes.
    """

    def __init__(self) -> None:
        self.client = FakeMTProtoClient(handler=self.handle)

    def handle(self, trigger: str):
        if trigger == "/start" or trigger == "menu":
            return (
                "Welcome to the demo bot.\nChoose a section.",
                [
                    button("📦 Workspaces", "open:workspaces", index=0, row=0, col=0),
                    button("⚙️ Settings", "open:settings", index=1, row=0, col=1),
                ],
            )
        if trigger == "cb:open:workspaces":
            return (
                "Workspaces: demo, staging",
                [button("⬅️ Back", "back", index=0, row=0, col=0)],
            )
        if trigger == "cb:open:settings":
            return ("Settings", [button("⬅️ Back", "back", index=0, row=0, col=0)])
        if trigger == "cb:back":
            return (
                "Welcome to the demo bot.\nChoose a section.",
                [
                    button("📦 Workspaces", "open:workspaces", index=0, row=0, col=0),
                    button("⚙️ Settings", "open:settings", index=1, row=0, col=1),
                ],
            )
        return (f"echo: {trigger}", [])


@pytest.fixture
def fake_bot() -> FakeBot:
    return FakeBot()


@pytest.fixture
def driver(fake_bot: FakeBot) -> Driver:
    prof = make_profile()
    return Driver(prof, client=fake_bot.client)


@pytest.fixture
def state_home(tmp_path, monkeypatch) -> Path:
    monkeypatch.setenv("TGDRIVE_HOME", str(tmp_path / "state"))
    return tmp_path / "state"


@pytest.fixture(autouse=True)
def _forbid_network(request, monkeypatch):
    """Prove the suite is network-free: block DNS and TCP for every test.

    The opt-in live test (marked ``live``) is exempt, and it is skipped unless
    ``TGDRIVE_LIVE=1``. Any other test that reaches for a socket fails loudly
    instead of silently passing because the network happened to be up.
    """

    if request.node.get_closest_marker("live"):
        return

    import socket as _socket

    def _blocked(*args, **kwargs):
        raise RuntimeError("network access is forbidden in the test suite")

    monkeypatch.setattr(_socket, "create_connection", _blocked)
    monkeypatch.setattr(_socket, "getaddrinfo", _blocked)
