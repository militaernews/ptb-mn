import asyncio
import logging
import re
from collections import defaultdict
from typing import DefaultDict, List

from telegram import Update, Message
from telegram.constants import MessageLimit
from telegram.error import TelegramError
from telegram.ext import CallbackContext

from channel.common import handle_url
from data.db import query_replies, insert_single2, update_text, get_msg_id
from data.lang import LANGUAGES, GERMAN
from settings.config import DIVIDER
from social.twitter import tweet_text
from util.helper import sanitize_text, log_error, log_warning
from util.patterns import WHITESPACE, HASHTAG, FLAG_EMOJI
from ptbkit import split_html, truncate_html, visible_length
from util.translation import translate_message, flag_to_hashtag, segment_text

from util.dictionary import replace_name

# See channel/common.py's _live_captions/_post_locks/EDIT_DEBOUNCE_SECONDS for why these
# exist: a text post also goes through a per-language translation loop that can take a
# while, and needs to (a) pick up edits that arrive mid-loop instead of publishing the
# stale text captured at the start, (b) not race an edit's writes against that loop's
# writes to the same language channel message, and (c) collapse a quick burst of edits
# into a single translation pass instead of one per edit.
_live_texts: dict[int, str] = {}
_post_locks: DefaultDict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
EDIT_DEBOUNCE_SECONDS = 3


async def post_channel_text(update: Update, context: CallbackContext):
    text = sanitize_text(update.channel_post.text_html_urled)

    # The language messages share the German post's post_id - get_msg_id() relies
    # on that to find them again when the post is edited later.
    de_post_id = await insert_single2(update.channel_post)

    logging.info(f"original caption::: {text}", )

    try:
        text_ger = flag_to_hashtag(replace_name(text))
    except Exception as e:
        await log_error("format German text", context, GERMAN, e, update, )
        text_ger = text

    # Add the German footer immediately, before the (potentially slow) per-language
    # translation loop below, instead of waiting for every other language to be posted.
    try:
        candidate = text_ger
        if FLAG_EMOJI.search(text):
            candidate += DIVIDER + GERMAN.footer
        if visible_length(candidate) > MessageLimit.MAX_TEXT_LENGTH:
            # Never truncate the German post itself - drop the footer instead,
            # and leave the post alone if even the text alone is too long.
            candidate = text_ger
        if visible_length(candidate) > MessageLimit.MAX_TEXT_LENGTH:
            await log_warning(
                context,
                f"ptb-mn: German text post {update.channel_post.message_id} is too long "
                f"({visible_length(candidate)}/{MessageLimit.MAX_TEXT_LENGTH}) - not edited")
        else:
            await update.channel_post.edit_text(candidate)
    except TelegramError as e:
        if not e.message.startswith("Message is not modified"):
            await log_error("send text", context, GERMAN, e, update, )

    try:
        # Without the language key supply_twitter_instance() can't pick an account.
        await tweet_text(segment_text(text_ger), GERMAN.lang_key)
    except Exception as e:
        await log_error("tweet text DE", context, "Twitter", e, update, )

    _live_texts[update.channel_post.id] = text
    try:
        for lang in LANGUAGES:
            # Reply to the language counterpart of the message the German post
            # replied to - same threading the media path gets from query_replies4.
            reply_id = None
            if update.channel_post.reply_to_message is not None:
                reply_id = await query_replies(update.channel_post.reply_to_message.id, lang.lang_key)

            current_text = _live_texts.get(update.channel_post.id, text)

            try:
                async with _post_locks[update.channel_post.id]:
                    translated = await translate_message(lang.lang_key, current_text, lang.lang_key_deepl,
                                                         lang_username=lang.username)
                    # Telegram rejects text messages over 4096 characters - send
                    # the overflow as follow-up messages instead of losing it.
                    parts = split_html(f"{translated}{DIVIDER}{lang.footer}", MessageLimit.MAX_TEXT_LENGTH)

                    reply = reply_id
                    first: Message | None = None
                    for part in parts:
                        msg: Message = await context.bot.send_message(
                            chat_id=lang.channel_id,
                            text=part,
                            reply_to_message_id=reply
                        )
                        first = first or msg
                        reply = msg.message_id

                    await insert_single2(first, lang.lang_key, post_id=de_post_id)
            except Exception as e:
                await log_error("send text", context, lang, e, update, )
            else:
                try:
                    # Tweet the translation, not the German text, on the language account.
                    await tweet_text(segment_text(translated), lang.lang_key)
                except Exception as e:
                    await log_error(f"tweet text {lang.lang_key}", context, "Twitter", e, update, )
    finally:
        _live_texts.pop(update.channel_post.id, None)

    await handle_url(update, context)  # TODO: maybe extend to breaking and media_group


async def edit_channel_text(update: Update, context: CallbackContext):
    """Debounce entry point: collapse a quick burst of edits into a single translation pass."""
    job_name = f"edit-text-{update.edited_channel_post.id}"

    for job in context.job_queue.get_jobs_by_name(job_name):
        job.schedule_removal()

    context.job_queue.run_once(_apply_channel_edit_text, EDIT_DEBOUNCE_SECONDS, data=update, name=job_name)


async def _apply_channel_edit_text(context: CallbackContext):
    update: Update = context.job.data
    text = replace_name(re.sub(
        WHITESPACE,
        "",
        re.sub(
            HASHTAG,
            "",
            update.edited_channel_post.text_html_urled.replace(GERMAN.footer, ""),
        ),
    ))

    text_ger = flag_to_hashtag(text)
    if FLAG_EMOJI.search(text):
        text_ger += DIVIDER + GERMAN.footer

    if update.edited_channel_post.id in _live_texts:
        _live_texts[update.edited_channel_post.id] = text
        logging.info(
            f"Post {update.edited_channel_post.id} is still being distributed; "
            "queued text update for remaining languages"
        )

    await update_text(update.edited_channel_post.id, text_ger)

    logging.info(f"original caption::: {text}", )

    truncated: List[str] = []
    for lang in LANGUAGES:
        async with _post_locks[update.edited_channel_post.id]:
            try:
                translated_text = f"{await translate_message(lang.lang_key, text, lang.lang_key_deepl, lang_username=lang.username)}{DIVIDER}{lang.footer}"
                # An edit can't add messages for the overflow, so it has to fit.
                if visible_length(translated_text) > MessageLimit.MAX_TEXT_LENGTH:
                    truncated.append(f"{lang.lang_key} ({visible_length(translated_text)})")
                translated_text = truncate_html(translated_text, MessageLimit.MAX_TEXT_LENGTH, ellipsis="…")
                msg_id = await get_msg_id(update.edited_channel_post.id, lang.lang_key)
                await context.bot.edit_message_text(
                    text=translated_text,
                    chat_id=lang.channel_id,
                    message_id=msg_id
                )

                await update_text(msg_id, translated_text, lang.lang_key)
            except TelegramError as e:
                if not e.message.startswith("Message is not modified"):
                    await log_error("edit text", context, lang, e, update, )

    if truncated:
        await log_warning(
            context,
            f"ptb-mn: edit of post {update.edited_channel_post.id} had to be truncated to "
            f"Telegram's text limit for: {', '.join(truncated)}")
