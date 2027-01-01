import asyncio
import logging
from collections import defaultdict
from re import sub, findall
from typing import DefaultDict, Dict, List

from data.db import (insert_single3, insert_single2, query_replies3,
                     get_post_id, query_files, get_post_id2, query_replies4, get_msg_id, get_file_id,
                     update_post)
from data.lang import GERMAN, LANGUAGES
from data.model import Post, PHOTO, VIDEO, ANIMATION
from settings.config import DIVIDER, CHANNEL_SOURCE
from social.twitter import tweet_files
from telegram import (InputMedia, InputMediaAnimation, InputMediaPhoto,
                      InputMediaVideo, MessageEntity, MessageId,
                      Update)
from telegram.constants import MessageLimit
from telegram.error import TelegramError
from telegram.ext import CallbackContext, ContextTypes
from util.dictionary import replace_name
from util.helper import log_error, log_warning, get_tg_file_id, send_text_parts, with_footer
from util.patterns import HASHTAG, WHITESPACE, PATTERN_HTMLTAG
from ptbkit import split_html, truncate_html, visible_length
from util.translation import flag_to_hashtag, translate_message, segment_text

# Tracks the "live" (most recently edited) caption/text for a post that is still being
# distributed across language channels, keyed by the German source message id (single
# posts) or media_group_id (media groups). Posting a single item to ~10 language channels
# means running the translation fallback cascade ~10 times, which can take a while - if the
# original German post is edited while that's still in progress, edit_channel() below can
# only patch languages that have already been posted (they have a msg_id in the DB);
# languages further down the loop would otherwise still go out with the stale caption
# captured when the loop started. edit_channel() updates this dict for any post it finds
# still in flight here, and the loop re-reads it on every iteration instead of using a
# single captured variable.
_live_captions: Dict[int | str, str] = {}

# One lock per post (same key space as _live_captions above), held only around a single
# language's actual translate+send/edit step. Without this, an in-flight distribution loop
# and a just-arrived edit can both be mid-write to the same language channel message at the
# same time (e.g. post_channel_single copying the message for "tr" while edit_channel is
# simultaneously calling edit_message_caption on that same not-yet-fully-inserted message).
# Scoping the lock to one language at a time - rather than the whole loop - means an edit
# only ever waits for the language currently in progress, not the full ~10-language batch.
_post_locks: DefaultDict[int | str, asyncio.Lock] = defaultdict(asyncio.Lock)

# How long to wait after an edit before actually translating and applying it. Editors often
# fix a typo, notice another mistake, and edit again seconds later - without this, every one
# of those edits would independently run the full per-language translation cascade. Any edit
# that arrives while a debounced job for the same post is still pending cancels and replaces
# it, so only the final version in a quick burst gets translated.
EDIT_DEBOUNCE_SECONDS = 3


