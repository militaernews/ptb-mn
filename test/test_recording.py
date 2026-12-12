"""channel.recording: every GERMAN channel post lands in main_posts."""

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

BOT = Path(__file__).resolve().parents[1] / "bot"
if not BOT.exists():
    BOT = Path("/app")
sys.path.insert(0, str(BOT))

from channel import recording  # noqa: E402


def post(message_id, text=None, caption=None):
    return SimpleNamespace(channel_post=SimpleNamespace(
        message_id=message_id, text=text, caption=caption, date="2026-12-12T12:00:00+00:00"))


def test_records_text_and_caption(monkeypatch):
    stored = []

    async def fake_record(message_id, text, posted_at):
        stored.append((message_id, text))

    monkeypatch.setattr(recording, "record_main_post", fake_record)
    asyncio.run(recording.record(post(1, text="hello"), None))
    asyncio.run(recording.record(post(2, caption="cap"), None))
    asyncio.run(recording.record(post(3), None))  # nothing to compare -> skipped
    assert stored == [(1, "hello"), (2, "cap")]


def test_a_storage_failure_never_breaks_posting(monkeypatch):
    async def broken(*args):
        raise RuntimeError("db down")

    monkeypatch.setattr(recording, "record_main_post", broken)
    asyncio.run(recording.record(post(1, text="hi"), None))  # must not raise
