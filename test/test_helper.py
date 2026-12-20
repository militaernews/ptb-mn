"""Unit tests for util.helper."""

from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.asyncio
async def test_delete_removes_the_message_from_job_data():
    from bot.util.helper import delete

    context = MagicMock()
    context.bot.delete_message = AsyncMock()
    context.job.data = {"chat_id": -1001, "msg_id": 5}

    await delete(context)

    context.bot.delete_message.assert_awaited_once_with(-1001, 5)


@pytest.mark.asyncio
async def test_delete_accepts_a_plain_message_id():
    from bot.util.helper import delete

    context = MagicMock()
    context.bot.delete_message = AsyncMock()
    context.job.data = 7

    await delete(context)

    context.bot.delete_message.assert_awaited_once_with(7, 7)
