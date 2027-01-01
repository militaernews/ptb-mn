import logging
import re
import subprocess
from html import escape
from typing import Final, List, Optional

from data.db import PHOTO, VIDEO, ANIMATION
from data.lang import GERMAN, Language
from settings.config import LOG_GROUP, THREAD_ID, ADMINS, MSG_REMOVAL_PERIOD, RES_PATH, DIVIDER
from telegram import Update, File
from telegram.error import TelegramError
from telegram.ext import CallbackContext
from telegram.helpers import mention_html
from ptbkit import visible_length

CHAT_ID: Final[str] = "chat_id"
MSG_ID: Final[str] = "msg_id"
MAX_LOG_MESSAGE_LENGTH: Final[int] = 3900

# A run of hashtags at the very end of a post ("\n\n#Irak #Iran #USA") - the block
# that is left out first when the footer no longer fits.
TRAILING_HASHTAGS: Final[re.Pattern] = re.compile(r"(?:\s*#[^\s#]+)+\s*$")
# A single line made up only of hashtags - the footer sits right under it.
HASHTAG_LINE: Final[re.Pattern] = re.compile(r"(?:#[^\s#]+\s*)+$")


def _with_footer_block(text: str, footer: str) -> str:
    """Append the footer as its own block: right under a hashtag line, but set
    apart from running text by a blank line."""
    separator = DIVIDER if HASHTAG_LINE.match(text.rsplit("\n", 1)[-1].strip()) else DIVIDER + DIVIDER
    return f"{text}{separator}{footer}"


def sanitize_text(text: str = None) -> str:
    # The footer is plain text, not a pattern - escape its punctuation.
    return "" if text is None else re.sub(re.escape(GERMAN.footer), "", text)


def with_footer(text: str, footer: str, limit: int) -> Optional[str]:
    """Append the footer to a caption/text if it fits, dropping trailing hashtags first.

    The footer (subscribe hint) has priority over the hashtags: when text and footer
    together exceed Telegram's limit, the trailing hashtag block is left out so the
    full footer still fits. Returns None when even the text without its hashtags
    leaves no room for the footer - callers keep the post as it is then.
    """
    candidate = _with_footer_block(text, footer)
    if visible_length(candidate) <= limit:
        return candidate

    without_tags = TRAILING_HASHTAGS.sub("", text)
    if without_tags != text:
        candidate = _with_footer_block(without_tags, footer)
        if visible_length(candidate) <= limit:
            return candidate

    return None


def sanitize_hashtag(lang_key: str, text: str) -> str:
    return (
        text.replace(' ', '_' if lang_key in {"fa", "ar"} else '')
        .replace('-', '')
        .replace('.', '')
        .replace("'", "")
    )


def get_caption(update: Update):
    if update.channel_post.caption is not None:
        return update.channel_post.caption_html_urled

    return ""


async def get_file(update: Update) -> File | None:
    if update.channel_post.photo:
        return await update.channel_post.photo[-1].get_file()
    elif update.channel_post.video:
        return await update.channel_post.video.get_file()
    elif update.channel_post.animation:
        return await update.channel_post.animation.get_file()
    return None


async def get_file_type(update: Update):
    if update.channel_post.photo:
        return PHOTO
    elif update.channel_post.video:
        return VIDEO
    elif update.channel_post.animation:
        return ANIMATION
    return None


def get_tg_file_id(update: Update):
    if update.channel_post.photo:
        return update.channel_post.photo[-1].file_id
    elif update.channel_post.video:
        return update.channel_post.video.file_id
    elif update.channel_post.animation:
        return update.channel_post.animation.file_id
    return None


async def delete(context: CallbackContext):
    data = context.job.data
    try:
        if isinstance(data, dict):
            await context.bot.delete_message(data[CHAT_ID], data[MSG_ID])
        elif isinstance(data, (tuple, list)) and len(data) == 2:
            await context.bot.delete_message(data[0], data[1])
        else:
            await context.bot.delete_message(data, data)
    except TelegramError as e:
        logging.debug("Could not delete scheduled message: %s", e)


def remove_reply(func):
    async def wrapper(update: Update, context: CallbackContext, ):
        if not update.message:
            return

        if update.message.text and "@admin" in update.message.text.lower():
            await delete_msg(update)

        replied = update.message.reply_to_message
        if replied is None or replied.from_user is None or replied.from_user.id in ADMINS:
            return

        await func(update, context)

    return wrapper


def remove(func):
    async def wrapper(update: Update, *args, **kwargs):
        await delete_msg(update)

        await func(update, *args, **kwargs)

    return wrapper


def admin_reply(func):
    async def wrapper(update: Update, *args, **kwargs):
        await delete_msg(update)

        message = update.message
        if message is None or message.from_user is None:
            return
        replied = message.reply_to_message
        if (message.from_user.id not in ADMINS or replied is None
                or replied.from_user is None or replied.from_user.id in ADMINS):
            return
        await func(update, *args, **kwargs)

    return wrapper


def admin(func):
    async def wrapper(update: Update, *args, **kwargs):
        await delete_msg(update)

        if update.message is None or update.message.from_user is None or update.message.from_user.id not in ADMINS:
            return
        await func(update, *args, **kwargs)

    return wrapper


