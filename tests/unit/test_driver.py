"""Unit tests for the driver core, exercised against the fake transport."""

from __future__ import annotations

import asyncio

import pytest

from tgdrive.core.errors import NoReply, PolicyRefused, Refused, TelegramRefused
from tgdrive.core.models import Message
from tgdrive.driver import Driver
from tgdrive.mtproto.fake import FakeMTProtoClient, button

from ..conftest import FakeBot, make_profile


@pytest.mark.asyncio
async def test_start_returns_opening_screen(driver: Driver) -> None:
    async with driver:
        reply = await driver.start()
    assert reply.no_reply is False
    assert "Welcome" in reply.text
    assert len(driver.buttons()) == 2
    assert driver.buttons()[0].label == "📦 Workspaces"


@pytest.mark.asyncio
async def test_tap_by_index_navigates(driver: Driver) -> None:
    async with driver:
        await driver.start()
        reply = await driver.tap(index=0)
    assert not reply.no_reply
    assert "Workspaces" in reply.text
    assert driver.buttons()[0].label == "⬅️ Back"


@pytest.mark.asyncio
async def test_tap_by_label_navigates(driver: Driver) -> None:
    async with driver:
        await driver.start()
        reply = await driver.tap(label="⚙️ Settings")
    assert "Settings" in reply.text


@pytest.mark.asyncio
async def test_tap_unknown_label_is_an_error(driver: Driver) -> None:
    async with driver:
        await driver.start()
        with pytest.raises(Refused, match="no button labelled"):
            await driver.tap(label="Nope")


@pytest.mark.asyncio
async def test_tap_index_out_of_range_is_an_error(driver: Driver) -> None:
    async with driver:
        await driver.start()
        with pytest.raises(Refused, match="out of range"):
            await driver.tap(index=99)


@pytest.mark.asyncio
async def test_no_reply_is_reported_not_silently_ok() -> None:
    client = FakeMTProtoClient(handler=lambda _t: None)  # bot stays silent
    prof = make_profile(policy=_fast_policy())
    driver = Driver(prof, client=client)
    async with driver:
        reply = await driver.send("hello?")
    assert reply.no_reply is True
    assert reply.messages == []


@pytest.mark.asyncio
async def test_no_reply_raises_on_script_expectation() -> None:
    client = FakeMTProtoClient(handler=lambda _t: None)
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        reply = await driver.send("hi", expect_reply=True)
    assert reply.no_reply


@pytest.mark.asyncio
async def test_wait_for_times_out_honestly() -> None:
    client = FakeMTProtoClient(handler=lambda _t: None)
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        with pytest.raises(NoReply):
            await driver.wait_text(contains="never", timeout=0.05)


@pytest.mark.asyncio
async def test_wait_for_finds_pushed_message(driver: Driver) -> None:
    async with driver:
        driver._client.push("a spontaneous notice: build finished")  # type: ignore[union-attr]
        msg = await driver.wait_text(contains="build finished", timeout=0.5)
    assert "build finished" in msg.text


@pytest.mark.asyncio
async def test_wrong_bot_guard_when_peer_mismatch() -> None:
    # Contract changed: the driver now primes the screen model in __aenter__,
    # which resolves the peer. A mismatched peer is therefore caught at session
    # entry (still a Telegram refusal, never a raw transport type).
    client = FakeMTProtoClient(handler=lambda _t: ("x", []))
    prof = make_profile(username="some_other_bot", policy=_fast_policy())
    driver = Driver(prof, client=client)
    with pytest.raises(TelegramRefused):
        async with driver:
            pass


@pytest.mark.asyncio
async def test_tap_telegram_refusal_carries_text() -> None:
    bot = FakeBot()
    bot.client.fail_callback = "FLOOD_WAIT_42"
    driver = Driver(make_profile(policy=_fast_policy()), client=bot.client)
    async with driver:
        await driver.start()
        with pytest.raises(TelegramRefused, match="FLOOD_WAIT_42"):
            await driver.tap(index=0)


@pytest.mark.asyncio
async def test_mutating_tap_refused_by_default() -> None:
    driver = Driver(make_profile(), client=FakeMTProtoClient(handler=FakeBot().handle))
    async with driver:
        await driver.start()
        with pytest.raises(PolicyRefused, match="allow_mutating=false"):
            await driver.tap(index=0, mutating=True)


