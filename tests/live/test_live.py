"""The opt-in live test.

**Skipped** unless ``TGDRIVE_LIVE=1`` and a real profile + session exist. It
never degrades to a false pass: with the flag set but credentials missing it
still skips with an explicit reason, and any live failure is a real failure.

Enable with::

    TGDRIVE_LIVE=1 TGDRIVE_LIVE_PROFILE=<profile> \\
    python -m pytest tests/live/test_live.py -v

Requirements (all one-time): ``TGDRIVE_API_ID``/``TGDRIVE_API_HASH`` in the
environment and ``tgdrive login --profile <profile>`` already run.
"""

from __future__ import annotations

import os

import pytest

LIVE = os.environ.get("TGDRIVE_LIVE") == "1"
PROFILE = os.environ.get("TGDRIVE_LIVE_PROFILE", "example")

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not LIVE, reason="set TGDRIVE_LIVE=1 to run the live test"),
]


def _has_credentials() -> bool:
    return bool(os.environ.get("TGDRIVE_API_ID")) and bool(
        os.environ.get("TGDRIVE_API_HASH")
    )


@pytest.mark.asyncio
async def test_live_start() -> None:
    if not _has_credentials():
        pytest.skip("TGDRIVE_API_ID/TGDRIVE_API_HASH not set — no live run possible")

    from tgdrive.core.paths import require_profile_file
    from tgdrive.core.profile import Profile
    from tgdrive.driver import Driver
    from tgdrive.runtime import live_client_factory

    try:
        path = require_profile_file(PROFILE)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"profile {PROFILE!r} not available: {exc}")

    profile = Profile.load(PROFILE, path)
    if not profile.policy.allow_mutating:
        # A live /start sends one real message, which is acceptable; mutating
        # steps are not exercised here.
        pass

    driver = Driver(profile, client_factory=live_client_factory(profile))
    async with driver:
        reply = await driver.start(timeout=30.0)
        assert reply.no_reply is False, "the bot did not answer /start within 30s"
        assert reply.text, "the opening screen was empty"
