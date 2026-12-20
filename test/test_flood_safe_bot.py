"""Unit tests for util.flood_safe_bot."""

from unittest.mock import AsyncMock, patch

import pytest
from telegram.error import RetryAfter
from telegram.ext import ExtBot

from bot.util.flood_safe_bot import FloodSafeBot, retry_on_flood


@pytest.mark.asyncio
async def test_a_successful_call_is_not_retried():
    call = AsyncMock(return_value="ok")

    assert await retry_on_flood(call, 1, key="value") == "ok"
    call.assert_awaited_once_with(1, key="value")


@pytest.mark.asyncio
async def test_flood_wait_is_slept_through_and_retried():
    call = AsyncMock(side_effect=[RetryAfter(retry_after=7), "ok"])

    with patch("asyncio.sleep", AsyncMock()) as sleep:
        assert await retry_on_flood(call) == "ok"

    sleep.assert_awaited_once_with(8)
    assert call.await_count == 2


@pytest.mark.asyncio
async def test_a_permanent_flood_limit_still_fails():
    call = AsyncMock(side_effect=RetryAfter(retry_after=1))

    with patch("asyncio.sleep", AsyncMock()):
        with pytest.raises(RetryAfter):
            await retry_on_flood(call, attempts=3)

    assert call.await_count == 3


@pytest.mark.asyncio
async def test_flood_safe_bot_retries_its_api_requests():
    bot = FloodSafeBot(token="0:test")
    request = AsyncMock(side_effect=[RetryAfter(retry_after=0), {"ok": "response"}])

    with patch.object(ExtBot, "_do_post", request), patch("asyncio.sleep", AsyncMock()):
        result = await bot._do_post("sendMessage", {"chat_id": 1})

    assert result == {"ok": "response"}
    assert request.await_count == 2
