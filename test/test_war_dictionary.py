"""Unit tests for the war-rhetoric dictionary lookup."""

from bot.util.war_dictionary import ENTRIES, Entry, format_entry, lookup, scan


def test_resource_is_loaded():
    # The German dictionary has well over a hundred entries; a lower bound
    # catches a moved or truncated resource file.
    assert len(ENTRIES) > 100


def test_lookup_is_case_insensitive():
    first = lookup("ReGIERung")
    second = lookup("regierung")
    assert first and first == second
    assert first[0].lang == "DE"


def test_lookup_finds_cyrillic_term():
    hits = lookup("СВО")
    assert hits
    assert "Euphemismus" in hits[0].body


def test_lookup_partial_match():
    hits = lookup("Kriegstreiber")
    assert hits
    assert any("Kriegstreiber" in hit.term for hit in hits)


def test_lookup_unknown_term():
    assert lookup("qqqxyz") == []


def test_scan_finds_longest_terms():
    hits = scan("Die Kriegstreiber sagen wieder NAhTOd.")
    terms = [hit.term for hit in hits]
    assert any("Kriegstreiber" in term for term in terms)
    assert any("NAhTOd" in term for term in terms)


def test_format_entry_escapes_html():
    entry = Entry(term="A & B", lang="DE", body="x < y", aliases=())
    rendered = format_entry(entry)
    assert "A &amp; B" in rendered
    assert "x &lt; y" in rendered
