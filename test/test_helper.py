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


def test_with_footer_keeps_everything_when_it_fits():
    from bot.util.helper import with_footer

    assert with_footer("Kurze Meldung", "Abonnieren", 100) == "Kurze Meldung\n\nAbonnieren"


def test_with_footer_sits_right_under_a_hashtag_line():
    from bot.util.helper import with_footer

    assert with_footer("Meldung\n#Irak #Iran", "Abonnieren", 100) == "Meldung\n#Irak #Iran\nAbonnieren"


def test_with_footer_drops_trailing_hashtags_to_keep_the_footer():
    from bot.util.helper import with_footer

    text = "x" * 970 + "\n\n#Irak #Iran #USA"
    footer = "y" * 48
    # text + footer is over the limit, but without the hashtags it fits.
    assert with_footer(text, footer, 1024) == "x" * 970 + "\n\n" + footer


def test_with_footer_gives_up_when_even_the_plain_text_is_too_long():
    from bot.util.helper import with_footer

    assert with_footer("x" * 1000 + "\n\n#tag", "y" * 48, 1024) is None


def test_with_footer_keeps_hashtags_that_are_not_at_the_end():
    from bot.util.helper import with_footer

    assert with_footer("#tag " + "x" * 1000, "y" * 48, 1024) is None
