"""Unit tests for the /status admin command."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from bot.private import status


def update():
    return SimpleNamespace(message=SimpleNamespace(reply_text=AsyncMock()))


@pytest.mark.asyncio
async def test_status_reports_translation_cache_and_queue():
    sent = update()

    with (
        patch.object(status, "handoff_get_pending", AsyncMock(return_value=[{"message_id": 1}, {"message_id": 2}])),
        patch.object(status, "google_cooldown_remaining", return_value=0.0),
        patch.object(status, "argos_busy", return_value=False),
        patch.object(status, "translation_cache_stats", return_value=(3, 4, 5)),
        patch.object(status, "posts_in_flight", return_value=2),
    ):
        await status.status(sent, SimpleNamespace())

    text = sent.message.reply_text.await_args.args[0]
    assert "Uptime" in text
    assert "Google Translate: available" in text
    assert "Argos Translate: idle" in text
    assert "Cache: 3 entries, 4 hits / 5 misses" in text
    assert "Handoff queue: 2 pending" in text
    assert "Posts in flight: 2" in text


def test_cooldown_formatting(monkeypatch):
    monkeypatch.setattr(status, "google_cooldown_remaining", lambda: 0.0)
    assert status._cooldown() == "available"

    monkeypatch.setattr(status, "google_cooldown_remaining", lambda: 125.0)
    assert status._cooldown() == "cooling down for 0:02:05"
