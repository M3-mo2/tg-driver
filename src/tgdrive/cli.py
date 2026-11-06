"""The ``tgdrive`` command-line interface.

Two surfaces over one core: this CLI (human/scriptable) and the
:class:`~tgdrive.driver.Driver` library. The CLI adds nothing behavioural — it
parses arguments, loads a profile, builds a driver and renders results — so the
two can never drift.

Every read command accepts ``--json``. Exit codes are stable so a shell test can
branch on them: ``0`` ok (incl. an in-place ``edited`` screen), ``2``
assertion/``no_change``, ``3`` refused by Telegram, ``4`` config/session problem.
"""

from __future__ import annotations

import argparse
import asyncio
import json as jsonlib
import sys
from datetime import datetime, timezone
from pathlib import Path

from tgdrive import __version__
from tgdrive.core.errors import (
    ConfigError,
    NoReply,
    Refused,
    SessionError,
    TelegramRefused,
    TgdriveError,
    exit_code_for,
)
from tgdrive.core.models import Message, Screen
from tgdrive.core.paths import (
    ensure_state_root,
    profile_path,
    profiles_dir,
    require_profile_file,
    transcript_path,
    transcripts_dir,
)
from tgdrive.core.profile import Profile
from tgdrive.core.redact import Redactor
from tgdrive.core.transcript import Transcript
from tgdrive.doctor import diagnose
from tgdrive.driver import Driver
from tgdrive.script import Script, ScriptRunner, render_screen


def _outcome_exit(outcome: str | None) -> int:
    """Map a screen-change outcome to a stable exit code."""

    return 2 if outcome == "no_change" else 0


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def _root(args) -> Path | None:
    return Path(args.home).expanduser() if getattr(args, "home", None) else None


def _load_profile(args) -> Profile:
    name = args.profile
    path = require_profile_file(name, _root(args))
    return Profile.load(name, path)


def _new_transcript(args, profile: Profile) -> Transcript:
    redactor = Redactor()
    if getattr(args, "no_transcript", False):
        return Transcript(path=None, redactor=redactor)
    name = getattr(args, "transcript", None)
    if not name:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        name = f"{profile.name}-{stamp}"
    return Transcript(path=transcript_path(name, _root(args)), redactor=redactor)


def _make_driver(args, profile: Profile, *, confirm=None) -> Driver:
    from tgdrive.runtime import live_client_factory

    transcript = _new_transcript(args, profile)
    if _is_fake(args):
        factory = _fake_factory()
    else:
        factory = live_client_factory(profile)
    return Driver(
        profile,
        client_factory=factory,
        recorder=transcript,
        confirm_mutating=confirm,
    )


def _is_fake(args) -> bool:
    return bool(getattr(args, "fake", False))


def _fake_factory():
    """A generic in-memory bot used by ``--fake``: echoes and opens a 1-button menu."""

    def factory(profile: Profile, _path):
        from tgdrive.core.models import UserInfo
        from tgdrive.mtproto.fake import FakeMTProtoClient, button

        def handler(trigger: str):
            if trigger == "/start":
                return (
                    "fake menu",
                    [button("Open", "open:1", index=0, row=0, col=0)],
                )
            if trigger == "cb:open:1":
                return ("fake opened", [button("Back", "back", index=0, row=0, col=0)])
            return (f"fake reply to {trigger}", [])

        peer = UserInfo(id=2000, username=profile.username, is_bot=True)
        client = FakeMTProtoClient(handler=handler, peer=peer)
        client.push("fake menu", [button("Open", "open:1", index=0, row=0, col=0)])
        return client

    return factory