# TODO: make method more generic
async def post_channel_single(update: Update, context: ContextTypes.DEFAULT_TYPE, de_post_id: int):
    post_id = await get_post_id(update.channel_post)
    original_caption = update.channel_post.caption_html_urled
    file_ids = [get_tg_file_id(update)]

    # Add the German footer immediately, before the (potentially slow) per-language
    # translation loop below, instead of waiting for every other language to be posted.
    try:
        formatted_text = flag_to_hashtag(replace_name(original_caption))
    except Exception as e:
        await log_error("format German caption", context, GERMAN, e, update, )
        formatted_text = original_caption

    try:
        # The footer has priority over the hashtags: when both don't fit, the
        # trailing hashtags are left out instead of the footer.
        caption_with_footer = with_footer(formatted_text, GERMAN.footer, MessageLimit.CAPTION_LENGTH)
        if caption_with_footer is None:
            await log_warning(
                context,
                f"ptb-mn: caption of German post {update.channel_post.message_id} is too long "
                f"for the footer ({visible_length(formatted_text)}/{MessageLimit.CAPTION_LENGTH}) - not edited")
        else:
            await update.channel_post.edit_caption(caption_with_footer)
    except TelegramError as e:
        if not e.message.startswith("Message is not modified"):
            await log_error("edit Post", context, GERMAN, e, update, )
            pass
    except Exception as e:
        await log_error(f"adding footer to post", context, GERMAN.lang_key, e, update, )
        pass

    try:
        tweet_caption = segment_text(flag_to_hashtag(PATTERN_HTMLTAG.sub("", original_caption)))
        await tweet_files(file_ids, context.bot, tweet_caption, GERMAN.lang_key)
        logging.debug(f"-")
    except Exception as e:
        await log_error("tweet DE", context, "Twitter", e, update, )
        pass

    # No room for the footer means no room in any language channel either -
    # skip the (slow) translation loop and report it instead.
    if with_footer(formatted_text, GERMAN.footer, MessageLimit.CAPTION_LENGTH) is None:
        await log_warning(
            context,
            f"ptb-mn: caption of German post {update.channel_post.message_id} is too long to post "
            f"with its footer ({visible_length(formatted_text)}/{MessageLimit.CAPTION_LENGTH}) - not translated")
        await handle_url(update, context)
        return

    _live_captions[update.channel_post.id] = original_caption
    try:
        for lang in LANGUAGES:
            logging.debug(lang)

            reply_id = await query_replies4(update.channel_post, lang.lang_key)  # query_replies3(post_id, lang.lang_key)
            logging.debug(f"--- SINGLE --- {post_id, reply_id, lang.lang_key}")

            current_caption = _live_captions.get(update.channel_post.id, original_caption)

            try:
                async with _post_locks[update.channel_post.id]:
                    caption = f"{await translate_message(lang.lang_key, current_caption, lang.lang_key_deepl, lang_username=lang.username)}"
                    caption_text = f"{caption}{DIVIDER}{lang.footer}"
                    # Media captions are limited to 1024 characters. Rather than
                    # post a fragmented translation, leave this language out and
                    # report it.
                    if visible_length(caption_text) > MessageLimit.CAPTION_LENGTH:
                        await log_warning(
                            context,
                            f"ptb-mn: caption of post {update.channel_post.message_id} is too long for "
                            f"{lang.lang_key} ({visible_length(caption_text)}/{MessageLimit.CAPTION_LENGTH}) "
                            f"- not posted")
                        continue

                    msg_id: MessageId = await update.channel_post.copy(chat_id=lang.channel_id,
                                                                       caption=caption_text,
                                                                       reply_to_message_id=reply_id)
                    logging.debug(f"---------- MSG ID ::::::::: {msg_id}")
                    await insert_single3(msg_id.message_id, reply_id, update.channel_post, lang_key=lang.lang_key,
                                         post_id=de_post_id)

            except  Exception as e:
                await log_error("send single post", context, lang, e, update)
                continue

            try:
                tweet_caption = segment_text(PATTERN_HTMLTAG.sub("", caption))

                await tweet_files(file_ids, context.bot, tweet_caption, lang.lang_key)
            except Exception as e:
                await log_error(f"tweet {lang.lang_key}", context, "Twitter", e, update, )
                pass
    finally:
        _live_captions.pop(update.channel_post.id, None)

    await handle_url(update, context)  # TODO: maybe extend to breaking and media_group


