"""read must show the screen the driver attached to, even when it predates this process.

The rule this pins: the default window is "since the screen I attached to" (an id
floor), never "since this process started" (a time floor). The one-shot CLI makes the
difference unavoidable - every invocation is a fresh process, and the screen inside a
workspace was created a minute earlier, so a time floor returned nothing while `screen`
showed the message.
"""
from __future__ import annotations

from datetime import timedelta

import pytest

from tgdrive.core.models import Message, utcnow
from tgdrive.driver import Driver
from tgdrive.mtproto.fake import FakeMTProtoClient

from ..conftest import FakeBot, make_profile
from .test_script import _fast_policy


@pytest.mark.asyncio
async def test_read_shows_a_screen_created_before_this_process_started() -> None:
    """The attach screen is the current screen even though it is 'older' than us."""

    bot = FakeBot()
    # A screen that already existed when we attached - the ordinary case in a chat.
    existing = Message(
        id=41,
        text="📦 test\nالحالة: نشِطة",
        ts=utcnow() - timedelta(minutes=3),
        from_=bot.client.peer,
        out=False,
    )
    bot.client._msgs[existing.id] = existing  # type: ignore[attr-defined]

    driver = Driver(make_profile(policy=_fast_policy()), client=bot.client)
    async with driver:
        await driver.refresh()
        visible = driver.read_messages()
    ids = [m.id for m in visible]
    assert existing.id in ids, (
        "read hid the screen the driver attached to, because it predates the process"
    )


@pytest.mark.asyncio
async def test_read_still_excludes_genuinely_stale_history() -> None:
    """The defect the floor exists for: a much older message must stay out."""

    bot = FakeBot()
    current = Message(id=90, text="current screen", ts=utcnow(), from_=bot.client.peer, out=False)
    stale = Message(
        id=3, text="from days ago", ts=utcnow() - timedelta(days=5), from_=bot.client.peer, out=False
    )
    bot.client._msgs[stale.id] = stale  # type: ignore[attr-defined]
    bot.client._msgs[current.id] = current  # type: ignore[attr-defined]

    driver = Driver(make_profile(policy=_fast_policy()), client=bot.client)
    async with driver:
        await driver.refresh()
        visible = driver.read_messages()
    ids = [m.id for m in visible]
    assert current.id in ids
    assert stale.id not in ids, "read returned pre-session history"


@pytest.mark.asyncio
async def test_an_explicit_since_timestamp_lifts_the_id_floor() -> None:
    """`--since <ts>` is an explicit window; it must not also be clipped by the id."""

    bot = FakeBot()
    old = Message(
        id=10, text="older but wanted", ts=utcnow() - timedelta(minutes=30),
        from_=bot.client.peer, out=False,
    )
    new = Message(id=99, text="newer", ts=utcnow(), from_=bot.client.peer, out=False)
    bot.client._msgs[old.id] = old  # type: ignore[attr-defined]
    bot.client._msgs[new.id] = new  # type: ignore[attr-defined]

    driver = Driver(make_profile(policy=_fast_policy()), client=bot.client)
    async with driver:
        await driver.refresh()
        visible = driver.read_messages(since=utcnow() - timedelta(hours=1))
    ids = [m.id for m in visible]
    assert old.id in ids and new.id in ids
