"""Unit tests for the shared text patterns."""

from bot.util.patterns import PATTERN_HTMLTAG, WHITESPACE


def test_html_tag_pattern_strips_anchor_tags_too():
    # The old pattern `<[^a>]+>` skipped every tag starting with "a", so
    # <a href=...> and </a> leaked into tweets as literal markup.
    assert PATTERN_HTMLTAG.sub("", '<a href="https://example.com">link</a>') == "link"
    assert PATTERN_HTMLTAG.sub("", "<b>bold</b> and <i>italic</i>") == "bold and italic"


def test_whitespace_only_trims_the_end():
    assert WHITESPACE.sub("", "a b\n\n") == "a b"
