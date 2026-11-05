"""The example bot (in-memory fake) used to produce the worked example.

This file is *not* part of the ``tgdrive`` package — it is an example of what a
bot-under-test looks like to the driver. It uses the shipping
:class:`~tgdrive.mtproto.fake.FakeMTProtoClient`, so the example runs with no
network and produces the committed transcript deterministically.

Run it::

    python examples/run_example.py

It prints the transcript path and the step results.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from tgdrive.core.profile import Policy, Profile
from tgdrive.core.models import UserInfo
from tgdrive.core.transcript import Transcript
from tgdrive.driver import Driver
from tgdrive.mtproto.fake import FakeMTProtoClient, button
from tgdrive.script import Script, ScriptRunner

HERE = Path(__file__).resolve().parent


def demo_handler(trigger: str):
    if trigger in {"/start", "menu", "cb:back"}:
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
    return (f"echo: {trigger}", [])


def build_driver(transcript_path: Path) -> Driver:
    profile = Profile(
        name="demo",
        username="demo_bot",
        display_name="Demo bot",
        policy=Policy(min_send_interval_s=0.0, default_timeout_s=1.0),
    )
    transcript = Transcript(path=transcript_path)
    client = FakeMTProtoClient(
        handler=demo_handler,
        peer=UserInfo(id=2000, username="demo_bot", is_bot=True),
    )
    return Driver(profile, client=client, transcript=transcript)


async def main() -> int:
    script = Script.load(HERE / "demo.tgscript")
    transcript_path = HERE / "demo.transcript.jsonl"
    if transcript_path.exists():
        transcript_path.unlink()
    driver = build_driver(transcript_path)
    async with driver:
        runner = ScriptRunner(driver)
        results = await runner.run(script)
    for r in results:
        print(f"  {'✓' if r.ok else '✗'} L{r.line_no} {r.step}: {r.detail}")
    print(f"transcript: {transcript_path}")
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
