"""Tests that pin the four measured edit-in-place defects.

Each test below **fails on the old behaviour** and passes on the fixed one; the
companion ``scripts/bite_edit_in_place.py`` reintroduces each old assumption and
shows the matching test going red, then restores it:

1. ``tap`` on an in-place edit is classified ``edited`` (never ``no_reply``);
2. buttons are assertable when a screen carries **no text at all**;
3. ``read`` is floored: it never hands back pre-session history;
4. ``wait --changed`` observes a same-id edit.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from tgdrive.core.errors import NoChange
from tgdrive.core.models import Message, utcnow
from tgdrive.driver import Driver
from tgdrive.mtproto.fake import FakeMTProtoClient, button
from tgdrive.script import Script, ScriptRunner, render_screen

from ..conftest import FakeBot, make_profile
from .test_script import _fast_policy


# -- defect 1: a successful in-place edit must not read as no_reply -----------

@pytest.mark.asyncio
async def test_tap_in_place_edit_is_classified_edited() -> None:
    bot = FakeBot()  # edit_in_place=True (the measured target bot's behaviour)
    driver = Driver(make_profile(policy=_fast_policy()), client=bot.client)
    async with driver:
        await driver.start()
        before = driver.screen()
        assert before is not None
        reply = await driver.tap(index=0)
    assert reply.outcome == "edited"
    assert reply.no_reply is False
    assert reply.after is not None and reply.after.id == before.id
    assert reply.after.fingerprint() != before.fingerprint()


# -- defect 2: a screen may be conveyed by buttons with empty text ------------

def _button_only_bot() -> FakeMTProtoClient:
    """A bot whose every screen is an empty-text keyboard (defect 2)."""

    def handler(trigger: str):
        if trigger == "/start":
            return ("", [button("📦 المساحات", "ws:list", index=0)])
        if trigger == "cb:ws:list":
            return ("", [button("🏠 test", "ws:home", index=0)])
        return None

    return FakeMTProtoClient(handler=handler)


@pytest.mark.asyncio
async def test_button_assertions_work_with_no_text() -> None:
    driver = Driver(make_profile(policy=_fast_policy()), client=_button_only_bot())
    async with driver:
        await driver.start()
        screen = driver.screen()
        assert screen is not None and screen.text == ""
        expect_has = Script.parse('expect --has-button "📦 المساحات"\n').steps[0]
        result = await ScriptRunner(driver)._run_step(expect_has)
        assert result.ok is True


@pytest.mark.asyncio
async def test_screen_render_never_hides_an_empty_text_button_set() -> None:
    driver = Driver(make_profile(policy=_fast_policy()), client=_button_only_bot())
    async with driver:
        await driver.start()
        text = render_screen(driver.screen())
    assert "📦 المساحات" in text
    assert "(no buttons)" not in text


# -- defect 3: read is floored to the session --------------------------------

@pytest.mark.asyncio
async def test_read_floor_excludes_pre_session_history() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    stale = Message(
        id=1,
        text="a message from days ago",
        ts=utcnow() - timedelta(days=5),
        from_=client.peer,
        out=False,
    )
    client._msgs[stale.id] = stale  # type: ignore[attr-defined]
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        await driver.start()
        await driver.refresh()
        visible = driver.read_messages()
    ids = [m.id for m in visible]
    assert stale.id not in ids, "read returned stale pre-session history"


# -- defect 4: wait --changed observes a same-id edit -------------------------

@pytest.mark.asyncio
async def test_wait_changed_observes_in_place_edit() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        await driver.start()
        baseline = driver.screen()
        assert baseline is not None

        async def edit_later() -> None:
            await asyncio.sleep(0.05)
            client.push_edit(baseline.id, "edited in place", [button("⬅️ Back", "back")])

        task = asyncio.create_task(edit_later())
        changed = await driver.wait_changed(timeout=1.0)
        await task
    assert changed.id == baseline.id
    assert changed.fingerprint() != baseline.fingerprint()


@pytest.mark.asyncio
async def test_wait_changed_times_out_truthfully() -> None:
    client = FakeMTProtoClient(handler=lambda _t: None)
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        with pytest.raises(NoChange):
            await driver.wait_changed(timeout=0.05)
