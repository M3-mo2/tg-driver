"""``doctor`` — an honest readiness report for one profile.

It checks, in order, and reports each with a status (``ok`` / ``warn`` /
``fail``), never inventing a result:

1. the profile file exists and validates;
2. ``api_id``/``api_hash`` are present in the environment;
3. the session file exists (a login has been done);
4. the MTProto endpoints are reachable (TCP to Telegram's DC IPs);
5. (optional, opt-in) the session actually authorizes.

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

Status = str  # "ok" | "warn" | "fail" | "skip"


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
        return all(c.status in {"ok", "warn", "skip"} for c in self.checks)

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


def diagnose(
    name: str,
    *,
    root: Path | None = None,
    env: dict[str, str] | None = None,
    endpoints: tuple[tuple[str, int], ...] = DEFAULT_ENDPOINTS,
    probe=socket.create_connection,
    check_endpoints: bool = True,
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

    return Report(profile=name, checks=checks)