def _emit(args, payload: dict, human_lines: list[str]) -> None:
    if getattr(args, "json", False):
        print(jsonlib.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for line in human_lines:
            print(line)


def _render_message(msg: Message | None, *, verbose: bool = False) -> list[str]:
    if msg is None:
        return ["(no message)"]
    head = f"[{msg.id}] {msg.text}"
    if msg.edit_date:
        head += f" (edited {msg.edit_date.isoformat()})"
    lines = [head]
    for b in msg.buttons:
        kind = b.kind
        extra = f" data={b.data!r}" if b.data is not None else ""
        if b.url:
            extra = f" url={b.url}"
        lines.append(f"    ({b.index}) {b.label} [{kind}]{extra}")
    return lines


def _render_reply(reply) -> list[str]:
    """Render an action outcome honestly: the screen, its buttons, the verdict."""

    outcome = reply.outcome or ("no_change" if reply.no_reply else "new_message")
    screen = reply.after
    if screen is None:
        return [f"{outcome}: no screen received"]
    lines = [f"{outcome}:"]
    lines.extend(_render_message(screen.message))
    return lines


def _render_screen(screen: Screen | None) -> list[str]:
    if screen is None:
        return ["(no screen)"]
    return _render_message(screen.message)


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #

def cmd_login(args) -> int:
    import os

    from tgdrive.login import login

    profile = _load_profile(args)
    path = require_session_target(args, profile)
    phone = args.phone
    login(path, env=dict(os.environ), phone=phone)
    print(f"✓ session written to {path} for {profile.peer}")
    return 0


def require_session_target(args, profile: Profile) -> Path:
    from tgdrive.core.paths import session_path

    return session_path(profile.name, _root(args))


async def _whoami(args) -> int:
    profile = _load_profile(args)
    driver = _make_driver(args, profile)
    async with driver:
        me = driver.me
        _emit(
            args,
            {"profile": profile.name, "target": profile.peer, "me": me.to_dict() if me else None},
            [f"profile: {profile.name}", f"target:  {profile.peer}",
             f"me:      id={me.id} username={me.username}"] if me else ["me: ?"],
        )
    return 0


async def _send(args) -> int:
    profile = _load_profile(args)
    driver = _make_driver(args, profile)
    async with driver:
        reply = await driver.send(args.text, timeout=args.timeout)
        _emit(args, reply.to_dict(), _render_reply(reply))
        return _outcome_exit(reply.outcome)


async def _start(args) -> int:
    args.text = "/start"
    return await _send(args)


async def _read(args) -> int:
    profile = _load_profile(args)
    driver = _make_driver(args, profile)
    async with driver:
        await driver.refresh()
        since = args.since
        if since is not None and since != "action":
            try:
                since = datetime.fromisoformat(since)
            except ValueError:
                raise ConfigError(
                    f"--since expects 'action' or an ISO-8601 timestamp, got {args.since!r}"
                )
            if since.tzinfo is None:
                since = since.replace(tzinfo=timezone.utc)
        msgs = driver.read_messages(last=args.last, since=since, min_id=args.min_id)
        payload = {
            "profile": profile.name,
            "floor": driver.floor.isoformat(),
            "messages": [m.to_dict() for m in msgs],
        }
        lines: list[str] = []
        for m in msgs:
            lines.extend(_render_message(m))
        _emit(args, payload, lines or ["(no messages)"])
    return 0


async def _screen(args) -> int:
    profile = _load_profile(args)
    driver = _make_driver(args, profile)
    async with driver:
        await driver.refresh()
        screen = driver.screen()
        payload = {
            "profile": profile.name,
            "screen": screen.to_dict() if screen else None,
        }
        if args.json:
            print(jsonlib.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(render_screen(screen) if screen else "(no screen)")
    return 0 if screen is not None else 2


async def _buttons(args) -> int:
    profile = _load_profile(args)
    driver = _make_driver(args, profile)
    async with driver:
        await driver.refresh()
        buttons = driver.buttons()
        payload = {"profile": profile.name, "buttons": [b.to_dict() for b in buttons]}
        lines = [f"({b.index}) {b.label} [{b.kind}]" for b in buttons] or ["(no buttons)"]
        _emit(args, payload, lines)
    return 0


async def _tap(args) -> int:
    profile = _load_profile(args)
    confirm = _confirmer(args) if args.mutating else None
    driver = _make_driver(args, profile, confirm=confirm)
    async with driver:
        await driver.refresh()
        reply = await driver.tap(
            index=args.index, label=args.label, mutating=args.mutating, timeout=args.timeout
        )
        _emit(args, reply.to_dict(), _render_reply(reply))
        return _outcome_exit(reply.outcome)


async def _wait(args) -> int:
    from tgdrive.core.errors import NoChange

    profile = _load_profile(args)
    driver = _make_driver(args, profile)
    async with driver:
        if args.match is None and args.regex is None:
            try:
                screen = await driver.wait_changed(
                    contains=args.contains,
                    has_button=args.has_button,
                    no_button=args.no_button,
                    button_count=args.button_count,
                    buttons_at_least=args.buttons_at_least,
                    timeout=args.timeout,
                )
            except NoChange as exc:
                _emit(args, {"profile": profile.name, "no_change": True},
                      [f"no_change: {exc}"])
                return 2
            payload = {"profile": profile.name, "outcome": "changed",
                       "screen": screen.to_dict()}
            _emit(args, payload, _render_screen(screen))
            return 0
        msg = await driver.wait_for(
            lambda m: (args.match is None or args.match in m.text)
            and (args.regex is None or _regex_search(args.regex, m.text)),
            timeout=args.timeout,
        )
        _emit(args, {"profile": profile.name, "message": msg.to_dict()}, _render_message(msg))
    return 0


def _regex_search(pattern: str, text: str) -> bool:
    import re

    return re.search(pattern, text) is not None


async def _script(args) -> int:
    profile = _load_profile(args)
    script = Script.load(Path(args.file))
    confirm = _confirmer(args) if args.yes else None
    driver = _make_driver(args, profile, confirm=confirm)
    async with driver:
        runner = ScriptRunner(driver)
        try:
            results = await runner.run(script)
        except Refused as exc:
            if getattr(args, "json", False):
                print(jsonlib.dumps(
                    {"ok": False, "error": str(exc),
                     "results": [r.to_dict() for r in runner.results]},
                    ensure_ascii=False, indent=2,
                ))
            else:
                for r in runner.results:
                    mark = "✓" if r.ok else "✗"
                    print(f"  {mark} L{r.line_no} {r.step}: {r.detail}")
                print(f"script failed: {exc}")
            return 2
        if getattr(args, "json", False):
            print(jsonlib.dumps(
                {"ok": True, "results": [r.to_dict() for r in results]},
                ensure_ascii=False, indent=2,
            ))
        else:
            for r in results:
                print(f"  ✓ L{r.line_no} {r.step}: {r.detail}")
            print(f"script passed ({len(results)} steps)")
    return 0


async def _replay(args) -> int:
    path = Path(args.file)
    if not path.is_file():
        raise ConfigError(f"transcript not found: {path}")
    transcript = Transcript.load(path)
    msgs = transcript.messages()
    _emit(
        args,
        {"file": str(path), "count": len(msgs), "messages": [m.to_dict() for m in msgs]},
        [f"replayed {len(msgs)} message(s) from {path}"]
        + [f"[{m.id}] {m.text}" for m in msgs],
    )
    return 0


def _confirmer(args):
    if getattr(args, "yes", False):
        return lambda what: True
    if not sys.stdin.isatty():
        raise ConfigError(
            "mutating step needs confirmation; pass --yes for non-interactive use"
        )

    def confirm(what: str) -> bool:
        answer = input(f"apply mutating step ({what})? [y/N] ").strip().lower()
        return answer in {"y", "yes"}

    return confirm


def cmd_doctor(args) -> int:
    if getattr(args, "probe_edits", False):
        probe_edits = True
    elif getattr(args, "no_probe_edits", False):
        probe_edits = False
    else:
        probe_edits = not args.no_network
    report = diagnose(
        args.profile,
        root=_root(args),
        check_endpoints=not args.no_network,
        check_edit_in_place=probe_edits,
    )
    if args.json:
        print(jsonlib.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"doctor: profile {args.profile}")
        for c in report.checks:
            print(f"  [{c.status:4}] {c.name}: {c.detail}")
        print("  RESULT:", "ready" if report.ok else "NOT READY")
    return 0 if report.ok else 4


def cmd_profiles(args) -> int:
    if args.profiles_action == "list":
        root = _root(args)
        directory = profiles_dir(root)
        files = sorted(directory.glob("*.yaml")) if directory.is_dir() else []
        if args.json:
            print(jsonlib.dumps({"dir": str(directory), "profiles": [f.stem for f in files]}))
        else:
            print(f"profiles dir: {directory}")
            for f in files:
                print(f"  {f.stem}  ({f})")
            if not files:
                print("  (none — see docs/PROFILES.md)")
        return 0
    if args.profiles_action == "show":
        profile = _load_profile(args)
        payload = profile.to_example_dict()
        if args.json:
            print(jsonlib.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"profile: {profile.name}")
            print(f"  file:              {profile.path}")
            print(f"  username:          {profile.peer}")
            print(f"  display_name:      {profile.display_name}")
            print(f"  operator_user_id:  {profile.operator_user_id}")
            print(f"  policy:            {jsonlib.dumps(payload['policy'])}")
        return 0
    raise ConfigError("profiles: choose 'list' or 'show'")


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tgdrive",
        description="Drive any Telegram bot as a real user over MTProto.",
    )
    parser.add_argument("--version", action="version", version=f"tgdrive {__version__}")
    parser.add_argument(
        "--home", metavar="DIR", default=None,
        help="state root override (default: $TGDRIVE_HOME or ~/.hermes/tgdriver)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, help_text):
        p = sub.add_parser(name, help=help_text)
        return p

    def common(p, *, live=True):
        p.add_argument("--profile", "-p", required=False, help="profile name")
        p.add_argument("--json", action="store_true", help="machine-readable output")
        p.add_argument("--transcript", default=None, help="transcript base name (JSONL)")
        p.add_argument("--no-transcript", action="store_true", help="do not write a transcript")
        if live:
            p.add_argument(
                "--fake", action="store_true",
                help="use an in-memory fake transport (no network, no credentials)",
            )

    p_login = add("login", "one-time interactive login; writes the session")
    p_login.add_argument("--profile", "-p", required=True)
    p_login.add_argument("--phone", default=None, help="phone in international format")

    p_who = add("whoami", "verify the session still works")
    common(p_who)

    p_prof = add("profiles", "list or show profiles")
    p_prof.add_argument("profiles_action", choices=["list", "show"])
    p_prof.add_argument("profile", nargs="?", default=None)
    p_prof.add_argument("--json", action="store_true")

    p_send = add("send", "send a text message to the bot")
    common(p_send)
    p_send.add_argument("text")
    p_send.add_argument("--timeout", type=float, default=None)

    p_start = add("start", "send /start")
    common(p_start)
    p_start.add_argument("--timeout", type=float, default=None)

    p_read = add("read", "read messages since the session started (floored)")
    common(p_read)
    p_read.add_argument("--last", type=int, default=None, help="limit to the last N")
    p_read.add_argument(
        "--since", default=None,
        help="'action' for since the last send/tap, or an ISO-8601 timestamp",
    )
    p_read.add_argument("--min-id", type=int, default=None, help="only ids greater than this")

    p_screen = add("screen", "print the current screen (text and buttons)")
    common(p_screen)

    p_btn = add("buttons", "list the buttons on the current screen")
    common(p_btn)

    p_tap = add("tap", "press an inline button")
    common(p_tap)
    p_tap.add_argument("index", nargs="?", type=int, default=None)
    p_tap.add_argument("--label", default=None)
    p_tap.add_argument("--mutating", action="store_true", help="this step may create state")
    p_tap.add_argument("--yes", action="store_true", help="skip the confirmation gate")
    p_tap.add_argument("--timeout", type=float, default=None)

    p_wait = add("wait", "wait until the screen changes (or a message matches)")
    common(p_wait)
    p_wait.add_argument("--match", default=None, help="legacy: wait for a matching new message")
    p_wait.add_argument("--regex", default=None)
    p_wait.add_argument("--changed", action="store_true", help="wait for any screen change")
    p_wait.add_argument("--contains", default=None)
    p_wait.add_argument("--has-button", default=None)
    p_wait.add_argument("--no-button", default=None)
    p_wait.add_argument("--button-count", type=int, default=None)
    p_wait.add_argument("--buttons-at-least", type=int, default=None)
    p_wait.add_argument("--timeout", type=float, default=30.0)

    p_script = add("script", "run a .tgscript file")
    p_script.add_argument("script_action", choices=["run"])
    p_script.add_argument("file")
    common(p_script)
    p_script.add_argument("--yes", action="store_true", help="auto-approve mutating steps")

    p_replay = add("replay", "replay/print a transcript")
    p_replay.add_argument("file")
    p_replay.add_argument("--json", action="store_true")

    p_doc = add("doctor", "check session, credentials, profile, endpoints")
    p_doc.add_argument("--profile", "-p", required=True)
    p_doc.add_argument("--json", action="store_true")
    p_doc.add_argument("--no-network", action="store_true", help="skip the endpoint check")
    p_doc.add_argument(
        "--probe-edits", action="store_true",
        help="also tap once to detect whether the bot edits in place",
    )
    p_doc.add_argument(
        "--no-probe-edits", action="store_true",
        help="skip the edit-in-place probe even when network is available",
    )

    return parser


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #

_ASYNC = {
    "whoami": _whoami,
    "send": _send,
    "start": _start,
    "read": _read,
    "screen": _screen,
    "buttons": _buttons,
    "tap": _tap,
    "wait": _wait,
    "script": _script,
    "replay": _replay,
}

_SYNC = {
    "login": cmd_login,
    "doctor": cmd_doctor,
    "profiles": cmd_profiles,
}


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command in _SYNC:
            return _SYNC[args.command](args)
        handler = _ASYNC[args.command]
        return asyncio.run(handler(args))
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130
    except TgdriveError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exit_code_for(exc)
    except Exception as exc:  # noqa: BLE001 - last-resort, reported honestly
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def _entry() -> None:  # console_scripts shim
    raise SystemExit(main())


if __name__ == "__main__":  # pragma: no cover
    _entry()