# TODO: make method more generic
async def post_channel_english(update: Update, context: CallbackContext):
    post_id = await insert_single2(update.channel_post)

    if update.channel_post.media_group_id is None:
        await post_channel_single(update, context, post_id)
        return

    for job in context.job_queue.get_jobs_by_name(update.channel_post.media_group_id):
        logging.debug("--- job gone ::::::::")
        job.schedule_removal()

    if update.channel_post.caption is not None:
        try:
            formatted_caption = flag_to_hashtag(update.channel_post.caption_html_urled)
        except Exception as e:
            await log_error("format German caption", context, GERMAN, e, update, )
            formatted_caption = update.channel_post.caption_html_urled

        try:
            # The footer has priority over the hashtags: when both don't fit,
            # the trailing hashtags are left out instead of the footer.
            caption_with_footer = with_footer(formatted_caption, GERMAN.footer, MessageLimit.CAPTION_LENGTH)
            if caption_with_footer is not None:
                await update.channel_post.edit_caption(caption_with_footer)
            else:
                await log_warning(
                    context,
                    f"ptb-mn: album caption of German post {update.channel_post.message_id} is too long "
                    f"for the footer ({visible_length(formatted_caption)}/{MessageLimit.CAPTION_LENGTH}) - not edited")
        except Exception as e:
            await log_error("edit Caption", context, GERMAN, e, update, )

    if update.channel_post.reply_to_message is not None:
        reply_id = update.channel_post.reply_to_message.id
    else:
        reply_id = None

    context.job_queue.run_once(
        share_in_other_channels,
        10,
        reply_id,
        update.channel_post.media_group_id
    )


# TODO: make method more generic
async def share_in_other_channels(context: CallbackContext):
    posts = sorted(await query_files(context.job.name), key=lambda x: x.msg_id)
    logging.debug(posts)
    files: List[InputMedia] = []
    file_ids = []

    original_caption = None

    post: Post
    for post in posts:
        logging.debug(post)

        if original_caption is None and post.text is not None:
            if len(findall(GERMAN.footer, post.text)) == 0:
                original_caption = post.text
            else:
                # todo: make it actually filter out footer
                original_caption = sub(fr"\s*({HASHTAG})*\s*{GERMAN.footer}", "", post.text)

        if post.file_type == PHOTO:
            files.append(InputMediaPhoto(post.file_id, has_spoiler=post.spoiler))
        elif post.file_type == VIDEO:
            files.append(InputMediaVideo(post.file_id, has_spoiler=post.spoiler))
        elif post.file_type == ANIMATION:
            files.append(InputMediaAnimation(post.file_id, has_spoiler=post.spoiler))
        file_ids.append(post.file_id)

    logging.debug("::::::::::: share in other ::::::::::")
    post_id = await get_post_id2(context.job.data)  # not mediagroupid??
    logging.debug(f"------------------------------------------- post_id: {post_id}")

    # No room for the footer means no room in any language channel either -
    # skip the (slow) translation loop and report it instead.
    if with_footer(original_caption or "", GERMAN.footer, MessageLimit.CAPTION_LENGTH) is None:
        await log_warning(
            context,
            f"ptb-mn: album caption {post_id} is too long to post with its footer "
            f"({visible_length(original_caption or '')}/{MessageLimit.CAPTION_LENGTH}) - not translated")
        return

    live_key = context.job.name
    _live_captions[live_key] = original_caption
    try:
        for lang in LANGUAGES:
            current_caption = _live_captions.get(live_key, original_caption)
            try:
                async with _post_locks[live_key]:
                    caption = f"{await translate_message(lang.lang_key, current_caption, lang.lang_key_deepl, lang_username=lang.username)}"
                    logging.debug(f"caption::::::::::: {caption}")
                    caption_text = f"{caption}{DIVIDER}{lang.footer}"
                    # Media captions are limited to 1024 characters. Rather than
                    # post a fragmented translation, leave this language out and
                    # report it.
                    if visible_length(caption_text) > MessageLimit.CAPTION_LENGTH:
                        await log_warning(
                            context,
                            f"ptb-mn: album caption {posts[0].post_id} is too long for "
                            f"{lang.lang_key} ({visible_length(caption_text)}/{MessageLimit.CAPTION_LENGTH}) "
                            f"- not posted")
                        continue
                    with files[0]._unfrozen():
                        files[0].caption = caption_text

                    reply_id = await query_replies3(posts[0].post_id, lang.lang_key)
                    logging.debug(f"------------------------------------------- reply_id: {reply_id}")

                    msgs = await context.bot.send_media_group(
                        chat_id=lang.channel_id,
                        media=files,
                        reply_to_message_id=reply_id
                    )

                    logging.debug(msgs)

                    for index, msg in enumerate(msgs):
                        await insert_single3(msg.id, reply_id, msg, msg.media_group_id, lang_key=lang.lang_key,
                                             post_id=posts[index].post_id)
            except Exception as e:
                await log_error("send media group", context, lang, e)
                continue

            try:
                await tweet_files(file_ids, context.bot,
                                  segment_text(PATTERN_HTMLTAG.sub("", caption)),
                                  lang.lang_key)
            except Exception as e:
                await log_error(f"tweet multiple {lang.lang_key}", context, "Twitter", e)
    finally:
        original_caption = _live_captions.pop(live_key, original_caption)

    logging.debug("----- done -----")

    try:
        await tweet_files(file_ids, context.bot,
                          segment_text(flag_to_hashtag(PATTERN_HTMLTAG.sub("", original_caption))),
                          GERMAN.lang_key)
    except Exception as e:
        await log_error("tweet multiple DE", context, "Twitter", e)


