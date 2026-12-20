"""Unit tests for the /add_poll composer (parsing, preview and publishing)."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from telegram import Poll

from bot.data.lang import GERMAN, LANGUAGES
from bot.private import poll


def test_poll_text_strips_html_and_caps_length():
    assert poll.poll_text("<b>Was  ist</b> &amp;   wo?", 300) == "Was ist & wo?"
    assert poll.poll_text("x" * 20, 10) == "x" * 9 + "…"
    assert poll.poll_text(None, 10) == ""


def test_parse_options_accepts_lines():
    options, problem = poll.parse_options("Eins\n\nZwei\n Drei ")
    assert problem is None
    assert options == ["Eins", "Zwei", "Drei"]


@pytest.mark.parametrize("text, reason", [
    ("only one", "poll.reason_min"),
    ("\n".join(str(i) for i in range(poll.MAX_OPTIONS + 1)), "poll.reason_max"),
    ("ok\n" + "x" * (poll.OPTION_LIMIT + 1), "poll.reason_long"),
])
def test_parse_options_rejects_invalid_input(text, reason):
    options, problem = poll.parse_options(text)
    assert options is None
    assert problem == reason


def draft(overrides=None):
    value = {
        poll.POLL_QUESTION: "Frage?",
        poll.POLL_OPTIONS: ["A", "B"],
        poll.POLL_MULTIPLE: False,
        poll.POLL_QUIZ: False,
        poll.POLL_CORRECT: None,
        poll.POLL_TRANSLATIONS: {},
    }
    value.update(overrides or {})
    return value


def test_settings_keyboard_reflects_the_toggles():
    keyboard = poll._settings_keyboard("de", draft({poll.POLL_MULTIPLE: True}))
    data = [button.callback_data for row in keyboard.inline_keyboard for button in row]
    assert poll.TOGGLE_MULTIPLE in data and poll.PUBLISH_ALL in data

    # Quiz mode adds one button per option to pick the correct answer.
    quiz = poll._settings_keyboard("de", draft({poll.POLL_QUIZ: True, poll.POLL_CORRECT: 1}))
    quiz_data = [button.callback_data for row in quiz.inline_keyboard for button in row]
    assert f"{poll.CORRECT_PREFIX}0" in quiz_data and f"{poll.CORRECT_PREFIX}1" in quiz_data


def test_preview_marks_untranslated_languages():
    text = poll._preview_text(draft({poll.POLL_TRANSLATIONS: {"en": ("Question?", ["A", "B"])}}), "de")
    assert "Frage?" in text
    assert "Question?" in text
    # Every language without a translation is flagged, not silently dropped.
    assert text.count("Übersetzung fehlgeschlagen") == len(LANGUAGES) - 1


@pytest.mark.asyncio
async def test_publish_german_only_sends_one_poll():
    context = SimpleNamespace(
        bot=SimpleNamespace(send_poll=AsyncMock(), send_message=AsyncMock()),
        chat_data={"poll": draft({poll.POLL_QUIZ: True, poll.POLL_CORRECT: 1})},
    )

    with patch.object(poll, "insert_single2", AsyncMock()) as insert:
        await poll.publish_poll(context, 42, "de", all_channels=False)

    context.bot.send_poll.assert_awaited_once()
    kwargs = context.bot.send_poll.await_args.kwargs
    assert kwargs["chat_id"] == GERMAN.channel_id
    assert kwargs["type"] == Poll.QUIZ
    assert kwargs["correct_option_id"] == 1
    insert.assert_awaited_once()


@pytest.mark.asyncio
async def test_publish_all_reports_missing_translations():
    context = SimpleNamespace(
        bot=SimpleNamespace(send_poll=AsyncMock(), send_message=AsyncMock()),
        chat_data={"poll": draft({poll.POLL_TRANSLATIONS: {"en": ("Question?", ["A", "B"])}})},
    )

    with patch.object(poll, "insert_single2", AsyncMock()):
        await poll.publish_poll(context, 42, "de", all_channels=True)

    # German + the one translated language are posted, the rest are reported.
    assert context.bot.send_poll.await_count == 2
    report = context.bot.send_message.await_args.kwargs["text"]
    assert report.count("❌") == len(LANGUAGES) - 1
    assert "✅" in report


@pytest.mark.asyncio
async def test_publish_reports_a_failing_channel():
    bot = SimpleNamespace(send_poll=AsyncMock(side_effect=Exception("nope")), send_message=AsyncMock())
    context = SimpleNamespace(bot=bot, chat_data={"poll": draft()})

    with patch.object(poll, "insert_single2", AsyncMock()):
        await poll.publish_poll(context, 42, "de", all_channels=False)

    assert "nope" in bot.send_message.await_args.kwargs["text"]
