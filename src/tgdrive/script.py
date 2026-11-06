"""The ``.tgscript`` DSL: an end-to-end test expressed as *data*, not code.

A script is a line-oriented list of steps. Parsing is strict: an unknown step or
a bad arity is a :class:`~tgdrive.core.errors.ScriptError` — a **failing** script,
never a silent skip. That is what lets a reviewer read a test as a diff.

Grammar (one step per line; ``#`` starts a comment; blank lines ignored)::

    send  <text>                      # text may be quoted or taken verbatim
    tap   --index N | --label "…" [--mutating]
    expect --contains "…" | --not-contains "…"
           | --buttons N | --button-count N | --buttons-at-least N
           | --has-button "…" | --no-button "…"
    capture --as <name>
    screen                            # print the current screen, buttons and all
    wait  [--changed] [--contains "…"] [--has-button "…"] [--no-button "…"]
          [--button-count N] [--buttons-at-least N]
          [--match "…"] [--regex "…"] [--timeout N]
    sleep <seconds>

The parser is pure (no I/O, no driver) so it can be unit-tested on strings. The
runner is the only place that touches a :class:`~tgdrive.driver.Driver`.
"""

from __future__ import annotations

import asyncio
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tgdrive.core.errors import NoChange, NoReply, Refused, ScriptError, TelegramRefused

KNOWN_STEPS = {"send", "tap", "expect", "capture", "screen", "wait", "sleep"}


@dataclass(slots=True)
class Step:
    kind: str
    args: dict[str, Any] = field(default_factory=dict)
    raw: str = ""
    line_no: int = 0


@dataclass(slots=True)
class StepResult:
    line_no: int
    step: str
    ok: bool
    detail: str = ""
    no_reply: bool = False
    outcome: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "line": self.line_no,
            "step": self.step,
            "ok": self.ok,
            "detail": self.detail,
            "no_reply": self.no_reply,
            "outcome": self.outcome,
        }


# --------------------------------------------------------------------------- #
# Parsing
# --------------------------------------------------------------------------- #

def _tokenize(value: str, *, line_no: int) -> list[str]:
    try:
        return shlex.split(value, comments=True)
    except ValueError as exc:
        raise ScriptError(f"line {line_no}: bad quoting: {exc}") from exc


def _rest_after_verb(line: str) -> str:
    """Everything after the first whitespace run, with one quote pair stripped."""

    stripped = line.strip()
    parts = stripped.split(None, 1)
    if len(parts) == 1:
        return ""
    arg = parts[1].strip()
    if len(arg) >= 2 and arg[0] == arg[-1] and arg[0] in {'"', "'"}:
        arg = arg[1:-1]
    return arg


def _parse_flags(tokens: list[str], *, line_no: int, allowed: set[str]) -> dict[str, Any]:
    """Parse ``--flag value`` pairs; a bare boolean flag gets ``True``."""

    out: dict[str, Any] = {}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("--"):
            raise ScriptError(f"line {line_no}: unexpected token {tok!r}")
        name = tok[2:]
        if name not in allowed:
            raise ScriptError(
                f"line {line_no}: unknown flag --{name} "
                f"(allowed: {', '.join(sorted(allowed))})"
            )
        if i + 1 < len(tokens) and not tokens[i + 1].startswith("--"):
            out[name] = tokens[i + 1]
            i += 2
        else:
            out[name] = True
            i += 1
    return out