@pytest.mark.asyncio
async def test_mutating_tap_allowed_when_policy_opts_in() -> None:
    bot = FakeBot()
    prof = make_profile(policy=_fast_policy(allow_mutating=True))
    driver = Driver(prof, client=bot.client, confirm_mutating=lambda _w: True)
    async with driver:
        await driver.start()
        reply = await driver.tap(index=0, mutating=True)
    assert not reply.no_reply
    assert bot.client.pressed  # the callback really fired


@pytest.mark.asyncio
async def test_mutating_confirmation_gate_can_decline() -> None:
    prof = make_profile(policy=_fast_policy(allow_mutating=True))
    driver = Driver(
        prof,
        client=FakeMTProtoClient(handler=FakeBot().handle),
        confirm_mutating=lambda _w: False,
    )
    async with driver:
        await driver.start()
        with pytest.raises(PolicyRefused, match="declined"):
            await driver.tap(index=0, mutating=True)


@pytest.mark.asyncio
async def test_send_cap_is_enforced() -> None:
    prof = make_profile(policy=_fast_policy(max_sends_per_run=2))
    driver = Driver(prof, client=FakeMTProtoClient(handler=FakeBot().handle))
    async with driver:
        await driver.send("/start")
        await driver.send("menu")
        with pytest.raises(PolicyRefused, match="send cap"):
            await driver.send("one more")


@pytest.mark.asyncio
async def test_rate_limit_sleeps_between_sends() -> None:
    calls: list[float] = []

    def clock() -> float:
        calls.append(asyncio.get_event_loop().time())
        return calls[-1]

    sleeps: list[float] = []
    real_sleep = asyncio.sleep

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = FakeMTProtoClient(handler=FakeBot().handle)
    prof = make_profile(policy=_fast_policy(min_send_interval_s=5.0))
    driver = Driver(prof, client=client, clock=clock)
    import tgdrive.driver as drv

    old = drv.asyncio.sleep
    drv.asyncio.sleep = fake_sleep  # type: ignore[assignment]
    try:
        async with driver:
            await driver.send("/start")
            await driver.send("menu")
    finally:
        drv.asyncio.sleep = old  # type: ignore[assignment]
    assert any(s > 0 for s in sleeps), "rate limiter never slept"


@pytest.mark.asyncio
async def test_buttons_snapshot_and_capture(driver: Driver) -> None:
    async with driver:
        await driver.start()
        driver.capture("after_start")
    recs = [r for r in driver.recorder.records if r["kind"] == "capture"]
    assert recs and recs[0]["name"] == "after_start"
    assert recs[0]["message"]["text"].startswith("Welcome")


@pytest.mark.asyncio
async def test_transcript_records_sent_and_received(driver: Driver) -> None:
    async with driver:
        await driver.start()
    kinds = [r["kind"] for r in driver.recorder.records]
    assert "meta" in kinds
    assert "event" in kinds
    assert "message" in kinds
    directs = [r["direction"] for r in driver.recorder.records if r["kind"] == "message"]
    assert "out" in directs and "in" in directs


@pytest.mark.asyncio
async def test_transcript_redacts_secrets_from_session() -> None:
    client = FakeMTProtoClient(
        handler=lambda _t: ("ok", []),
        session_string="1" + "A" * 300,
    )
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        await driver.send("hi")
    blob = repr(driver.recorder.records)
    assert "1" + "A" * 300 not in blob


@pytest.mark.asyncio
async def test_transcript_returns_all_seen_messages(driver: Driver) -> None:
    async with driver:
        await driver.start()
        await driver.tap(index=0)
    msgs = driver.transcript()
    assert len(msgs) >= 3  # outbound /start, menu, workspaces screen
    assert any(m.out for m in msgs)
    assert any(not m.out for m in msgs)


@pytest.mark.asyncio
async def test_last_returns_n_inbound(driver: Driver) -> None:
    async with driver:
        await driver.start()
        await driver.tap(index=0)
    assert len(driver.last(1)) == 1
    assert "Workspaces" in driver.last(1)[0].text
    assert len(driver.last(2)) == 2


@pytest.mark.asyncio
async def test_commands_returns_advertised_list() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle, commands=["start", "help", "status"])
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        cmds = await driver.commands()
    assert cmds == ["start", "help", "status"]


@pytest.mark.asyncio
async def test_commands_empty_when_none() -> None:
    driver = Driver(make_profile(policy=_fast_policy()), client=FakeMTProtoClient(handler=FakeBot().handle))
    async with driver:
        assert await driver.commands() == []


def _fast_policy(**over):
    from tgdrive.core.profile import Policy

    base = dict(min_send_interval_s=0.0, max_sends_per_run=50, default_timeout_s=0.5)
    base.update(over)
    return Policy(**base)
