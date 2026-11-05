"""Unit tests for the .tgscript parser and runner — no network."""

from __future__ import annotations

import pytest

from tgdrive.core.errors import ScriptError
from tgdrive.driver import Driver
from tgdrive.mtproto.fake import FakeMTProtoClient
from tgdrive.script import Script, ScriptRunner

from ..conftest import FakeBot, make_profile


def _fast_policy():
    from tgdrive.core.profile import Policy

    return Policy(min_send_interval_s=0.0, max_sends_per_run=50, default_timeout_s=0.5)


# -- parser -------------------------------------------------------------------

def test_parse_ignores_comments_and_blanks() -> None:
    s = Script.parse("# hi\n\n  # indented comment\nsend hello\n")
    assert len(s.steps) == 1
    assert s.steps[0].kind == "send"
    assert s.steps[0].args["text"] == "hello"


def test_parse_quoted_send_keeps_spaces() -> None:
    s = Script.parse('send "hello there world"\n')
    assert s.steps[0].args["text"] == "hello there world"


def test_parse_tap_index() -> None:
    s = Script.parse("tap --index 3\n")
    assert s.steps[0].args == {"index": 3, "mutating": False}


def test_parse_tap_label_and_mutating() -> None:
    s = Script.parse('tap --label "⬅️ Back" --mutating\n')
    assert s.steps[0].args["label"] == "⬅️ Back"
    assert s.steps[0].args["mutating"] is True


def test_tap_needs_exactly_one_selector() -> None:
    with pytest.raises(ScriptError, match="exactly one"):
        Script.parse("tap --index 1 --label X\n")
    with pytest.raises(ScriptError, match="exactly one"):
        Script.parse("tap\n")


def test_expect_needs_exactly_one_assertion() -> None:
    with pytest.raises(ScriptError, match="exactly one assertion"):
        Script.parse('expect --contains a --buttons 2\n')
    with pytest.raises(ScriptError, match="exactly one assertion"):
        Script.parse("expect\n")


def test_unknown_step_fails() -> None:
    with pytest.raises(ScriptError, match="unknown step"):
        Script.parse("frobnicate now\n")


def test_unknown_flag_fails() -> None:
    with pytest.raises(ScriptError, match="unknown flag"):
        Script.parse("tap --index 1 --colour red\n")


def test_bad_arity_fails() -> None:
    with pytest.raises(ScriptError, match="needs text"):
        Script.parse("send\n")
    with pytest.raises(ScriptError, match="needs a duration"):
        Script.parse("sleep\n")
    with pytest.raises(ScriptError, match="integer"):
        Script.parse("tap --index banana\n")


def test_capture_needs_as() -> None:
    with pytest.raises(ScriptError, match="--as"):
        Script.parse("capture\n")


def test_wait_defaults_to_waiting_for_change() -> None:
    # Contract changed: `wait` no longer requires --match/--regex. A bare `wait`
    # (and `wait --timeout 5`) now waits for the *screen to change*, which is the
    # primitive an edit-in-place bot needs. The old test asserted the opposite.
    step = Script.parse("wait --timeout 5\n").steps[0]
    assert step.kind == "wait"
    assert step.args.get("changed") is True

    bare = Script.parse("wait\n").steps[0]
    assert bare.args.get("changed") is True


def test_wait_regex_still_validates() -> None:
    # A text wait is still available: a well-formed --regex parses and does NOT
    # get the `changed` default (so it keeps scanning new messages).
    step = Script.parse('wait --regex "ready"\n').steps[0]
    assert step.args["regex"] == "ready"
    assert "changed" not in step.args


def test_bad_regex_fails() -> None:
    with pytest.raises(ScriptError, match="--regex is invalid"):
        Script.parse('wait --regex "([unclosed"\n')


def test_line_numbers_are_reported() -> None:
    with pytest.raises(ScriptError, match="line 3"):
        Script.parse("send a\n\nfrobnicate\n")


# -- runner -------------------------------------------------------------------

async def _run(text: str, client: FakeMTProtoClient):
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    script = Script.parse(text)
    async with driver:
        runner = ScriptRunner(driver)
        results = await runner.run(script)
    return driver, runner, results


@pytest.mark.asyncio
async def test_script_happy_path() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    text = """
send /start
expect --contains "Welcome"
expect --buttons 2
tap --label "📦 Workspaces"
expect --contains "demo"
expect --buttons-at-least 1
capture --as after_workspace
"""
    driver, runner, results = await _run(text, client)
    assert all(r.ok for r in results)
    assert [r.step for r in results] == [
        "send", "expect", "expect", "tap", "expect", "expect", "capture",
    ]
    captures = [r for r in driver.recorder.records if r["kind"] == "capture"]
    assert captures[0]["name"] == "after_workspace"


@pytest.mark.asyncio
async def test_script_failing_expect_raises_and_stops() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    text = 'send /start\nexpect --contains "this is not there"\n'
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        runner = ScriptRunner(driver)
        with pytest.raises(Exception, match="script failed at line 2"):
            await runner.run(Script.parse(text))
    assert runner.results[-1].ok is False


@pytest.mark.asyncio
async def test_script_no_reply_is_a_failure() -> None:
    client = FakeMTProtoClient(handler=lambda _t: None)
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        runner = ScriptRunner(driver)
        with pytest.raises(Exception, match="no reply|script failed"):
            await runner.run(Script.parse("send /start\n"))
    assert runner.results[-1].no_reply is True


@pytest.mark.asyncio
async def test_script_mutating_step_needs_policy() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    text = 'send /start\ntap --index 0 --mutating\n'
    driver = Driver(make_profile(policy=_fast_policy()), client=client)
    async with driver:
        runner = ScriptRunner(driver)
        with pytest.raises(Exception, match="allow_mutating=false"):
            await runner.run(Script.parse(text))


@pytest.mark.asyncio
async def test_script_has_button_assertion() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    await _run(
        'send /start\nexpect --has-button "📦 Workspaces"\n',
        client,
    )


@pytest.mark.asyncio
async def test_script_not_contains_assertion() -> None:
    client = FakeMTProtoClient(handler=FakeBot().handle)
    await _run('send /start\nexpect --not-contains "ERROR"\n', client)
