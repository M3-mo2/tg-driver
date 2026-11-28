"""The rich-message flattener, against the shapes Telegram actually returns.

Measured from the live API: a heading keeps its text under ``text``, but a card nests
everything under ``blocks``, a paragraph's ``text`` is a list of mixed inline nodes, and a
details section has both a ``summary`` and a body. The old flattener returned the first
string it found and skipped lists and dicts, so a card-rich screen read as its heading
alone -- a correct screen that looked broken.
"""

from __future__ import annotations

from types import SimpleNamespace

from tgdrive.mtproto.telethon_client import _flatten, _visible_text


def test_a_heading_keeps_its_text():
    assert _flatten({"type": "heading", "text": "Balance", "size": 2}) == "Balance"


def test_a_quote_body_is_found_under_blocks():
    node = {
        "type": "blockquote",
        "blocks": [{"type": "paragraph", "text": [{"type": "bold", "text": "Label:"},
                                                  " 500 points"]}],
    }
    assert _flatten(node) == "Label: 500 points"


def test_a_paragraph_text_may_be_a_list_of_mixed_nodes():
    assert _flatten({"type": "bold", "text": "a"}) == "a"
    assert _flatten([{"type": "bold", "text": "a"}, " b", {"type": "code", "text": "c"}]) == "a bc"


def test_a_list_items_are_read():
    node = {"type": "list", "items": [{"type": "paragraph", "text": "one"},
                                      {"type": "paragraph", "text": "two"}]}
    assert _flatten(node) == "onetwo"


def test_a_details_section_keeps_its_label_and_its_body():
    """Neither alone is what the user sees."""
    node = {"type": "details", "summary": "Help",
            "blocks": [{"type": "paragraph", "text": "body"}]}
    assert _flatten(node) == "Help\nbody"


def test_an_object_node_reads_by_attribute():
    node = SimpleNamespace(text="from an object")
    assert _flatten(node) == "from an object"


def test_a_nested_object_whose_text_is_a_list_is_not_skipped():
    node = SimpleNamespace(text=[SimpleNamespace(text="in"), SimpleNamespace(text="ner")])
    assert _flatten(node) == "inner"


def test_empty_and_missing_content_is_empty_not_a_crash():
    assert _flatten(None) == ""
    assert _flatten({}) == ""
    assert _flatten({"type": "paragraph"}) == ""


def test_a_whole_message_joins_its_blocks():
    msg = SimpleNamespace(
        text=None, message="",
        rich_message=SimpleNamespace(blocks=[
            SimpleNamespace(text="Balance"),
            SimpleNamespace(blocks=[SimpleNamespace(text="Label: 500")]),
        ]),
    )
    assert _visible_text(msg) == "Balance\nLabel: 500"


def test_a_plain_message_is_unchanged():
    assert _visible_text(SimpleNamespace(text="plain", message="", rich_message=None)) == "plain"
