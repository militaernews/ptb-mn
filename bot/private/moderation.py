"""@admin actions in the discussion groups linked to the channels.

Replying to a message with "@admin" posts a warn/unwarn/ban keyboard. The
groups handled here are exactly the ones configured as ``chat_id`` of a
language (or German) channel in ``languages.json``, and only global admins or
admins of that chat may press the buttons.
"""

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import BadRequest
from telegram.ext import (Application, CallbackQueryHandler, ContextTypes,
                          MessageHandler, filters)

from data.db import decrement_warnings, get_warnings, increment_warnings
from data.lang import GERMAN, LANGUAGES
from settings.config import ADMINS, WARN_LIMIT

logger = logging.getLogger(__name__)

# The discussion groups linked to the channels.
DISCUSSION_CHAT_IDS = frozenset(
    chat_id
    for chat_id in [GERMAN.chat_id] + [lang.chat_id for lang in LANGUAGES]
    if chat_id is not None
)

CANCEL = "cancel_admin_action"


def admin_keyboard(user_id: int, warn_count: int, target_msg_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"⚠️ Warn ({warn_count}/{WARN_LIMIT})",
                                 callback_data=f"warn_{user_id}_{target_msg_id}"),
            InlineKeyboardButton("✅ Unwarn", callback_data=f"unwarn_{user_id}_{target_msg_id}"),
        ],
        [
            InlineKeyboardButton("🚫 Ban", callback_data=f"ban_{user_id}_{target_msg_id}"),
            InlineKeyboardButton("❌ Cancel", callback_data=CANCEL),
        ],
    ])


def _action_text(user_id: int, warn_count: int) -> str:
    return (f"🛡️ <b>Admin action</b> for <code>{user_id}</code>\n"
            f"Warnings: {warn_count}/{WARN_LIMIT}")


async def _is_admin(context: ContextTypes.DEFAULT_TYPE, chat_id: int, user_id: int) -> bool:
    if user_id in ADMINS:
        return True
    try:
        chat_admins = await context.bot.get_chat_administrators(chat_id)
    except Exception as e:
        logger.warning(f"Could not load the admins of {chat_id}: {e}")
        return False
    return any(member.user.id == user_id for member in chat_admins)


async def handle_admin_mention(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Show the warn/ban keyboard when an admin request replies to a message."""
    message = update.message
    if not message or not message.text or "@admin" not in message.text.lower():
        return
    if message.reply_to_message is None:
        return
    target = message.reply_to_message.from_user
    if target is None or target.is_bot or target.id in ADMINS:
        return

    warn_count = await get_warnings(target.id, message.chat_id)
    text = _action_text(target.id, warn_count)
    keyboard = admin_keyboard(target.id, warn_count, message.reply_to_message.message_id)

    try:
        await context.bot.send_message(
            chat_id=message.chat_id, text=text, parse_mode="HTML",
            reply_markup=keyboard, reply_to_message_id=message.reply_to_message.message_id)
    except BadRequest:
        # The replied-to message may have been deleted in the meantime.
        await context.bot.send_message(
            chat_id=message.chat_id, text=text, parse_mode="HTML", reply_markup=keyboard)


async def admin_action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handle the warn/unwarn/ban buttons."""
    query = update.callback_query
    message = query.message
    if message is None or message.chat_id not in DISCUSSION_CHAT_IDS:
        return
    if not await _is_admin(context, message.chat_id, query.from_user.id):
        await query.answer("Only admins can do that.", show_alert=True)
        return

    data = query.data or ""
    if data == CANCEL:
        await query.answer("Cancelled.")
        try:
            await message.delete()
        except Exception as e:
            logger.warning(f"Could not delete the admin action message: {e}")
        return

    try:
        action, target_user_id, target_msg_id = data.split("_")
        target_user_id, target_msg_id = int(target_user_id), int(target_msg_id)
    except ValueError:
        await query.answer("Invalid button data.")
        return

    chat_id = message.chat_id
    if action in ("warn", "unwarn"):
        if action == "warn":
            warn_count = await increment_warnings(target_user_id, chat_id)
            await query.answer(f"Warned ({warn_count}/{WARN_LIMIT}).")
        else:
            warn_count = await decrement_warnings(target_user_id, chat_id)
            await query.answer(f"Warnings reduced ({warn_count}/{WARN_LIMIT}).")
        try:
            await message.edit_text(text=_action_text(target_user_id, warn_count),
                                    reply_markup=admin_keyboard(target_user_id, warn_count, target_msg_id))
        except BadRequest as e:
            if not e.message.startswith("Message is not modified"):
                raise
    elif action == "ban":
        try:
            await context.bot.ban_chat_member(chat_id=chat_id, user_id=target_user_id)
        except Exception as e:
            await query.answer(f"Ban failed: {e}", show_alert=True)
            return
        await query.answer("User banned.")
        try:
            await context.bot.delete_message(chat_id=chat_id, message_id=target_msg_id)
        except Exception as e:
            logger.warning(f"Could not delete the banned user's message {target_msg_id}: {e}")
        try:
            await message.delete()
        except Exception as e:
            logger.warning(f"Could not delete the admin action message: {e}")


def register_moderation(application: Application):
    if not DISCUSSION_CHAT_IDS:
        return
    application.add_handler(MessageHandler(
        filters.Chat(DISCUSSION_CHAT_IDS) & filters.TEXT & ~filters.COMMAND,
        handle_admin_mention))
    application.add_handler(CallbackQueryHandler(
        admin_action_callback,
        pattern=rf"^(?:warn|unwarn|ban)_\d+_\d+$|^{CANCEL}$"))
