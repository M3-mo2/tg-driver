"""The rich-message flattener, against the node tags Telegram actually sends.

Dumped from the live API, a card is:

    RichMessage                       blocks[]
    PageBlockHeading2                 text: TextPlain
    PageBlockBlockquoteBlocks         blocks[] -> PageBlockParagraph -> TextConcat(texts[])
    PageBlockDetails                 blocks[] (its title lives on the message)
    PageBlockList                    items[] -> PageListItemText.text
    TextConcat                       texts[] of TextPlain / TextBold / TextBotCommand

The old flattener probed attribute names and returned the first non-empty string, which
lost a card's bold labels (a row read "↫ New chat ↫ $198.45"), its list separators, and a
details section's label. Reading is not rendering: a correct screen looked broken.
"""

from __future__ import annotations

from types import SimpleNamespace

from tgdrive.mtproto.telethon_client import _flatten, _visible_text


def plain(text):
    return {"_": "TextPlain", "text": text}


def bold(text):
    return {"_": "TextBold", "text": plain(text)}


def concat(*parts):
    return {"_": "TextConcat", "texts": list(parts)}


# -- inline ------------------------------------------------------------------
def test_a_plain_text_node_yields_its_words():
    assert _flatten(plain("hello")) == "hello"


def test_a_concat_yields_every_child_in_order():
    """A concat read as its first child loses a card's labels."""
    assert _flatten(concat(plain("a"), bold("b"), plain(" c"))) == "ab c"


def test_nested_bold_inside_a_concat_survives():
    node = concat(bold("الرصيد:"), plain(" ↫ $198.45"))
    assert _flatten(node) == "الرصيد: ↫ $198.45"


def test_a_bot_command_node_is_text():
    node = concat({" _": "TextBotCommand", "_": "TextBotCommand",
                   "text": plain("/help")})
    assert _flatten(node) == "/help"


# -- blocks ------------------------------------------------------------------
def test_a_quote_joins_its_paragraphs_on_separate_lines():
    node = {
        "_": "PageBlockBlockquoteBlocks",
        "blocks": [
            {"_": "PageBlockParagraph", "text": concat(bold("Label:"), plain(" 500"))},
            {"_": "PageBlockParagraph", "text": plain("second row")},
        ],
        "caption": {"_": "TextEmpty"},
    }
    assert _flatten(node) == "Label: 500\nsecond row"


def test_a_details_section_reads_its_whole_body():
    node = {
        "_": "PageBlockDetails",
        "blocks": [
            {"_": "PageBlockParagraph", "text": plain("help body")},
            {"_": "PageBlockList", "items": [
                {"_": "PageListItemText", "text": plain("one")},
                {"_": "PageListItemText", "text": concat(bold("two"), plain(" — note"))},
            ]},
        ],
    }
    assert _flatten(node) == "help body\none\ntwo — note"


def test_list_items_are_lines_not_run_together():
    node = {"_": "PageBlockList", "items": [
        {"_": "PageListItemText", "text": plain("one")},
        {"_": "PageListItemText", "text": plain("two")},
    ]}
    assert _flatten(node) == "one\ntwo"


def test_a_table_row_keeps_its_cells_apart():
    node = {"_": "PageBlockTable", "rows": [
        {"_": "PageTableRow", "cells": [
            {"_": "PageTableCell", "text": plain("k")},
            {"_": "PageTableCell", "text": plain("v")},
        ]},
    ]}
    assert "k | v" in _flatten(node)


def test_a_divider_becomes_a_visible_rule():
    assert _flatten({"_": "PageBlockDivider"}) == "──────────"


def test_an_empty_caption_contributes_nothing():
    node = {"_": "PageBlockParagraph", "text": {"_": "TextEmpty"}}
    assert _flatten(node) == ""


# -- whole message -----------------------------------------------------------
def test_a_whole_card_reads_as_it_looks():
    msg = SimpleNamespace(
        message="", text="",
        rich_message=SimpleNamespace(
            title={"_:": None, "_": "TextPlain", "text": "Help"},
            blocks=[
                SimpleNamespace(type=None, **{"_": "PageBlockHeading2",
                                              "text": plain("› What now?")}),
                SimpleNamespace(**{"_": "PageBlockBlockquoteBlocks", "blocks": [
                    {"_": "PageBlockParagraph",
                     "text": concat(bold("Balance:"), plain(" ↫ $1.00"))},
                ], "caption": {"_": "TextEmpty"}}),
            ],
        ),
    )
    assert _visible_text(msg) == "Help\n› What now?\nBalance: ↫ $1.00"


def test_a_plain_message_is_untouched():
    assert _visible_text(SimpleNamespace(text="plain", message="", rich_message=None)) == "plain"


def test_an_unknown_node_falls_back_rather_than_vanishing():
    assert _flatten({"_": "PageBlockSomethingNew", "text": plain("keep me")}) == "keep me"
