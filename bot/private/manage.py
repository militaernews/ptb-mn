"""Admin maintenance commands for published posts.

Both act on a German channel message id and use the ``posts`` table's
post_id grouping to reach every language copy:

* ``/retry <id>``  deletes the language copies, queues the German post for the
  handoff pipeline again and lets it be republished (useful after translation
  or sending failures - the log group reports the German message id).
* ``/delete <id>`` deletes the post everywhere, German channel included.
"""

import logging

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, filters

from data.db import delete_post_rows, get_post_rows, handoff_enqueue
from data.lang import GERMAN, LANG_DICT
from settings.config import ADMINS


def _message_id(update: Update) -> int | None:
    parts = (update.message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        return None
    return int(parts[1])


async def _delete_copies(context: ContextTypes.DEFAULT_TYPE, rows, include_german: bool) -> tuple[int, int]:
    """Delete the stored messages; returns (deleted, failed)."""
    deleted = failed = 0
    for row in rows:
        if row.lang == GERMAN.lang_key and not include_german:
            continue
        lang = LANG_DICT.get(row.lang)
        if lang is None:
            continue
        try:
            await context.bot.delete_message(chat_id=lang.channel_id, message_id=row.msg_id)
            deleted += 1
        except Exception as e:
            failed += 1
            logging.warning(f"Could not delete {row.lang} message {row.msg_id}: {e}")
    return deleted, failed


async def retry_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Republish a German post to every language channel."""
    message_id = _message_id(update)
    if message_id is None:
        await update.message.reply_text("Usage: /retry <message id of the German post>")
        return

    rows = await get_post_rows(message_id)
    german_rows = [row for row in rows if row.lang == GERMAN.lang_key]
    if not german_rows:
        await update.message.reply_text(f"No stored post with German message id {message_id}.")
        return

    deleted, failed = await _delete_copies(context, rows, include_german=False)
    for row in german_rows:
        await handoff_enqueue(row.msg_id, row.media_group_id)
    removed = await delete_post_rows(message_id)

    report = (f"♻️ Republishing {message_id}: deleted {deleted} language copies"
              + (f", {failed} could not be deleted" if failed else "")
              + f", removed {removed} stored rows, queued {len(german_rows)} German message(s).")
    await update.message.reply_text(report)


async def delete_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Delete a post in every channel it was published to."""
    message_id = _message_id(update)
    if message_id is None:
        await update.message.reply_text("Usage: /delete <message id of the German post>")
        return

    rows = await get_post_rows(message_id)
    if not rows:
        await update.message.reply_text(f"No stored post with German message id {message_id}.")
        return

    deleted, failed = await _delete_copies(context, rows, include_german=True)
    removed = await delete_post_rows(message_id)
    await update.message.reply_text(
        f"🗑 Deleted {deleted} messages"
        + (f" ({failed} failed - check the bot's channel rights)" if failed else "")
        + f", removed {removed} stored rows.")


def register_manage(application: Application):
    admin_private = filters.Chat(ADMINS) & filters.ChatType.PRIVATE
    application.add_handler(CommandHandler("retry", retry_post, admin_private))
    application.add_handler(CommandHandler("delete", delete_post, admin_private))
