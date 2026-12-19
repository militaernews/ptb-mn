"""Unit tests for the translation result guards.

These decide whether a provider's answer may be published: an echo of the
German source, CJK contamination, dropped placeholders or a mangled line
structure all have to be rejected, otherwise a corrupted post goes live.
"""

import pytest

from bot.util.translation import (
    _extract_flag_tokens,
    _has_unexpected_cjk,
    _is_echo_line,
    _placeholders_preserved,
    _strip_formatting,
    _structure_preserved,
    _translation_acceptable,
)

GERMAN_POST = (
    "🇮🇱 <b>Titel der Meldung</b>\n\n"
    "Israel hat die Einreise von mehr als 200 Arbeitern genehmigt. "
    "Das berichtet Bloomberg.\n\n#Israel #Palästina"
)


def test_untranslated_echo_is_rejected():
    assert _translation_acceptable(GERMAN_POST, [], GERMAN_POST) is False


def test_cjk_contamination_is_rejected():
    assert _has_unexpected_cjk("Bu是一個 рабочий перевод") is True
    assert _translation_acceptable("这是一个翻译", [], "German text") is False


def test_missing_placeholder_is_rejected():
    tokens = ["<b>", "</b>"]
    source = "║0║Titel║1║"
    assert _placeholders_preserved("║0║Titel║1║", tokens) is True
    assert _translation_acceptable("Title without placeholders", tokens, source) is False


def test_good_translation_is_accepted():
    assert _translation_acceptable("A proper translation of the post", [], GERMAN_POST) is True


def test_echo_line_detection():
    german = "Israel hat die Einreise von mehr als 200 Arbeitern genehmigt."
    assert _is_echo_line(german, german) is True
    # Short lines (names, places) may legitimately stay identical.
    assert _is_echo_line("Kiew", "Kiew") is False


def test_structure_preserved_requires_every_line():
    source = "Titel\n\nErster Absatz.\n\nZweiter Absatz."
    assert _structure_preserved("Title\n\nFirst paragraph.\n\nSecond paragraph.", source) is True
    # A provider that drops the body after the title must not be accepted.
    assert _structure_preserved("Title", source) is False
    # Drastically shorter output is suspicious even with the same line count.
    assert _structure_preserved("T\n\nE.\n\nZ.", source) is False


def test_strip_formatting_removes_all_tags():
    assert _strip_formatting('<b>bold</b> and <a href="https://example.com">link</a>') == "bold and link"


def test_flag_tokens_are_protected():
    processed, tokens = _extract_flag_tokens("🇺🇸 Text 🇩🇪")

    assert tokens == ["🇺🇸", "🇩🇪"]
    assert "🇺🇸" not in processed
    assert processed.count("║") == 4
