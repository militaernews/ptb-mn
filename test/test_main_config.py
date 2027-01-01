"""Runtime config and DB pool tests for ptb-mn."""

from unittest.mock import AsyncMock

from data import db
from main import HANDLED_UPDATE_TYPES


def test_handled_update_types_match_registered_handlers():
    assert HANDLED_UPDATE_TYPES == [
        "message",
        "channel_post",
        "edited_channel_post",
        "callback_query",
        "my_chat_member",
    ]


async def test_db_pool_is_bounded_and_identified(monkeypatch):
    pool = object()
    create_pool = AsyncMock(return_value=pool)
    monkeypatch.setattr(db, "create_pool", create_pool)
    monkeypatch.setattr(db.DBPool, "is_test", classmethod(lambda cls: False))
    monkeypatch.setattr(db.DBPool, "_pool", None)
    monkeypatch.setattr(db.DBPool, "_lock", None)
    try:
        assert await db.DBPool.get_pool() is pool
    finally:
        db.DBPool._pool = None
        db.DBPool._lock = None

    kwargs = create_pool.await_args.kwargs
    assert kwargs["min_size"] == 2
    assert kwargs["max_size"] == 5
    assert kwargs["server_settings"] == {"application_name": "ptb-mn"}


async def test_db_decorator_reuses_an_existing_connection(monkeypatch):
    acquired = []

    class FakeConnection:
        async def __aenter__(self):
            acquired.append(1)
            return "conn"

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(db.DBPool, "is_test", classmethod(lambda cls: False))
    monkeypatch.setattr(db.DBPool, "connection", classmethod(lambda cls: FakeConnection()))

    async def inner(conn=None):
        return conn

    outer = db.db(lambda conn=None: inner(conn=conn))
    assert await db.db(outer)() == "conn"
    assert acquired == [1]
