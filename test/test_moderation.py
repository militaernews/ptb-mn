"""Unit tests for the @admin moderation actions in the discussion groups."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from telegram import User

from bot.private import moderation


def mention_update(text: str = "@admin bitte", chat_id: int = -1001526741474):
    target = User(id=555, first_name="Spammer", is_bot=False)
    reply = SimpleNamespace(message_id=100, from_user=target)
    message = SimpleNamespace(text=text, chat_id=chat_id, reply_to_message=reply)
    return SimpleNamespace(message=message)


def callback_context(bot=None):
    return SimpleNamespace(bot=bot or SimpleNamespace(
        send_message=AsyncMock(), get_chat_administrators=AsyncMock()))


def test_the_keyboard_carries_the_action_data():
    keyboard = moderation.admin_keyboard(user_id=555, warn_count=2, target_msg_id=100)
    data = [button.callback_data for row in keyboard.inline_keyboard for button in row]

    assert data == ["warn_555_100", "unwarn_555_100", "ban_555_100", moderation.CANCEL]


@pytest.mark.asyncio
async def test_admin_mention_posts_the_action_keyboard():
    update = mention_update()
    context = callback_context()

    with patch.object(moderation, "get_warnings", AsyncMock(return_value=1)):
        await moderation.handle_admin_mention(update, context)

    kwargs = context.bot.send_message.await_args.kwargs
    assert kwargs["chat_id"] == -1001526741474
    assert kwargs["reply_to_message_id"] == 100
    assert "warn_555_100" in str(kwargs["reply_markup"])


@pytest.mark.asyncio
async def test_admin_mention_without_reply_does_nothing():
    update = mention_update()
    update.message.reply_to_message = None
    context = callback_context()

    await moderation.handle_admin_mention(update, context)

    context.bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_warn_button_increments_and_updates_the_message():
    message = SimpleNamespace(chat_id=-1001526741474, edit_text=AsyncMock(), delete=AsyncMock())
    query = SimpleNamespace(message=message, from_user=SimpleNamespace(id=42), data="warn_555_100",
                            answer=AsyncMock())
    update = SimpleNamespace(callback_query=query)
    context = callback_context()

    with (
        patch.object(moderation, "ADMINS", frozenset({42})),
        patch.object(moderation, "increment_warnings", AsyncMock(return_value=2)) as increment,
    ):
        await moderation.admin_action_callback(update, context)

    increment.assert_awaited_once_with(555, -1001526741474)
    assert "2/3" in message.edit_text.await_args.kwargs["text"]


@pytest.mark.asyncio
async def test_non_admin_cannot_press_the_buttons():
    message = SimpleNamespace(chat_id=-1001526741474, edit_text=AsyncMock(), delete=AsyncMock())
    query = SimpleNamespace(message=message, from_user=SimpleNamespace(id=999), data="ban_555_100",
                            answer=AsyncMock())
    update = SimpleNamespace(callback_query=query)
    context = callback_context()
    context.bot.get_chat_administrators.return_value = []

    with (
        patch.object(moderation, "ADMINS", frozenset({42})),
        patch.object(moderation, "increment_warnings", AsyncMock()) as increment,
    ):
        await moderation.admin_action_callback(update, context)

    query.answer.assert_awaited_once()
    assert query.answer.await_args.kwargs["show_alert"] is True
    increment.assert_not_awaited()
    message.edit_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_callback_from_an_unlinked_chat_is_ignored():
    message = SimpleNamespace(chat_id=-1009999999999, edit_text=AsyncMock(), delete=AsyncMock())
    query = SimpleNamespace(message=message, from_user=SimpleNamespace(id=42), data="warn_555_100",
                            answer=AsyncMock())
    update = SimpleNamespace(callback_query=query)
    context = callback_context()

    with patch.object(moderation, "ADMINS", frozenset({42})):
        await moderation.admin_action_callback(update, context)

    query.answer.assert_not_awaited()
    message.edit_text.assert_not_awaited()
