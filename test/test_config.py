"""Unit tests for the config helpers."""

from bot.settings.config import log_group_chat_id


def test_bare_supergroup_id_gets_the_100_prefix():
    assert log_group_chat_id(1338514957) == -1001338514957


def test_full_chat_id_is_left_alone():
    assert log_group_chat_id(-1001338514957) == -1001338514957
    assert log_group_chat_id(-1001739784948) == -1001739784948


def test_other_negative_ids_are_left_alone():
    # e.g. a channel id or a plain group id
    assert log_group_chat_id(-1001258430463) == -1001258430463
    assert log_group_chat_id(-42) == -42
