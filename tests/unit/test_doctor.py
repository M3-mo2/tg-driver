"""Unit tests for doctor and the state paths — no network."""

from __future__ import annotations

import socket
from pathlib import Path

import pytest

from tgdrive.core.paths import (
    ensure_state_root,
    profile_path,
    session_path,
    state_root,
    transcript_path,
)
from tgdrive.doctor import diagnose


def test_state_root_override(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("TGDRIVE_HOME", str(tmp_path / "x"))
    assert state_root() == tmp_path / "x"


def test_state_root_default(monkeypatch) -> None:
    monkeypatch.delenv("TGDRIVE_HOME", raising=False)
    monkeypatch.setenv("HERMES_HOME", "/tmp/hermes-test")
    assert state_root() == Path("/tmp/hermes-test/tgdriver")


def test_ensure_state_root_is_private(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    assert root.is_dir()
    for child in ("session", "profiles", "transcripts", "logs"):
        assert (root / child).is_dir()
    assert (root.stat().st_mode & 0o777) == 0o700


def test_path_helpers(tmp_path) -> None:
    assert session_path("p", tmp_path).name == "p.session"
    assert profile_path("p", tmp_path).name == "p.yaml"
    assert transcript_path("run1", tmp_path).name == "run1.jsonl"
    assert transcript_path("run1.jsonl", tmp_path).name == "run1.jsonl"


# -- doctor -------------------------------------------------------------------

def _write_profile(root: Path, name: str, body: str) -> None:
    (root / "profiles").mkdir(parents=True, exist_ok=True)
    (root / "profiles" / f"{name}.yaml").write_text(body, encoding="utf-8")


def test_doctor_reports_not_configured_honestly(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    _write_profile(root, "example", "username: example_bot\n")
    report = diagnose(
        "example",
        root=root,
        env={},  # no credentials
        check_endpoints=False,
    )
    by_name = {c.name: c for c in report.checks}
    assert by_name["profile"].status == "ok"
    assert by_name["api_credentials"].status == "fail"
    assert "missing" in by_name["api_credentials"].detail
    assert by_name["session"].status == "fail"
    assert report.ok is False


def test_doctor_missing_profile_is_a_failure(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    report = diagnose("nope", root=root, env={}, check_endpoints=False)
    assert report.checks[0].name == "profile"
    assert report.checks[0].status == "fail"


def test_doctor_endpoints_skip_is_reported(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    _write_profile(root, "example", "username: b\n")
    report = diagnose("example", root=root, env={}, check_endpoints=False)
    endpoints = [c for c in report.checks if c.name == "endpoints"][0]
    assert endpoints.status == "skip"


def test_doctor_endpoint_probe_uses_socket(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    _write_profile(root, "example", "username: b\n")
    tried: list[tuple[str, int]] = []

    class FakeSock:
        def close(self):
            return None

    def probe(addr, timeout):
        tried.append(addr)
        return FakeSock()

    report = diagnose(
        "example",
        root=root,
        env={},
        endpoints=(("1.2.3.4", 443),),
        probe=probe,
    )
    assert tried == [("1.2.3.4", 443)]
    assert [c for c in report.checks if c.name == "endpoints"][0].status == "ok"


def test_doctor_endpoint_probe_failure(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    _write_profile(root, "example", "username: b\n")

    def probe(addr, timeout):
        raise OSError("network unreachable")

    report = diagnose(
        "example", root=root, env={}, endpoints=(("1.2.3.4", 443),), probe=probe
    )
    assert [c for c in report.checks if c.name == "endpoints"][0].status == "fail"


def test_doctor_warns_on_mutating_profile(tmp_path) -> None:
    root = ensure_state_root(tmp_path / "state")
    _write_profile(root, "example", "username: b\npolicy:\n  allow_mutating: true\n")
    report = diagnose("example", root=root, env={}, check_endpoints=False)
    policy = [c for c in report.checks if c.name == "policy"][0]
    assert policy.status == "warn"
    assert "real state" in policy.detail


def test_doctor_report_is_serialisable(tmp_path) -> None:
    import json

    root = ensure_state_root(tmp_path / "state")
    _write_profile(root, "example", "username: b\n")
    report = diagnose("example", root=root, env={}, check_endpoints=False)
    json.dumps(report.to_dict())  # must not raise