def _require_int(value: Any, *, line_no: int, flag: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ScriptError(f"line {line_no}: --{flag} expects an integer, got {value!r}") from exc


def parse_step(raw_line: str, line_no: int) -> Step | None:
    """Parse one line into a :class:`Step`, or ``None`` for blank/comment."""

    line = raw_line.rstrip("\n")
    stripped = line.strip()
    if not stripped or stripped.startswith("#"):
        return None

    verb = stripped.split(None, 1)[0]
    if verb not in KNOWN_STEPS:
        raise ScriptError(
            f"line {line_no}: unknown step {verb!r} "
            f"(known: {', '.join(sorted(KNOWN_STEPS))})"
        )

    if verb == "send":
        text = _rest_after_verb(line)
        if not text:
            raise ScriptError(f"line {line_no}: 'send' needs text")
        return Step(kind="send", args={"text": text}, raw=stripped, line_no=line_no)

    if verb == "sleep":
        rest = _rest_after_verb(line)
        if not rest:
            raise ScriptError(f"line {line_no}: 'sleep' needs a duration in seconds")
        try:
            secs = float(rest)
        except ValueError as exc:
            raise ScriptError(f"line {line_no}: 'sleep' expects a number, got {rest!r}") from exc
        return Step(kind="sleep", args={"seconds": secs}, raw=stripped, line_no=line_no)

    tokens = _tokenize(_rest_after_verb(line), line_no=line_no)

    if verb == "tap":
        flags = _parse_flags(tokens, line_no=line_no, allowed={"index", "label", "mutating"})
        if ("index" in flags) == ("label" in flags):
            raise ScriptError(f"line {line_no}: 'tap' needs exactly one of --index or --label")
        if "index" in flags:
            flags["index"] = _require_int(flags["index"], line_no=line_no, flag="index")
        flags["mutating"] = bool(flags.get("mutating", False))
        return Step(kind="tap", args=flags, raw=stripped, line_no=line_no)

    if verb == "expect":
        flags = _parse_flags(
            tokens,
            line_no=line_no,
            allowed={
                "contains",
                "not-contains",
                "buttons",
                "button-count",
                "buttons-at-least",
                "has-button",
                "no-button",
            },
        )
        if len(flags) != 1:
            raise ScriptError(
                f"line {line_no}: 'expect' needs exactly one assertion (one of "
                "--contains, --not-contains, --buttons, --button-count, "
                "--buttons-at-least, --has-button, --no-button)"
            )
        for flag in ("buttons", "button-count", "buttons-at-least"):
            if flag in flags:
                flags[flag] = _require_int(flags[flag], line_no=line_no, flag=flag)
        for flag in ("contains", "not-contains", "has-button", "no-button"):
            if flag in flags and not isinstance(flags[flag], str):
                raise ScriptError(f"line {line_no}: --{flag} expects a value")
        return Step(kind="expect", args=flags, raw=stripped, line_no=line_no)

    if verb == "screen":
        if _rest_after_verb(line):
            raise ScriptError(f"line {line_no}: 'screen' takes no arguments")
        return Step(kind="screen", args={}, raw=stripped, line_no=line_no)

    if verb == "capture":
        flags = _parse_flags(tokens, line_no=line_no, allowed={"as"})
        if "as" not in flags or not isinstance(flags["as"], str):
            raise ScriptError(f"line {line_no}: 'capture' needs --as <name>")
        return Step(kind="capture", args=flags, raw=stripped, line_no=line_no)

    if verb == "wait":
        flags = _parse_flags(
            tokens,
            line_no=line_no,
            allowed={
                "changed",
                "contains",
                "has-button",
                "no-button",
                "button-count",
                "buttons-at-least",
                "match",
                "regex",
                "timeout",
            },
        )
        if "timeout" in flags:
            try:
                flags["timeout"] = float(flags["timeout"])
            except (TypeError, ValueError) as exc:
                raise ScriptError(f"line {line_no}: --timeout expects a number") from exc
        if "regex" in flags:
            if not isinstance(flags["regex"], str):
                raise ScriptError(f"line {line_no}: --regex expects a value")
            try:
                re.compile(flags["regex"])
            except re.error as exc:
                raise ScriptError(f"line {line_no}: --regex is invalid: {exc}") from exc
        for flag in ("button-count", "buttons-at-least"):
            if flag in flags:
                flags[flag] = _require_int(flags[flag], line_no=line_no, flag=flag)
        for flag in ("contains", "has-button", "no-button"):
            if flag in flags and not isinstance(flags[flag], str):
                raise ScriptError(f"line {line_no}: --{flag} expects a value")
        # A legacy text wait (--match/--regex) scans for a new message; anything
        # else — including a bare `wait` — is the screen-change primitive.
        if "match" not in flags and "regex" not in flags:
            flags.setdefault("changed", True)
        return Step(kind="wait", args=flags, raw=stripped, line_no=line_no)

    raise ScriptError(f"line {line_no}: unhandled step {verb!r}")  # pragma: no cover


@dataclass(slots=True)
class Script:
    path: Path | None
    steps: list[Step]

    @classmethod
    def parse(cls, text: str, path: Path | None = None) -> "Script":
        steps: list[Step] = []
        for n, line in enumerate(text.splitlines(), start=1):
            step = parse_step(line, n)
            if step is not None:
                steps.append(step)
        return cls(path=path, steps=steps)

    @classmethod
    def load(cls, path: Path) -> "Script":
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise ScriptError(f"cannot read script {path}: {exc}") from exc
        return cls.parse(text, path=path)


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #

class ScriptRunner:
    """Execute a parsed :class:`Script` against a driver, step by step."""

    def __init__(self, driver, *, stop_on_failure: bool = True) -> None:
        self.driver = driver
        self.stop_on_failure = stop_on_failure
        self.results: list[StepResult] = []
        self._last_outcome: str | None = None

    async def run(self, script: Script) -> list[StepResult]:
        self.driver.recorder.event("script-start", path=str(script.path) if script.path else None)
        for step in script.steps:
            self._last_outcome = None
            result = await self._run_step(step)
            result.outcome = self._last_outcome or result.outcome
            self.results.append(result)
            self.driver.recorder.result({"action": "script-step", **result.to_dict()})
            if not result.ok and self.stop_on_failure:
                raise _failure_for(step, result)
        self.driver.recorder.event("script-done", steps=len(self.results))
        return self.results

    async def _run_step(self, step: Step) -> StepResult:
        handler = getattr(self, f"_step_{step.kind}", None)
        if handler is None:  # pragma: no cover - parser prevents this
            raise ScriptError(f"line {step.line_no}: no handler for {step.kind!r}")
        try:
            detail = await handler(step)
        except NoChange as exc:
            return StepResult(step.line_no, step.kind, ok=False, detail=str(exc),
                              no_reply=True, outcome="no_change")
        except NoReply as exc:
            return StepResult(step.line_no, step.kind, ok=False, detail=str(exc),
                              no_reply=True, outcome="no_change")
        except TelegramRefused as exc:
            return StepResult(step.line_no, step.kind, ok=False, detail=str(exc),
                              outcome="refused")
        except Refused as exc:
            return StepResult(step.line_no, step.kind, ok=False, detail=str(exc))
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            return StepResult(step.line_no, step.kind, ok=False, detail=f"{type(exc).__name__}: {exc}")
        return StepResult(step.line_no, step.kind, ok=True, detail=detail or "")

    async def _step_send(self, step: Step) -> str:
        reply = await self.driver.send(step.args["text"])
        if reply.outcome == "no_change":
            raise NoChange("send produced no screen change within the timeout")
        self._last_outcome = reply.outcome
        return f"screen {reply.outcome} ({len(reply.messages)} message(s))"

    async def _step_tap(self, step: Step) -> str:
        reply = await self.driver.tap(
            index=step.args.get("index"),
            label=step.args.get("label"),
            mutating=step.args.get("mutating", False),
        )
        if reply.outcome == "no_change":
            raise NoChange("tap produced no screen change within the timeout")
        self._last_outcome = reply.outcome
        return f"tap {reply.outcome}"

    async def _step_expect(self, step: Step) -> str:
        screen = self.driver.screen()
        if screen is None:
            raise Refused("expect: no screen received yet")
        args = step.args
        if "contains" in args:
            if args["contains"] not in screen.text:
                raise Refused(f"expected text to contain {args['contains']!r}")
            return f"contains {args['contains']!r}"
        if "not-contains" in args:
            if args["not-contains"] in screen.text:
                raise Refused(f"expected text NOT to contain {args['not-contains']!r}")
            return f"not-contains {args['not-contains']!r}"
        if "buttons" in args:
            if len(screen.buttons) != args["buttons"]:
                raise Refused(
                    f"expected exactly {args['buttons']} button(s), got {len(screen.buttons)}"
                )
            return f"{args['buttons']} button(s)"
        if "button-count" in args:
            if len(screen.buttons) != args["button-count"]:
                raise Refused(
                    f"expected exactly {args['button-count']} button(s), "
                    f"got {len(screen.buttons)}"
                )
            return f"button-count {args['button-count']}"
        if "buttons-at-least" in args:
            if len(screen.buttons) < args["buttons-at-least"]:
                raise Refused(
                    f"expected at least {args['buttons-at-least']} button(s), "
                    f"got {len(screen.buttons)}"
                )
            return f">= {args['buttons-at-least']} button(s)"
        if "has-button" in args:
            if not screen.has_button(args["has-button"]):
                labels = ", ".join(repr(b.label) for b in screen.buttons)
                raise Refused(
                    f"expected a button labelled {args['has-button']!r}; found [{labels}]"
                )
            return f"has-button {args['has-button']!r}"
        if "no-button" in args:
            if screen.has_button(args["no-button"]):
                raise Refused(f"expected no button labelled {args['no-button']!r}")
            return f"no-button {args['no-button']!r}"
        raise ScriptError("unreachable: expect with no assertion")  # pragma: no cover

    async def _step_capture(self, step: Step) -> str:
        self.driver.capture(step.args["as"])
        return f"captured as {step.args['as']}"

    async def _step_screen(self, step: Step) -> str:
        screen = self.driver.screen()
        if screen is None:
            raise Refused("screen: nothing has been received yet")
        return render_screen(screen)

    async def _step_wait(self, step: Step) -> str:
        args = step.args
        if args.get("changed"):
            screen = await self.driver.wait_changed(
                contains=args.get("contains"),
                has_button=args.get("has-button"),
                no_button=args.get("no-button"),
                button_count=args.get("button-count"),
                buttons_at_least=args.get("buttons-at-least"),
                timeout=args.get("timeout"),
            )
            return f"screen changed ({screen.id}, {len(screen.buttons)} button(s))"
        msg = await self.driver.wait_text(
            contains=args.get("match"),
            regex=args.get("regex"),
            timeout=args.get("timeout"),
        )
        return f"matched message {msg.id}"

    async def _step_sleep(self, step: Step) -> str:
        await asyncio.sleep(step.args["seconds"])
        return f"slept {step.args['seconds']}s"


def render_screen(screen) -> str:
    """A one-line-then-buttons rendering that always shows the button set.

    This exists because a bot may convey its entire screen through buttons with
    no text at all — the buttons must be visible even when ``text`` is empty.
    """

    head = f"[{screen.id}] {screen.text}"
    if screen.edit_date:
        head += f" (edited {screen.edit_date.isoformat()})"
    lines = [head]
    for b in screen.buttons:
        extra = ""
        if b.data is not None:
            extra = f" data={b.data!r}"
        elif b.url:
            extra = f" url={b.url}"
        lines.append(f"    ({b.index}) {b.label} [{b.kind}]{extra}")
    if not screen.buttons:
        lines.append("    (no buttons)")
    return "\n".join(lines)


def _failure_for(step: Step, result: StepResult) -> Refused:
    return Refused(f"script failed at line {step.line_no} ({step.kind}): {result.detail}")
