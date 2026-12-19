"""Tests for util.telegram_text: Telegram-length counting, splitting and truncation."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bot.util.telegram_text import split_html, truncate_html, visible_length


def _balanced(chunk: str) -> bool:
    """Whether every tag in *chunk* is opened and closed in order."""
    stack = []
    for raw in __import__("re").findall(r"<[^>]+>", chunk):
        if raw.startswith("</"):
            name = raw[2:-1].lower()
            if not stack or stack.pop() != name:
                return False
        elif not raw.endswith("/>"):
            stack.append(raw[1:].split()[0].rstrip(">").lower())
    return not stack


def test_visible_length_ignores_tags_and_counts_entities_as_one():
    assert visible_length("<b>Hello</b> &amp; bye") == len("Hello & bye")


def test_visible_length_counts_utf16_units():
    # A flag emoji is two regional indicators, each a surrogate pair: 4 UTF-16 units.
    assert visible_length("🇺🇸") == 4
    assert visible_length("ä") == 1


def test_short_text_is_a_single_chunk():
    assert split_html("<b>Hello</b> world", 1024) == ["<b>Hello</b> world"]


def test_limit_must_be_positive():
    with pytest.raises(ValueError):
        split_html("text", 0)


@pytest.mark.parametrize("limit", [10, 50, 1024])
def test_plain_text_is_split_into_limited_chunks(limit):
    text = " ".join(f"word{i}" for i in range(500))

    chunks = split_html(text, limit)

    assert len(chunks) > 1
    assert all(visible_length(chunk) <= limit for chunk in chunks)
    assert " ".join(" ".join(chunks).split()) == " ".join(text.split())


def test_split_closes_and_reopens_tags():
    text = "<b>" + " ".join(f"word{i}" for i in range(200)) + "</b>"

    chunks = split_html(text, 60)

    assert len(chunks) > 1
    assert all(_balanced(chunk) for chunk in chunks)
    assert all(chunk.startswith("<b>") and chunk.endswith("</b>") for chunk in chunks)
    assert all(visible_length(chunk) <= 60 for chunk in chunks)


def test_split_reopens_links_with_their_href():
    text = '<a href="https://example.com/x">' + " ".join(f"word{i}" for i in range(100)) + "</a>"

    chunks = split_html(text, 80)

    assert len(chunks) > 1
    assert all(_balanced(chunk) for chunk in chunks)
    assert all('<a href="https://example.com/x">' in chunk for chunk in chunks)


def test_split_keeps_nested_tags_balanced():
    text = "<b><i>" + "x " * 300 + "</i></b>"

    chunks = split_html(text, 100)

    assert all(_balanced(chunk) for chunk in chunks)
    assert all(visible_length(chunk) <= 100 for chunk in chunks)


def test_split_never_loses_the_overflow_character():
    chunks = split_html("abcdef", 4)
    assert "".join(chunks) == "abcdef"
    assert [visible_length(chunk) for chunk in chunks] == [4, 2]


def test_split_counts_emoji_as_two_units():
    text = "😀" * 10

    chunks = split_html(text, 5)

    assert all(visible_length(chunk) <= 5 for chunk in chunks)
    assert "".join(chunks) == text


def test_split_keeps_entities_intact():
    text = "&amp;" * 10

    chunks = split_html(text, 3)

    assert all(visible_length(chunk) <= 3 for chunk in chunks)
    assert "".join(chunks) == text
    assert all("&amp;amp;" not in chunk for chunk in chunks)


def test_truncate_short_text_is_unchanged():
    assert truncate_html("<b>short</b>", 100) == "<b>short</b>"


def test_truncate_keeps_html_valid():
    text = "<b>" + "word " * 100 + "</b>"

    truncated = truncate_html(text, 40, ellipsis="…")

    assert visible_length(truncated) <= 40
    assert _balanced(truncated)
    assert truncated.endswith("…</b>")


def test_truncate_inside_nested_tags():
    truncated = truncate_html("<b><i>abcdefghij</i></b>", 4)

    assert _balanced(truncated)
    assert visible_length(truncated) <= 4
