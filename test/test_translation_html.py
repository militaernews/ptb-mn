"""Unit tests for keeping HTML intact through translations.

Covers the two guarantees added to the translation workflow: anchors are
placeholder-protected for every target language (with a plain retry when no
provider carries the placeholders), and a result is never returned with
broken markup.
"""

import os
from unittest.mock import AsyncMock, patch

import pytest

from bot.util.translation import _html_is_valid, translate


@pytest.fixture(autouse=True)
def mock_env_vars():
    with patch.dict(os.environ, {"DEEPL": "mock_deepl_key"}):
        yield


@pytest.fixture(autouse=True)
def clear_translation_cache():
    from bot.util.translation import clear_translation_cache as clear
    clear()
    yield
    clear()


@pytest.mark.parametrize("text, valid", [
    ("<b>bold</b> and <i>italic</i>", True),
    ('<a href="https://flux2.io">flux2.io</a>', True),
    ('<pre><code class="language-python">x = 1</code></pre>', True),
    ("<tg-emoji emoji-id=\"123\"><i>🎄</i></tg-emoji>", True),
    ("no markup at all", True),
    ("flux2.io\">flux2.io", True),  # plain text is fine - only markup has to be well-formed
    ("<b>unclosed", False),
    ("stray</b> close", False),
    ("<b><i>wrong nesting</b></i>", False),
    ("<a>missing href</a>", False),
    ("<p>unsupported</p>", False),
    ("leftover placeholder ║0║", False),
    ("leftover placeholder [[0]]", False),
    ("mangled placeholder ║0", False),
    ("mangled placeholder 0║", False),
    ("mangled placeholder [[0]", False),
])
def test_html_is_valid(text, valid):
    assert _html_is_valid(text) is valid


@pytest.mark.asyncio
async def test_translate_falls_back_to_plain_text_on_reordered_placeholders():
    # Every placeholder is present, but swapped - restoring by index would
    # produce "</b>Bonjour<b> le monde", which Telegram rejects.
    original_text = "<b>Hello</b> world"
    reordered = "║1║Bonjour║0║ le monde"

    with patch("bot.util.translation.translate_google", new_callable=AsyncMock, return_value=reordered):
        with patch("bot.util.translation.translate_argos", side_effect=Exception("argos down")):
            with patch("bot.util.translation.translate_ollama", new_callable=AsyncMock,
                       side_effect=Exception("down")):
                with patch("bot.util.translation.translate_openrouter", new_callable=AsyncMock,
                           side_effect=Exception("down")):
                    assert await translate("en", original_text) == "Bonjour le monde"


@pytest.mark.asyncio
async def test_translate_removes_mangled_placeholder_fragments():
    # The provider kept both complete placeholders but appended a mangled one.
    original_text = "<b>Hello</b> world"
    mangled = "║0║Bonjour║1║ le monde║0"

    with patch("bot.util.translation.translate_google", new_callable=AsyncMock, return_value=mangled):
        with patch("bot.util.translation.translate_argos", side_effect=Exception("argos down")):
            with patch("bot.util.translation.translate_ollama", new_callable=AsyncMock,
                       side_effect=Exception("down")):
                with patch("bot.util.translation.translate_openrouter", new_callable=AsyncMock,
                           side_effect=Exception("down")):
                    assert await translate("en", original_text) == "Bonjour le monde"


@pytest.mark.asyncio
async def test_translate_keeps_anchor_for_non_english_target():
    original_text = 'PS: Das Bild wurde erstellt. Probiert es selbst aus: <a href="https://flux2.io">flux2.io</a>'
    # The provider carries the two anchor placeholders through unchanged.
    translated = "PS: Görsel oluşturuldu. Kendiniz deneyin: ║0║flux2.io║1║"

    with patch("bot.util.translation.translate_google", new_callable=AsyncMock,
               return_value=translated) as mock_google:
        result = await translate("tr", original_text)

    assert result == 'PS: Görsel oluşturuldu. Kendiniz deneyin: <a href="https://flux2.io">flux2.io</a>'
    # The translator saw the anchor as a placeholder, never as raw HTML.
    assert "║0║" in mock_google.call_args[0][0]
    assert "<a" not in mock_google.call_args[0][0]


@pytest.mark.asyncio
async def test_translate_drops_anchor_only_as_last_resort():
    original_text = 'PS: Probiert es aus: <a href="https://flux2.io">flux2.io</a>'
    plain_translation = "PS: Deneyin: flux2.io"

    def google(text, target_lang):
        if "║" in text:
            return plain_translation  # drops the placeholders -> rejected
        return plain_translation

    with patch("bot.util.translation.translate_google", new_callable=AsyncMock,
               side_effect=google) as mock_google:
        with patch("bot.util.translation.translate_argos", side_effect=Exception("argos down")):
            with patch("bot.util.translation.translate_ollama", new_callable=AsyncMock,
                       side_effect=Exception("down")):
                with patch("bot.util.translation.translate_openrouter", new_callable=AsyncMock,
                           side_effect=Exception("down")):
                    assert await translate("tr", original_text) == plain_translation

    # Anchored attempt (whole post, then line by line), then the retry without links.
    assert mock_google.call_count == 3
