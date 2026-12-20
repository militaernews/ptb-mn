"""Unit tests for the in-memory translation cache in util.translation."""

from unittest.mock import AsyncMock, patch

import pytest

from bot.util import translation
from bot.util.translation import clear_translation_cache, translate, translation_cache_stats


@pytest.fixture(autouse=True)
def empty_cache():
    clear_translation_cache()
    yield
    clear_translation_cache()


@pytest.mark.asyncio
async def test_identical_text_is_translated_only_once():
    with patch.object(translation, "_translate_by_lines", AsyncMock(return_value="übersetzt")) as engine:
        first = await translate("tr", "Hallo Welt")
        second = await translate("tr", "Hallo Welt")

    assert first == second == "übersetzt"
    engine.assert_awaited_once()
    assert translation_cache_stats() == (1, 1, 1)  # one entry, one hit, one miss


@pytest.mark.asyncio
async def test_the_cache_is_per_language_and_per_text():
    with patch.object(translation, "_translate_by_lines", AsyncMock(side_effect=["TR", "FA", "OTHER"])) as engine:
        assert await translate("tr", "Hallo") == "TR"
        assert await translate("fa", "Hallo") == "FA"
        assert await translate("tr", "Andere Meldung") == "OTHER"

    assert engine.await_count == 3
    assert translation_cache_stats()[0] == 3


@pytest.mark.asyncio
async def test_failures_are_not_cached():
    with patch.object(translation, "_translate_by_lines", AsyncMock(return_value=None)) as engine:
        with pytest.raises(RuntimeError):
            await translate("tr", "Hallo")
        with pytest.raises(RuntimeError):
            await translate("tr", "Hallo")

    assert engine.await_count == 2
    assert translation_cache_stats()[0] == 0


@pytest.mark.asyncio
async def test_the_cache_evicts_the_oldest_entry(monkeypatch):
    monkeypatch.setattr(translation, "TRANSLATION_CACHE_SIZE", 2)
    with patch.object(translation, "_translate_by_lines", AsyncMock(side_effect=["A", "B", "C"])):
        await translate("tr", "eins")
        await translate("tr", "zwei")
        await translate("tr", "drei")

    assert translation_cache_stats()[0] == 2
