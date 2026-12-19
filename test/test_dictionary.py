"""Unit tests for the German place/person name normalization."""

from bot.util.dictionary import replace_name


def test_every_occurrence_is_replaced():
    # re.sub's fourth positional argument is the count, not the flags - passing
    # re.IGNORECASE there silently limited the replacement to two occurrences.
    assert replace_name("Kiew, Kiew und nochmal Kiew") == "Kyjiw, Kyjiw und nochmal Kyjiw"


def test_matching_is_case_insensitive():
    assert replace_name("KIEW und kiew") == "Kyjiw und Kyjiw"


def test_unrelated_text_is_untouched():
    assert replace_name("Berlin bleibt Berlin") == "Berlin bleibt Berlin"
