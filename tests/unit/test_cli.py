"""Contract tests for the CLI: exit codes, --json, and the --fake path.

These run the real :func:`tgdrive.cli.main` with the fake transport, so they
exercise argument parsing through to output without any network.
"""

from __future__ import annotations

import json

import pytest

from tgdrive.cli import main
from tgdrive.core.paths import ensure_state_root


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("TGDRIVE_HOME", str(tmp_path / "state"))
    root = ensure_state_root(tmp_path / "state")
    (root / "profiles").mkdir(parents=True, exist_ok=True)
    (root / "profiles" / "example.yaml").write_text(
        "username: example_bot\ndisplay_name: Example\n", encoding="utf-8"
    )
    return tmp_path


def test_profiles_list(home, capsys) -> None:
    rc = main(["--home", str(_root(home)), "profiles", "list", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "example" in payload["profiles"]


def test_profiles_show(home, capsys) -> None:
    rc = main(["--home", str(_root(home)), "profiles", "show", "example", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["username"] == "example_bot"


def test_unknown_profile_exits_4(home, capsys) -> None:
    rc = main(["--home", str(_root(home)), "send", "--profile", "ghost", "--fake", "hi"])
    assert rc == 4
    assert "not found" in capsys.readouterr().err


def test_send_with_fake_and_json(home, capsys) -> None:
    rc = main(
        ["--home", str(_root(home)), "send",
         "--profile", "example", "--fake", "--json", "--no-transcript", "hello"]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["no_reply"] is False


def test_start_with_fake(home, capsys) -> None:
    from tgdrive.cli import main as cli_main

    rc = cli_main(
        ["--home", str(_root(home)), "start", "--profile", "example", "--fake", "--no-transcript"]
    )
    assert rc == 0
    assert "fake menu" in capsys.readouterr().out


def test_tap_with_fake(home, capsys) -> None:
    rc = main(
        ["--home", str(_root(home)), "tap",
         "--profile", "example", "--fake", "--no-transcript", "0"]
    )
    assert rc == 0
    assert "fake opened" in capsys.readouterr().out


def test_doctor_json_not_ready(home, capsys) -> None:
    rc = main(
        ["--home", str(_root(home)), "doctor", "--profile", "example", "--json", "--no-network"]
    )
    assert rc == 4
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    names = {c["name"]: c["status"] for c in payload["checks"]}
    assert names["api_credentials"] == "fail"


def test_version(capsys) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0


def test_replay_missing_file_exits_4(home, capsys) -> None:
    rc = main(["replay", "/nonexistent/xyz.jsonl"])
    assert rc == 4


def test_script_unknown_step_exits_2(home, tmp_path, capsys) -> None:
    spath = tmp_path / "bad.tgscript"
    spath.write_text("frobnicate\n", encoding="utf-8")
    rc = main(
        ["--home", str(_root(home)), "script", "run", str(spath),
         "--profile", "example", "--fake"]
    )
    assert rc == 2


def test_script_run_with_fake(home, tmp_path, capsys) -> None:
    spath = tmp_path / "ok.tgscript"
    spath.write_text(
        'send /start\nexpect --contains "fake menu"\n', encoding="utf-8"
    )
    rc = main(
        ["--home", str(_root(home)), "script", "run", str(spath),
         "--profile", "example", "--fake", "--no-transcript"]
    )
    assert rc == 0


def _root(home):
    return home / "state"
