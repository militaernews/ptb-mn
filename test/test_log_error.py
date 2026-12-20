import os
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram.error import BadRequest


@pytest.fixture(autouse=True)
def mock_env_vars():
    with patch.dict(os.environ, {"DEEPL": "mock_deepl_key"}):
        yield


@pytest.mark.asyncio
async def test_log_error_escapes_html_breaking_content():
    from bot.util.helper import log_error

    context = MagicMock()
    context.bot.send_message = AsyncMock()

    # A raw exception message/update repr containing "<...>" (e.g. an enum
    # repr like <ChatType.CHANNEL>) used to make the diagnostic HTML message
    # itself unparsable by Telegram, causing log_error to raise and swallow
    # the very error it was trying to report.
    error = Exception("boom <ChatType.CHANNEL: 'channel'>")

    await log_error("do a thing", context, "en", error)

    context.bot.send_message.assert_called_once()
    _, kwargs = context.bot.send_message.call_args
    sent_text = context.bot.send_message.call_args.args[1]
    assert "&lt;ChatType.CHANNEL" in sent_text
    assert "<ChatType.CHANNEL" not in sent_text


@pytest.mark.asyncio
async def test_log_error_never_raises_when_telegram_rejects_the_message():
    from bot.util.helper import log_error

    context = MagicMock()
    context.bot.send_message = AsyncMock(
        side_effect=[BadRequest("Can't parse entities"), None]
    )

    # Should not raise even though the first send attempt fails.
    await log_error("do a thing", context, "en", Exception("boom"))

    assert context.bot.send_message.call_count == 2


@pytest.mark.asyncio
async def test_log_error_targets_the_log_group_topic():
    from bot.settings.config import LOG_GROUP, THREAD_ID
    from bot.util.helper import log_error

    context = MagicMock()
    context.bot.send_message = AsyncMock()

    await log_error("do a thing", context, "en", Exception("boom"))

    args, kwargs = context.bot.send_message.call_args
    assert args[0] == LOG_GROUP
    assert kwargs["message_thread_id"] == THREAD_ID


@pytest.mark.asyncio
async def test_send_text_parts_chains_replies():
    from types import SimpleNamespace

    from bot.util.helper import send_text_parts

    bot = MagicMock()
    sent = [SimpleNamespace(message_id=11), SimpleNamespace(message_id=12)]
    bot.send_message = AsyncMock(side_effect=sent)

    result = await send_text_parts(bot, -100123456789, ["first", "second"], reply_to_message_id=10)

    assert result == sent
    assert [call.kwargs["reply_to_message_id"] for call in bot.send_message.call_args_list] == [10, 11]
    assert [call.kwargs["text"] for call in bot.send_message.call_args_list] == ["first", "second"]


@pytest.mark.asyncio
async def test_log_warning_posts_to_the_log_group_topic():
    from bot.settings.config import LOG_GROUP, THREAD_ID
    from bot.util.helper import log_warning

    context = MagicMock()
    context.bot.send_message = AsyncMock()

    await log_warning(context, "caption too long")

    args, kwargs = context.bot.send_message.call_args
    assert args[0] == LOG_GROUP
    assert "caption too long" in args[1]
    # Plain text: the interpolated ids and lengths must not be parsed as HTML.
    assert kwargs["parse_mode"] is None
    assert kwargs["message_thread_id"] == THREAD_ID


@pytest.mark.asyncio
async def test_log_warning_never_raises_when_telegram_rejects_the_message():
    from bot.util.helper import log_warning

    context = MagicMock()
    context.bot.send_message = AsyncMock(side_effect=BadRequest("nope"))

    await log_warning(context, "boom")  # must not raise
