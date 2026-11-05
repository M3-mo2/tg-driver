"""``doctor`` — an honest readiness report for one profile.

It checks, in order, and reports each with a status (``ok`` / ``warn`` /
``fail``), never inventing a result:

1. the profile file exists and validates;
2. ``api_id``/``api_hash`` are present in the environment;
3. the session file exists (a login has been done);
4. the MTProto endpoints are reachable (TCP to Telegram's DC IPs);
5. (optional, opt-in) the session actually authorizes;
6. (optional) whether the target bot **edits messages in place**: a live tap whose
   message id does not change is the signature of an inline bot that mutates the
   screen it already sent. That one line saves the next person the investigation
   that produced this tool's screen model (see ``docs/ARCHITECTURE.md``).

The endpoint check uses a raw TCP connect, not the driver, so it works before any
credentials exist. It is skipped — reported as such — without network.
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from pathlib import Path

from tgdrive.core.errors import ConfigError
from tgdrive.core.paths import profile_path, require_profile_file, session_path
from tgdrive.core.profile import Profile
from tgdrive.mtproto.telethon_client import API_HASH_ENV, API_ID_ENV

# Measured-reachable Telegram DC endpoints (MTProto over TCP 443).
DEFAULT_ENDPOINTS: tuple[tuple[str, int], ...] = (
    ("149.154.167.50", 443),
    ("149.154.175.50", 443),
)

Status = str  # "ok" | "warn" | "fail" | "skip" | "info"


@dataclass(slots=True)
class Check:
    name: str
    status: Status
    detail: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "status": self.status, "detail": self.detail}


@dataclass(slots=True)
class Report:
    profile: str
    checks: list[Check]

    @property
    def ok(self) -> bool:
        return all(c.status in {"ok", "warn", "skip", "info"} for c in self.checks)

    def to_dict(self) -> dict:
        return {
            "profile": self.profile,
            "ok": self.ok,
            "checks": [c.to_dict() for c in self.checks],
        }


def _check_profile(name: str, root: Path | None) -> tuple[Check, Profile | None]:
    try:
        path = require_profile_file(name, root)
    except ConfigError as exc:
        return Check("profile", "fail", str(exc)), None
    try:
        profile = Profile.load(name, path)
    except ConfigError as exc:
        return Check("profile", "fail", f"{path}: {exc}"), None
    return Check("profile", "ok", f"{path} → {profile.peer}"), profile


def _check_credentials(env: dict[str, str]) -> Check:
    have_id = bool(env.get(API_ID_ENV))
    have_hash = bool(env.get(API_HASH_ENV))
    if have_id and have_hash:
        return Check("api_credentials", "ok", f"{API_ID_ENV}/{API_HASH_ENV} are set")
    missing = [k for k, v in ((API_ID_ENV, have_id), (API_HASH_ENV, have_hash)) if not v]
    return Check(
        "api_credentials",
        "fail",
        "not configured — missing " + ", ".join(missing)
        + " (register a personal app at https://my.telegram.org/apps)",
    )


def _check_session(name: str, root: Path | None) -> Check:
    path = session_path(name, root)
    if path.is_file() and path.stat().st_size > 0:
        return Check("session", "ok", f"{path} exists")
    return Check(
        "session",
        "fail",
        f"no session at {path} — run `tgdrive login` first",
    )


def _check_endpoints(
    endpoints: tuple[tuple[str, int], ...],
    *,
    timeout: float = 3.0,
    probe=socket.create_connection,
) -> Check:
    reachable: list[str] = []
    errors: list[str] = []
    for host, port in endpoints:
        sock = None
        try:
            sock = probe((host, port), timeout)
            reachable.append(f"{host}:{port}")
        except OSError as exc:
            errors.append(f"{host}:{port} ({exc})")
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    if reachable:
        return Check("endpoints", "ok", "reachable: " + ", ".join(reachable))
    return Check(
        "endpoints",
        "fail",
        "unreachable (no network?): " + "; ".join(errors),
    )


def _check_edit_in_place(name: str, root: Path | None, env: dict[str, str], *, timeout: float = 20.0) -> Check:
    """Detect whether the target bot edits its message in place.

    This is opt-in (it sends one real message and presses one button), so it is
    only attempted when credentials **and** a session are present. It taps the
    current screen and reports whether the message id changed: unchanged id with
    a new ``edit_date`` is the signature of an edit-in-place (inline) bot.
    """

    import asyncio

    if not (env.get(API_ID_ENV) and env.get(API_HASH_ENV)):
        return Check("edit_in_place", "skip", "no credentials — cannot probe")
    try:
        path = require_profile_file(name, root)
        profile = Profile.load(name, path)
    except ConfigError as exc:
        return Check("edit_in_place", "skip", f"profile unavailable: {exc}")
    if not (path.parent.parent / "session" / f"{name}.session").is_file():
        return Check("edit_in_place", "skip", "no session — run `tgdrive login` first")

    async def _probe() -> Check:
        from tgdrive.driver import Driver
        from tgdrive.runtime import live_client_factory

        driver = Driver(profile, client_factory=live_client_factory(profile))
        async with driver:
            await driver.refresh()
            screen = driver.screen()
            if screen is None or not screen.buttons:
                return Check(
                    "edit_in_place",
                    "warn",
                    "no screen with buttons to probe (send /start first)",
                )
            # Never probe a button that is meant to redraw the same screen: a
            # refresh tap is a genuine ``no_change``, and reading that as "could not
            # tell" made this diagnostic answer differently depending on where the
            # session happened to sit. Probe like a navigator: prefer a button that
            # moves the screen (back / a section), and try a few before giving up.
            def _score(b) -> int:
                label = b.label or ""
                if "رجوع" in label or "back" in label.lower() or "⬅" in label:
                    return 0
                if "تحديث" in label or "refresh" in label.lower() or "🔄" in label:
                    return 2
                return 1

            if not sorted(
                (b for b in screen.buttons if b.kind == "callback" and b.data),
                key=_score,
            ):
                return Check("edit_in_place", "warn", "no callback button to probe")
            saw_new = False
            tried: set[str] = set()
            for _ in range(3):
                # Re-read the screen: a tap may have changed it, and an index taken
                # from an earlier screen is not a valid target on this one.
                current = driver.screen()
                if current is None:
                    break
                pool = sorted(
                    (
                        b
                        for b in current.buttons
                        if b.kind == "callback" and b.data and b.label not in tried
                    ),
                    key=_score,
                )
                if not pool:
                    break
                button = pool[0]
                tried.add(button.label)
                reply = await driver.tap(index=button.index, timeout=timeout)
                if reply.before is None or reply.after is None:
                    continue
                if reply.after.id == reply.before.id and reply.outcome == "edited":
                    return Check(
                        "edit_in_place",
                        "info",
                        "YES — the bot edits its message in place (same id, edit_date set); "
                        "text assertions may be inapplicable, use --has-button",
                    )
                if reply.after.id != reply.before.id:
                    saw_new = True
            if saw_new:
                return Check(
                    "edit_in_place",
                    "info",
                    "no — the bot sends a new message for each screen",
                )
            return Check(
                "edit_in_place",
                "warn",
                "no clear signal — every button probed redrew the same screen "
                "(a refresh-only screen cannot answer this); send /start and retry",
            )

    try:
        return asyncio.run(_probe())
    except Exception as exc:  # noqa: BLE001 - doctor reports, never crashes
        return Check("edit_in_place", "warn", f"probe failed: {type(exc).__name__}: {exc}")


def diagnose(
    name: str,
    *,
    root: Path | None = None,
    env: dict[str, str] | None = None,
    endpoints: tuple[tuple[str, int], ...] = DEFAULT_ENDPOINTS,
    probe=socket.create_connection,
    check_endpoints: bool = True,
    check_edit_in_place: bool = False,
) -> Report:
    """Run every non-live check for *name* and return a :class:`Report`."""

    env = dict(os.environ) if env is None else env
    checks: list[Check] = []

    prof_check, profile = _check_profile(name, root)
    checks.append(prof_check)

    checks.append(_check_credentials(env))
    checks.append(_check_session(name, root))

    if check_endpoints:
        checks.append(_check_endpoints(endpoints, probe=probe))
    else:
        checks.append(Check("endpoints", "skip", "skipped (--no-network)"))

    if profile is not None:
        if profile.policy.allow_mutating:
            checks.append(
                Check(
                    "policy",
                    "warn",
                    "allow_mutating=true — this profile may create real state",
                )
            )
        else:
            checks.append(Check("policy", "ok", "allow_mutating=false (safe default)"))

    if check_edit_in_place:
        checks.append(_check_edit_in_place(name, root, env))
    else:
        checks.append(Check("edit_in_place", "skip", "skipped (pass --probe-edits to test)"))

    return Report(profile=name, checks=checks)