async def edit_channel(update: Update, context: CallbackContext):
    """Debounce entry point: collapse a quick burst of edits into a single translation pass."""
    edited = update.edited_channel_post
    job_name = f"edit-{edited.media_group_id or edited.id}"

    for job in context.job_queue.get_jobs_by_name(job_name):
        job.schedule_removal()

    context.job_queue.run_once(_apply_channel_edit, EDIT_DEBOUNCE_SECONDS, data=update, name=job_name)


async def _apply_channel_edit(context: CallbackContext):
    update: Update = context.job.data
    edited = update.edited_channel_post

    if edited.caption is not None:
        # Raw caption without the bot footer, for the German post itself - the
        # editor's own hashtags must survive the round trip.
        edited_caption = WHITESPACE.sub("", edited.caption_html_urled.replace(GERMAN.footer, ""))
        # The translation input keeps dropping every hashtag (they are re-derived
        # from the flags per language).
        original_caption = WHITESPACE.sub("", HASHTAG.sub("", edited_caption))
    else:
        edited_caption = original_caption = None

    # If this post is still being distributed to the other language channels (single post:
    # keyed by its own id; media group: keyed by media_group_id), push the edit into the
    # shared live-caption store so languages not yet posted pick up the new text instead of
    # the stale one captured when the distribution loop started.
    live_key = edited.media_group_id if edited.media_group_id is not None else edited.id
    if original_caption is not None and live_key in _live_captions:
        _live_captions[live_key] = original_caption
        logging.debug(f"Post {live_key} is still being distributed; queued caption update for remaining languages")

    # Determine the new file from the edited post
    if len(edited.photo) > 0:
        new_file = await edited.photo[-1].get_file()
        input_media = InputMediaPhoto(new_file.file_id)
    elif edited.video is not None:
        # todo: file is too big
        new_file = await edited.video.get_file()
        input_media = InputMediaVideo(new_file.file_id)
    elif edited.animation is not None:
        new_file = await edited.animation.get_file()
        input_media = InputMediaAnimation(new_file.file_id)
    else:
        new_file = None
        input_media = None

    old_file_id = await get_file_id(edited.id)
    file_changed = new_file is not None and old_file_id != new_file.file_id

    truncated: List[str] = []
    for lang in LANGUAGES:
        msg = None

        # The language message is the one sharing this German message's post_id -
        # exact even for album items, and unlike mapping album positions it can't
        # hit the wrong message when one language post failed to publish.
        msg_id = await get_msg_id(edited.id, lang.lang_key)

        if msg_id is None:
            continue

        async with _post_locks[live_key]:
            try:
                if original_caption is not None:
                    translated_text = f"{await translate_message(lang.lang_key, original_caption, lang.lang_key_deepl, lang_username=lang.username)}{DIVIDER}{lang.footer}"
                    # An edit can't add messages for the overflow, so it has to fit.
                    length = visible_length(translated_text)
                    if length > MessageLimit.CAPTION_LENGTH:
                        truncated.append(f"{lang.lang_key} ({length})")
                    translated_text = truncate_html(translated_text, MessageLimit.CAPTION_LENGTH, ellipsis="…")
                else:
                    translated_text = None

                if input_media is not None:
                    with input_media._unfrozen():
                        input_media.caption = translated_text

                msg = await context.bot.edit_message_caption(
                    chat_id=lang.channel_id,
                    message_id=msg_id,
                    caption=translated_text
                )

            except TelegramError as e:
                if not e.message.startswith("Message is not modified"):
                    await log_error("edit Caption", context, lang, e, update)

            if file_changed and input_media is not None and (
                original_caption is None or GERMAN.breaking not in original_caption
            ):
                try:
                    logging.debug(f"- edit file -------------------------------------------------- {input_media}")
                    msg = await context.bot.edit_message_media(
                        input_media,
                        chat_id=lang.channel_id,
                        message_id=msg_id
                    )
                except TelegramError as e:
                    if not e.message.startswith("Message is not modified"):
                        await log_error("edit Media", context, lang, e, update)

            if msg is not None:
                await update_post(msg, lang.lang_key)

    if truncated:
        await log_warning(
            context,
            f"ptb-mn: edit of post {edited.id} had to be truncated to Telegram's caption limit "
            f"for: {', '.join(truncated)}")

    try:
        # not sure if this will cause eternal triggering, hopefully not
        text = None if edited_caption is None else flag_to_hashtag(edited_caption)

        if text is not None:
            # Put the footer back on the German post - the editors remove it
            # before saving an edit (see the editors' manual), and the footer
            # has priority over the hashtags when the caption is tight.
            caption_with_footer = with_footer(text, GERMAN.footer, MessageLimit.CAPTION_LENGTH)
            if caption_with_footer is not None:
                await edited.edit_caption(caption_with_footer)
            else:
                await log_warning(
                    context,
                    f"ptb-mn: German post {edited.id} is too long for the footer "
                    f"({visible_length(text)}/{MessageLimit.CAPTION_LENGTH}) - not edited")

        await update_post(edited)
    except TelegramError as e:
        if not e.message.startswith("Message is not modified"):
            await log_error("edit Post", context, GERMAN, e, update)


