"""The reusability claim, demonstrated offline.

The tool must run **unchanged** against a *different* bot, and adding a bot must
be a profile only. A live second bot needs credentials we do not have here, so
this test demonstrates the invariant that matters and *is* checkable offline: two
structurally different bots — different usernames, different menus, different
flow — are driven through the **same** `Driver` and `ScriptRunner` code, with
only the profile (name + `@username`) and the bot's own replies differing.

If a future change special-cases one bot, this test and the coupling gate both go
red.
"""

from __future__ import annotations

import pytest

from tgdrive.core.models import UserInfo
from tgdrive.core.profile import Policy, Profile
from tgdrive.driver import Driver
from tgdrive.mtproto.fake import FakeMTProtoClient, button
from tgdrive.script import Script, ScriptRunner


def _policy() -> Policy:
    return Policy(min_send_interval_s=0.0, max_sends_per_run=20, default_timeout_s=0.5)


def _bot_a_handler(trigger: str):
    if trigger == "/start":
        return ("Alpha bot ready", [button("Go", "a:go", index=0, row=0, col=0)])
    if trigger == "cb:a:go":
        return ("Alpha running", [])
    return ("alpha echo", [])


def _bot_b_handler(trigger: str):
    if trigger == "/start":
        return (
            "Beta dashboard",
            [
                button("Reports", "b:reports", index=0, row=0, col=0),
                button("Users", "b:users", index=1, row=0, col=1),
            ],
        )
    if trigger == "cb:b:reports":
        return ("Beta reports: ok", [button("Home", "b:home", index=0, row=0, col=0)])
    return ("beta echo", [])


async def _drive(profile: Profile, handler, script_text: str):
    peer = UserInfo(id=999, username=profile.username, is_bot=True)
    client = FakeMTProtoClient(handler=handler, peer=peer)
    driver = Driver(profile, client=client)
    async with driver:
        runner = ScriptRunner(driver)
        results = await runner.run(Script.parse(script_text))
    return results, client


@pytest.mark.asyncio
async def test_two_different_bots_same_code_path() -> None:
    profile_a = Profile(name="alpha", username="alpha_bot", policy=_policy())
    profile_b = Profile(name="beta", username="beta_bot", policy=_policy())

    script_a = 'send /start\nexpect --contains "Alpha"\nexpect --buttons 1\ntap --index 0\nexpect --contains "running"\n'
    script_b = 'send /start\nexpect --contains "Beta"\nexpect --buttons 2\ntap --label "Reports"\nexpect --contains "reports"\n'

    results_a, client_a = await _drive(profile_a, _bot_a_handler, script_a)
    results_b, client_b = await _drive(profile_b, _bot_b_handler, script_b)

    assert all(r.ok for r in results_a)
    assert all(r.ok for r in results_b)

    # The only bot-specific things are data: the peer and the replies.
    assert client_a.peer.username == "alpha_bot"
    assert client_b.peer.username == "beta_bot"
    assert client_a.sent == [("@alpha_bot", "/start")]
    assert client_b.sent == [("@beta_bot", "/start")]


@pytest.mark.asyncio
async def test_same_script_runs_against_any_matching_bot() -> None:
    """One script, two handlers — the script is data, not code."""

    profile_a = Profile(name="alpha", username="alpha_bot", policy=_policy())
    profile_b = Profile(name="beta", username="beta_bot", policy=_policy())
    common_script = 'send /start\nexpect --buttons-at-least 1\n'

    ra, _ = await _drive(profile_a, _bot_a_handler, common_script)
    rb, _ = await _drive(profile_b, _bot_b_handler, common_script)
    assert all(r.ok for r in ra) and all(r.ok for r in rb)
