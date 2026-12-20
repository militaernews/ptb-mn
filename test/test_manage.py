"""Unit tests for the /retry and /delete admin commands."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from bot.data.lang import LANG_DICT
from bot.data.model import Post
from bot.private import manage


def update_with(text: str):
    return SimpleNamespace(message=SimpleNamespace(text=text, reply_text=AsyncMock()))


def context():
    return SimpleNamespace(bot=SimpleNamespace(delete_message=AsyncMock()))


def post(lang: str, msg_id: int, post_id: int = 1, media_group_id: str = None) -> Post:
    return Post(post_id=post_id, lang=lang, msg_id=msg_id, reply_id=None, file_type=None,
                file_id=None, text="Text", media_group_id=media_group_id)


@pytest.mark.asyncio
async def test_retry_deletes_the_copies_and_queues_the_german_post():
    rows = [post("de", 10), post("en", 11), post("tr", 12)]
    update, ctx = update_with("/retry 10"), context()

    with (
        patch.object(manage, "get_post_rows", AsyncMock(return_value=rows)),
        patch.object(manage, "handoff_enqueue", AsyncMock()) as enqueue,
        patch.object(manage, "delete_post_rows", AsyncMock(return_value=3)),
    ):
        await manage.retry_post(update, ctx)

    deleted_chats = {call.kwargs["chat_id"] for call in ctx.bot.delete_message.await_args_list}
    assert deleted_chats == {LANG_DICT["en"].channel_id, LANG_DICT["tr"].channel_id}
    enqueue.assert_awaited_once_with(10, None)
    report = update.message.reply_text.await_args.args[0]
    assert "Republishing 10" in report and "deleted 2 language copies" in report


@pytest.mark.asyncio
async def test_retry_queues_every_album_item():
    rows = [post("de", 10, post_id=1, media_group_id="mg"), post("de", 11, post_id=2, media_group_id="mg")]
    update, ctx = update_with("/retry 10"), context()

    with (
        patch.object(manage, "get_post_rows", AsyncMock(return_value=rows)),
        patch.object(manage, "handoff_enqueue", AsyncMock()) as enqueue,
        patch.object(manage, "delete_post_rows", AsyncMock(return_value=2)),
    ):
        await manage.retry_post(update, ctx)

    assert [call.args for call in enqueue.await_args_list] == [(10, "mg"), (11, "mg")]


@pytest.mark.asyncio
async def test_delete_removes_the_post_everywhere_including_german():
    rows = [post("de", 10), post("en", 11)]
    update, ctx = update_with("/delete 10"), context()

    with (
        patch.object(manage, "get_post_rows", AsyncMock(return_value=rows)),
        patch.object(manage, "delete_post_rows", AsyncMock(return_value=2)),
    ):
        await manage.delete_post(update, ctx)

    deleted_chats = {call.kwargs["chat_id"] for call in ctx.bot.delete_message.await_args_list}
    assert deleted_chats == {LANG_DICT["de"].channel_id, LANG_DICT["en"].channel_id}
    assert "Deleted 2 messages" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_unknown_post_and_missing_argument_are_reported():
    update, ctx = update_with("/retry 999"), context()
    with (
        patch.object(manage, "get_post_rows", AsyncMock(return_value=[])),
        patch.object(manage, "handoff_enqueue", AsyncMock()) as enqueue,
    ):
        await manage.retry_post(update, ctx)
    enqueue.assert_not_awaited()
    assert "No stored post" in update.message.reply_text.await_args.args[0]

    update, ctx = update_with("/retry"), context()
    with patch.object(manage, "get_post_rows", AsyncMock()) as get_rows:
        await manage.retry_post(update, ctx)
    get_rows.assert_not_awaited()
    assert "Usage" in update.message.reply_text.await_args.args[0]


@pytest.mark.asyncio
async def test_a_failed_deletion_is_counted_not_fatal():
    rows = [post("de", 10), post("en", 11)]
    update, ctx = update_with("/retry 10"), context()
    ctx.bot.delete_message.side_effect = Exception("no rights")

    with (
        patch.object(manage, "get_post_rows", AsyncMock(return_value=rows)),
        patch.object(manage, "handoff_enqueue", AsyncMock()),
        patch.object(manage, "delete_post_rows", AsyncMock(return_value=2)),
    ):
        await manage.retry_post(update, ctx)

    assert "1 could not be deleted" in update.message.reply_text.await_args.args[0]
