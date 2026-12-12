"""Record every post published to the GERMAN channel.

ptb-suggest's topic dedup needs to know what the main channel already covered,
but a bot cannot read channel history - so this bot, which receives every post
as an update, writes them into `main_posts` in the shared database.
"""

import logging

from telegram import Update
from telegram.ext import ContextTypes

from data.db import record_main_post

logger = logging.getLogger(__name__)


async def record(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.channel_post
    if not message:
        return
    text = message.text or message.caption
    if not text:
        return
    try:
        await record_main_post(message.message_id, text, message.date)
    except Exception as e:
        # Recording is a side service: it must never break the posting pipeline.
        logger.warning(f"[recording] Could not record main post {message.message_id}: {e}")