@remove
async def reply_html(update: Update, context: CallbackContext, file_name: str, replacement: Optional[str] = None):
    try:
        with open(f"{RES_PATH}/de/{file_name}.html", "r", encoding='utf-8') as f:
            text = f.read()

        if "{}" in text:
            text = re.sub(r"{}", replacement, text)

        if update.message.reply_to_message is not None:
            msg = await update.message.reply_to_message.reply_text(text)
        else:
            msg = await context.bot.send_message(update.message.chat_id, text)

        context.job_queue.run_once(delete, MSG_REMOVAL_PERIOD, {CHAT_ID: msg.chat_id, MSG_ID: msg.message_id})

    except Exception as e:
        logging.error(f"Couldn't read html-file {file_name}: {e}")
        await context.bot.send_message(
            LOG_GROUP,
            f"<b>⚠️ Error when trying to read html-file {file_name}</b>\n<code>{e}</code>\n\n"
            f"<b>Caused by Update</b>\n<code>{update}</code>",
        )


async def reply_photo(update: Update, context: CallbackContext, file_name: str):
    await delete_msg(update)

    try:
        with open(f"{RES_PATH}/img/{file_name}", "rb") as f:
            if update.message.reply_to_message is not None:
                msg = await update.message.reply_to_message.reply_photo(f)
            else:
                msg = await context.bot.send_photo(update.message.chat_id, f)

            context.job_queue.run_once(delete, MSG_REMOVAL_PERIOD,
                                       {CHAT_ID: msg.chat_id, MSG_ID: msg.message_id})

    except Exception as e:
        await context.bot.send_message(
            LOG_GROUP,
            f"<b>⚠️ Error when trying to read photo {file_name}</b>\n<code>{e}</code>\n\n"
            f"<b>Caused by Update</b>\n<code>{update}</code>",
        )


def export_svg(svg: str, filename: str):
    logging.debug(svg)

    input_filename = filename.replace(".png", ".svg")

    with open(input_filename, "w", encoding='utf-8') as f:
        f.write(svg)

    command = fr'./tools/resvg "{input_filename}" "{filename}" --skip-system-fonts --background "#000000" --dpi 300 --font-family "Arial" --use-fonts-dir "./res/fonts"'
    result = subprocess.run(command, stdout=subprocess.PIPE)

    logging.debug(f"RESVG: {result.returncode} - result: {result}")


def mention(update: Update) -> str:
    return mention_html(update.message.reply_to_message.from_user.id,
                        update.message.reply_to_message.from_user.first_name)


async def log_error(action: str, context: CallbackContext, lang: Language | str, e: Exception,
                    update: Optional[Update] = None, ):
    logging.exception(e)
    if isinstance(lang, Language):
        lang = lang.lang_key

    # Escape dynamic content - exception messages and Update reprs can contain
    # "<...>" (e.g. enum reprs like <ChatType.CHANNEL>) that Telegram's HTML
    # parser rejects as an unsupported tag, which used to make this call itself
    # raise and silently swallow the error it was trying to report.
    text = f"<b>⚠️ Error when trying to {action} in Channel {lang}</b>\n\n<code>{escape(str(e))}</code>"

    if update is not None:
        text += f"\n\n<b>Caused by Post</b>\n<code>{escape(repr(update.channel_post))}</code>"

    if len(text) > MAX_LOG_MESSAGE_LENGTH:
        text = text[:MAX_LOG_MESSAGE_LENGTH] + "…</code>"

    thread_id = THREAD_ID or None
    try:
        await context.bot.send_message(LOG_GROUP, text, message_thread_id=thread_id)
    except Exception as send_error:
        logging.error(f"log_error: failed to send error report to LOG_GROUP: {send_error}")
        try:
            await context.bot.send_message(LOG_GROUP, text, parse_mode=None, message_thread_id=thread_id)
        except Exception as fallback_error:
            logging.error(f"log_error: fallback plain-text send also failed: {fallback_error}")


async def log_warning(context: CallbackContext, text: str):
    """Post an operational warning to the bot log topic - best effort, never raises.

    Plain text on purpose: the values interpolated by callers (lengths, ids,
    languages) must not be parsed as HTML.
    """
    logging.warning(text)
    try:
        await context.bot.send_message(LOG_GROUP, f"⚠️ {text}",
                                       parse_mode=None, message_thread_id=THREAD_ID or None)
    except Exception as e:
        logging.error(f"log_warning: failed to send the warning to LOG_GROUP: {e}")


async def send_text_parts(bot, chat_id: int, parts: List[str], reply_to_message_id: Optional[int] = None):
    """Send the overflow of a split caption/text as follow-up messages.

    Each part replies to the previous message so the whole post reads as one
    thread. Returns the sent messages.
    """
    messages = []
    for part in parts:
        message = await bot.send_message(chat_id=chat_id, text=part,
                                        reply_to_message_id=reply_to_message_id)
        messages.append(message)
        reply_to_message_id = message.message_id
    return messages


async def delete_msg(update: Update):
    try:
        if update and update.message:
            await update.message.delete()
    except TelegramError as e:
        logging.warning(f"Needs admin rights: {e}")
    except Exception as e:
        logging.error(f"Error when trying to delete message: {e}")