async def handle_url(update: Update, context: CallbackContext):
    if update.channel_post.caption is not None:
        entities = update.channel_post.parse_caption_entities(
            [MessageEntity.URL, MessageEntity.TEXT_LINK]
        )
    elif update.channel_post.text is not None:
        entities = update.channel_post.parse_entities(
            [MessageEntity.URL, MessageEntity.TEXT_LINK]
        )
    else:
        return

    logging.debug(entities)

    # TODO: maybe also remove the url/textlink from the initial message?

    if len(entities) == 0:
        return

    link = "folgenden Link" if len(entities) == 1 else "folgende Links"

    # fixme: change to channel_post
    text = (
        f"Öffnen Sie gerne {link}, wenn Sie mehr über die Geschehnisse in "
        f"<a href='https://t.me/militaernews/{update.channel_post.message_id}'>"
        "diesem Post</a> erfahren wollen:"
    )

    for entity, content in entities.items():
        logging.debug(entity)
        text += f"\n\n· "
        if entity.type == "text_link":
            text += f"<a href='{entity.url}'>{content}</a>"
        else:
            text += content

    text += f"\n{GERMAN.footer}"
    logging.debug(text)
    await send_text_parts(context.bot, CHANNEL_SOURCE, split_html(text, MessageLimit.MAX_TEXT_LENGTH))
