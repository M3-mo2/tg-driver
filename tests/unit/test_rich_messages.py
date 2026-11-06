"""A rich message's text must survive the trip into the driver's model.

Measured on the live bot: its screens arrive with an EMPTY ``message``/``text`` and the
content inside ``rich_message`` as blocks. The conversion read only the convenience field,
so every screen looked blank — and a live run concluded, wrongly, that the bot was
unreadable to any non-Telegram client (0 of 870 replies carried text). The content was
there the whole time; the reader was looking in the wrong place.
"""

from __future__ import annotations

from types import SimpleNamespace

from tgdrive.mtproto.telethon_client import _visible_text


def _plain(text_obj):
    return SimpleNamespace(text=text_obj)


def _rich(*blocks):
    return SimpleNamespace(rich_message=SimpleNamespace(blocks=list(blocks)))


def test_plain_message_still_uses_its_text_field() -> None:
    msg = SimpleNamespace(message="أهلاً", text="", rich_message=None)
    assert _visible_text(msg) == "أهلاً"


def test_rich_message_is_flattened_block_by_block() -> None:
    msg = SimpleNamespace(
        message="",
        text="",
        rich_message=SimpleNamespace(
            blocks=[
                SimpleNamespace(text=_plain("📁 الملفات")),
                SimpleNamespace(text=_plain("هذا المجلد فارغ.")),
            ]
        ),
    )
    assert _visible_text(msg) == "📁 الملفات\nهذا المجلد فارغ."


def test_nested_rich_text_is_recovered() -> None:
    """A real heading carries TextConcat(TextPlain(..), TextBold(TextPlain(..)))."""

    inner = SimpleNamespace(text="إجمالاً")
    bold = SimpleNamespace(text=inner)
    concat = SimpleNamespace(text=[_plain("التشغيلات: "), bold])
    msg = SimpleNamespace(
        message="",
        text="",
        rich_message=SimpleNamespace(blocks=[SimpleNamespace(text=concat)]),
    )
    got = _visible_text(msg)
    assert "التشغيلات: " in got
    assert "إجمالاً" in got


def test_rich_table_rows_yield_their_cells() -> None:
    row = SimpleNamespace(cells=[_plain("test"), _plain("بلا انتهاء"), _plain("3.9 MB")])
    msg = SimpleNamespace(
        message="",
        text="",
        rich_message=SimpleNamespace(blocks=[SimpleNamespace(rows=[row])]),
    )
    got = _visible_text(msg)
    assert "test" in got and "بلا انتهاء" in got and "3.9 MB" in got


def test_blank_blocks_do_not_add_empty_lines() -> None:
    msg = SimpleNamespace(
        message="",
        text="",
        rich_message=SimpleNamespace(
            blocks=[
                SimpleNamespace(text=_plain("سطر")),
                SimpleNamespace(text=None),
                SimpleNamespace(text=_plain("  ")),
            ]
        ),
    )
    assert _visible_text(msg) == "سطر"


def test_no_content_anywhere_is_empty_not_an_error() -> None:
    assert _visible_text(SimpleNamespace(message="", text="", rich_message=None)) == ""


def test_conversion_does_not_lose_the_buttons_of_a_rich_message() -> None:
    """The fix must not disturb button extraction — rich screens are button-driven."""

    from tgdrive.mtproto.telethon_client import TelethonClient

    # _to_message only touches the client for sender lookup, and this message has none,
    # so an unbound call keeps the test free of credentials and a live connection.
    client = TelethonClient.__new__(TelethonClient)
    btn = SimpleNamespace(text="📦 المساحات", data=b"ws:list", url=None, query=None)
    rich_msg = SimpleNamespace(
        id=7,
        message="",
        text="",
        buttons=[[btn]],
        date=None,
        edit_date=None,
        sender=None,
        out=False,
        reply_to_msg_id=None,
        rich_message=SimpleNamespace(blocks=[SimpleNamespace(text=_plain("📦 مساحاتي"))]),
    )
    out = TelethonClient._to_message(client, rich_msg)
    assert out.text == "📦 مساحاتي"
    assert len(out.buttons) == 1
    assert out.buttons[0].label == "📦 المساحات"
    assert out.buttons[0].data == "ws:list"
