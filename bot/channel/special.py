import logging
import re

from data.db import insert_single2
from data.lang import GERMAN, LANGUAGES
from settings.config import DIVIDER, RES_PATH
from social.twitter import tweet_local_file
from telegram import Update
from telegram.constants import MessageLimit
from telegram.ext import CallbackContext
from util.dictionary import replace_name
from util.helper import log_error, log_warning, send_text_parts
from util.patterns import BREAKING, PATTERN_HTMLTAG
from ptbkit import split_html, visible_length
from util.translation import translate_message, flag_to_hashtag, translate, segment_text

AD_PATTERN = re.compile(r"#werbung", re.IGNORECASE)
INFO_PATTERN = re.compile(r"#info", re.IGNORECASE)


async def breaking_news(update: Update, context: CallbackContext):
    await update.channel_post.delete()

    text = replace_name(re.sub(BREAKING, "", update.channel_post.text_html_urled))
    formatted_text = f"#{GERMAN.breaking} 🚨\n\n{flag_to_hashtag(text)}"
    breaking_photo_path = f"{RES_PATH}/{GERMAN.lang_key}/breaking.png"

    try:
        # todo: reply??
        # The footer needs its own line - glued to the hashtags it reads as part
        # of the last line (and pollutes downstream text analysis).
        parts_de = split_html(f"{formatted_text}{DIVIDER}{GERMAN.footer}", MessageLimit.CAPTION_LENGTH)
        msg_de = await context.bot.send_photo(
            chat_id=GERMAN.channel_id,
            photo=open(breaking_photo_path, "rb"),
            caption=parts_de[0],
        )
        await insert_single2(msg_de)
        await send_text_parts(context.bot, GERMAN.channel_id, parts_de[1:], msg_de.message_id)
    except Exception as e:
        await log_error("send Breaking", context, GERMAN, e, update, )

    for lang in LANGUAGES:
        caption = f"#{lang.breaking} 🚨\n\n{await translate_message(lang.lang_key, text, lang.lang_key_deepl)}"

        path = f"{RES_PATH}/{lang.lang_key}/breaking.png"

        try:
            parts = split_html(f"{caption}{DIVIDER}{lang.footer}", MessageLimit.CAPTION_LENGTH)
            msg = await context.bot.send_photo(chat_id=lang.channel_id, photo=open(path, "rb"),
                                               caption=parts[0])
            await insert_single2(msg, lang.lang_key)
            await send_text_parts(context.bot, lang.channel_id, parts[1:], msg.message_id)

            tweet_caption = segment_text(caption)
            await tweet_local_file(path, tweet_caption, lang.lang_key)
        except Exception as e:
            await log_error("send breaking", context, lang, e, update, )

    try:
        tweet_caption = segment_text(
            f"#{GERMAN.breaking} 🚨\n\n{flag_to_hashtag(re.sub(PATTERN_HTMLTAG, '', update.channel_post.text))}")
        await tweet_local_file(breaking_photo_path, tweet_caption, GERMAN.lang_key)
        logging.info("sent breaking to social")
    except Exception as e:
        await log_error("post breaking", context, "Twitter", e, update, )


async def announcement(update: Update, context: CallbackContext):
    await update.channel_post.delete()

    text = " 📢\n\n" + re.sub(
        re.compile(r"#mitteilung", re.IGNORECASE), "", update.channel_post.text_html_urled
    )

    try:
        parts_de = split_html(f"#MITTEILUNG{text}", MessageLimit.CAPTION_LENGTH)
        msg_de = await context.bot.send_photo(
            chat_id=GERMAN.channel_id,
            photo=open(f"{RES_PATH}/{GERMAN.lang_key}/announce.png", "rb"),
            caption=parts_de[0],
        )
        await insert_single2(msg_de)
        await send_text_parts(context.bot, GERMAN.channel_id, parts_de[1:], msg_de.message_id)
        await msg_de.pin()

    except Exception as e:
        await log_error("send announcement", context, GERMAN, e, update, )

    for lang in LANGUAGES:
        try:
            parts = split_html(
                f"#{lang.announce}{await translate_message(lang.lang_key, text, lang.lang_key_deepl)}",
                MessageLimit.CAPTION_LENGTH,
            )
            msg = await context.bot.send_photo(
                chat_id=lang.channel_id,
                photo=open(f"{RES_PATH}/{lang.lang_key}/announce.png", "rb"),
                caption=parts[0],
            )
            await insert_single2(msg, lang.lang_key)
            await send_text_parts(context.bot, lang.channel_id, parts[1:], msg.message_id)
            await msg.pin()
        except Exception as e:
            await log_error("send announcement", context, lang, e, update, )


async def advertisement(update: Update, context: CallbackContext):
    await update.channel_post.delete()

    text = re.sub(
        AD_PATTERN, "", update.channel_post.text_html_urled
    )

    try:
        parts_de = split_html(f"#{GERMAN.advertise}\n\n{text}", MessageLimit.MAX_TEXT_LENGTH)
        msg_de = await context.bot.send_message(chat_id=GERMAN.channel_id, text=parts_de[0])
        await insert_single2(msg_de)
        await send_text_parts(context.bot, GERMAN.channel_id, parts_de[1:], msg_de.message_id)
        await msg_de.pin()

    except Exception as e:
        await log_error("send advertisement", context, GERMAN, e, update, )

    for lang in LANGUAGES:
        try:
            parts = split_html(
                f"#{lang.advertise}\n\n{await translate(lang.lang_key, text, lang.lang_key_deepl)}",
                MessageLimit.MAX_TEXT_LENGTH,
            )
            msg = await context.bot.send_message(chat_id=lang.channel_id, text=parts[0])
            await insert_single2(msg, lang.lang_key)
            await send_text_parts(context.bot, lang.channel_id, parts[1:], msg.message_id)
            await msg.pin()
        except Exception as e:
            await log_error("send advertisement", context, lang, e, update, )


async def post_info(update: Update, context: CallbackContext):
    logging.info("---- post info ----")
    text = "🔰 MN-Hauptquartier\n\n" + re.sub(
        INFO_PATTERN, "", update.channel_post.caption_html_urled
    )

    try:
        if visible_length(text) <= MessageLimit.CAPTION_LENGTH:
            msg = await update.channel_post.edit_caption(text)
        else:
            # Don't truncate the pinned info post - pin it as it is.
            await log_warning(
                context,
                f"ptb-mn: info post {update.channel_post.message_id} is too long for a caption "
                f"({visible_length(text)}/{MessageLimit.CAPTION_LENGTH}) - pinned without the header")
            msg = update.channel_post
        await msg.pin()
    except Exception as e:
        await log_error("send info", context, GERMAN, e, update, )
