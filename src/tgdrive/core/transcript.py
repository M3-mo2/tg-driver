"""The transcript: append-only JSONL, the ground truth of a run.

Every mutation (a send, a tap) and every observed reply is written as one JSON
object per line, redacted on the way in. The CLI's pretty output is *derived*
from this file — the file is the source of truth, so a run can be reviewed,
diffed and replayed.

Two record kinds:

* ``event`` — an action we took (``send``, ``tap``, ``start``, ``script-step``).
* ``message`` — something that arrived (ours or theirs).
* ``capture`` — an explicit screen snapshot from the DSL.
* ``meta`` — run start/finish.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from tgdrive.core.models import Button, Message, Screen, UserInfo
from tgdrive.core.redact import Redactor


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class Transcript:
    """Append-only JSONL writer/reader.

    Construct with ``path=None`` for an in-memory (tests) transcript whose
    ``records`` list is the entire content.
    """

    path: Path | None = None
    redactor: Redactor = field(default_factory=Redactor)
    records: list[dict[str, Any]] = field(default_factory=list)

    def _write(self, record: dict[str, Any]) -> dict[str, Any]:
        record = self.redactor.redact_obj(record)
        self.records.append(record)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    # -- writers ---------------------------------------------------------------

    def meta(self, **fields: Any) -> dict[str, Any]:
        return self._write({"kind": "meta", "ts": _now_iso(), **fields})

    def event(self, action: str, **fields: Any) -> dict[str, Any]:
        return self._write({"kind": "event", "action": action, "ts": _now_iso(), **fields})

    def message(self, msg: Message, direction: str = "in") -> dict[str, Any]:
        return self._write(
            {
                "kind": "message",
                "direction": direction,
                "edited": msg.edit_date is not None,
                "ts": msg.ts.isoformat(),
                "message": msg.to_dict(redact=False),
            }
        )

    def capture(self, name: str, screen: Any | None) -> dict[str, Any]:
        return self._write(
            {
                "kind": "capture",
                "name": name,
                "ts": _now_iso(),
                "screen": screen.to_dict(redact=False) if screen else None,
                "message": (
                    screen.message.to_dict(redact=False)
                    if isinstance(screen, Screen)
                    else (screen.to_dict(redact=False) if screen else None)
                ),
            }
        )

    def result(self, record: dict[str, Any]) -> dict[str, Any]:
        return self._write({"kind": "result", "ts": _now_iso(), **record})

    # -- readers ---------------------------------------------------------------

    def iter_records(self) -> Iterator[dict[str, Any]]:
        if self.path is not None and self.path.is_file():
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        yield json.loads(line)
        else:
            yield from self.records

    @classmethod
    def load(cls, path: Path, redactor: Redactor | None = None) -> "Transcript":
        """Read every record of an existing transcript into memory."""

        t = cls(path=None, redactor=redactor or Redactor())
        t.records = list(cls._read_file(path))
        return t

    @staticmethod
    def _read_file(path: Path) -> Iterator[dict[str, Any]]:
        if not path.is_file():
            return
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield json.loads(line)

    # -- replay helpers --------------------------------------------------------

    def messages(self) -> list[Message]:
        """Every ``message`` record, as :class:`Message`, in order."""

        out: list[Message] = []
        for rec in self.iter_records():
            if rec.get("kind") == "message" and rec.get("message"):
                out.append(_message_from_dict(rec["message"]))
        return out


def _message_from_dict(data: dict[str, Any]) -> Message:
    src = data.get("from")
    from_ = None
    if src:
        from_ = UserInfo(
            id=int(src.get("id", 0)),
            username=src.get("username"),
            first_name=src.get("first_name"),
            is_bot=bool(src.get("is_bot", True)),
            is_self=bool(src.get("is_self", False)),
        )
    buttons = [
        Button(
            index=int(b.get("index", i)),
            label=str(b.get("label", "")),
            kind=b.get("kind", "other"),
            data=b.get("data"),
            row=int(b.get("row", 0)),
            col=int(b.get("col", 0)),
            url=b.get("url"),
        )
        for i, b in enumerate(data.get("buttons", []))
    ]
    ts = data.get("ts")
    try:
        ts_dt = datetime.fromisoformat(ts) if ts else datetime.now(timezone.utc)
    except ValueError:
        ts_dt = datetime.now(timezone.utc)
    raw_edit = data.get("edit_date")
    try:
        edit_dt = datetime.fromisoformat(raw_edit) if raw_edit else None
    except ValueError:
        edit_dt = None
    return Message(
        id=int(data.get("id", 0)),
        text=str(data.get("text", "")),
        buttons=buttons,
        ts=ts_dt,
        from_=from_,
        out=bool(data.get("out", False)),
        reply_to=data.get("reply_to"),
        edit_date=edit_dt,
    )
