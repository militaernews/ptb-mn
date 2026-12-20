"""/status - a health overview of the posting pipeline for admins.

Shows the state of the translation cascade (Google cooldown, Argos lock,
fallback configuration, cache), the handoff queue and how many posts are
currently being distributed. Deliberately makes no network calls itself.
"""

import time
from datetime import timedelta

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, filters

from channel import common as channel_common
from channel import text as channel_text
from data.db import handoff_get_pending
from settings.config import ADMINS, OLLAMA_HOST, OLLAMA_MODEL, OPENROUTER_API_KEY
from util.translation import argos_busy, google_cooldown_remaining, translation_cache_stats

_STARTED_AT = time.monotonic()


def _uptime() -> str:
    return str(timedelta(seconds=int(time.monotonic() - _STARTED_AT)))


def _cooldown() -> str:
    remaining = google_cooldown_remaining()
    if not remaining:
        return "available"
    return f"cooling down for {timedelta(seconds=int(remaining))}"


def posts_in_flight() -> int:
    return len(channel_common._live_captions) + len(channel_text._live_texts)


async def status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    entries, hits, misses = translation_cache_stats()
    pending = len(await handoff_get_pending())

    lines = [
        "<b>🤖 PTB-MN status</b>",
        f"Uptime: <code>{_uptime()}</code>",
        "",
        "<b>Translation</b>",
        f"• Google Translate: {_cooldown()}",
        f"• Argos Translate: {'busy' if argos_busy() else 'idle'}",
        f"• Ollama fallback: <code>{OLLAMA_MODEL}</code> at <code>{OLLAMA_HOST}</code>",
        f"• OpenRouter fallback: {'configured' if OPENROUTER_API_KEY else 'not configured'}",
        f"• Cache: {entries} entries, {hits} hits / {misses} misses",
        "",
        "<b>Pipeline</b>",
        f"• Posts in flight: {posts_in_flight()}",
        f"• Handoff queue: {pending} pending",
    ]
    await update.message.reply_text("\n".join(lines))


def register_status(application: Application):
    application.add_handler(
        CommandHandler("status", status, filters.Chat(ADMINS) & filters.ChatType.PRIVATE))
