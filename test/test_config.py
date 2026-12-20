"""Unit tests for the config wiring."""

from ptbkit import chat_id

from bot.settings.config import LOG_GROUP, LOG_GROUP_ID


def test_log_group_is_normalized_to_a_chat_id():
    # chat_id() itself is tested in ptb-kit; this checks the bot wires it up.
    assert LOG_GROUP == chat_id(LOG_GROUP_ID)
    assert LOG_GROUP < 0
