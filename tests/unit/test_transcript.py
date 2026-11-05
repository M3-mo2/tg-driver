"""Unit tests for the transcript: append-only JSONL, redacted, reloadable."""

from __future__ import annotations

import json

from tgdrive.core.models import Button, Message, UserInfo
from tgdrive.core.redact import Redactor
from tgdrive.core.transcript import Transcript


def _msg(text: str, buttons=None) -> Message:
    return Message(
        id=1,
        text=text,
        buttons=buttons or [],
        from_=UserInfo(id=42, username="bot", is_bot=True),
    )


def test_append_only_jsonl_round_trip(tmp_path) -> None:
    path = tmp_path / "t.jsonl"
    t = Transcript(path=path)
    t.meta(event="start", profile="p")
    t.message(_msg("hello"), direction="in")
    t.event("send", text="hi")
    lines = path.read_text().strip().splitlines()
    assert len(lines) == 3
    kinds = [json.loads(line)["kind"] for line in lines]
    assert kinds == ["meta", "message", "event"]


def test_transcript_redacts_on_write(tmp_path) -> None:
    path = tmp_path / "t.jsonl"
    t = Transcript(path=path, redactor=Redactor(secrets=["SUPERSECRETVALUE123"]))
    t.event("note", detail="token SUPERSECRETVALUE123")
    assert "SUPERSECRETVALUE123" not in path.read_text()


def test_reload_reconstructs_messages(tmp_path) -> None:
    path = tmp_path / "t.jsonl"
    t = Transcript(path=path)
    t.message(_msg("first", [Button(index=0, label="A", kind="callback", data="x")]), "in")
    t.message(_msg("second"), "in")
    reloaded = Transcript.load(path)
    msgs = reloaded.messages()
    assert [m.text for m in msgs] == ["first", "second"]
    assert msgs[0].buttons[0].label == "A"


def test_in_memory_transcript_has_no_file(tmp_path) -> None:
    t = Transcript(path=None)
    t.event("x")
    assert t.records and t.path is None
    assert not list(tmp_path.iterdir())


def test_capture_records_screen() -> None:
    t = Transcript(path=None)
    t.capture("shot", _msg("screen text"))
    rec = t.records[0]
    assert rec["kind"] == "capture"
    assert rec["name"] == "shot"
    assert rec["message"]["text"] == "screen text"
