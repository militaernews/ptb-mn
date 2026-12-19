"""Unit tests for the DB helpers that do not need a live database.

The ``db`` decorator passes the connection through in test mode (pytest is in
sys.modules), so a mocked connection is enough to check the query results the
pipeline hands to Telegram.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from bot.data.db import query_replies


def _conn(fetchrow_result):
    conn = MagicMock()
    conn.fetchrow = AsyncMock(return_value=fetchrow_result)
    return conn


@pytest.mark.asyncio
async def test_query_replies_returns_the_message_id():
    assert await query_replies(400, "en", conn=_conn((401,))) == 401


@pytest.mark.asyncio
async def test_query_replies_returns_none_without_a_match():
    assert await query_replies(400, "en", conn=_conn(None)) is None
