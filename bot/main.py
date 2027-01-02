import logging
import asyncio
import re
from datetime import datetime

from ptbkit import setup_logging
from telegram import LinkPreviewOptions
from telegram.constants import ParseMode
from telegram.ext import MessageHandler, Defaults, ApplicationBuilder, filters, CommandHandler, PicklePersistence, \
    Application
from telegram.request import HTTPXRequest

from channel.common import edit_channel, post_channel_english
from channel.handoff import register_handoff
from channel.recording import record
from channel.special import breaking_news, announcement, post_info, advertisement
from channel.text import edit_channel_text, post_channel_text
from data.lang import GERMAN
from data.db import init_db
from private.advertisement import register_advertisement
from private.lexicon import register_lexicon
from private.manage import register_manage
from private.moderation import register_moderation
from private.poll import register_poll
from private.promo import register_promo
from private.setup import set_cmd
from private.start import register_start
from private.status import register_status
from private.synthesize import register_synthesize
from private.video_downloader import register_video_downloader
from settings.config import ADMINS, TOKEN, CONTAINER
from util.argos_setup import install_argos_models
from ptbkit.flood import FloodSafeBot
from util.patterns import ADVERTISEMENT_PATTERN, ANNOUNCEMENT_PATTERN, BREAKING_PATTERN, INFO_PATTERN
from util.reporting import REPORTER


def add_logging():
    # Outside containers the log also goes to a file per run
    log_file = None if CONTAINER else f"../logs/{datetime.now().strftime('%Y-%m-%d/%H-%M-%S')}.log"
    setup_logging(file=log_file)


HANDLED_UPDATE_TYPES = [
    "message",
    "channel_post",
    "edited_channel_post",
    "callback_query",
    "my_chat_member",
]


def register_news(application: Application):
    """Register handlers for the core posting pipeline."""
    media = (filters.PHOTO | filters.VIDEO | filters.ANIMATION)
    news_post = filters.UpdateType.CHANNEL_POST & filters.Chat(chat_id=GERMAN.channel_id) & ~filters.FORWARDED

    # Handle posts with INFO pattern (special formatting)
    application.add_handler(
        MessageHandler(news_post & media & filters.CaptionRegex(INFO_PATTERN), post_info))

    # Handle media posts (photos/videos) - translate and post to other languages
    application.add_handler(MessageHandler(news_post & media, post_channel_english))

    # Handle breaking news posts
    application.add_handler(MessageHandler(news_post & filters.TEXT & filters.Regex(BREAKING_PATTERN),
                                           breaking_news))
    
    # Handle announcement posts
    application.add_handler(MessageHandler(news_post & filters.TEXT & filters.Regex(ANNOUNCEMENT_PATTERN),
                                           announcement))
    
    # Handle advertisement posts
    application.add_handler(
        MessageHandler(news_post & filters.TEXT & filters.Regex(ADVERTISEMENT_PATTERN), advertisement))
    
    # Handle regular text posts
    application.add_handler(MessageHandler(news_post & filters.TEXT, post_channel_text))

    # Handle edited posts - sync changes across language channels. Posts carrying
    # hashtags are edits like any other (news posts almost always end in hashtags);
    # only the special bot-authored formats are excluded.
    news_edited = filters.UpdateType.EDITED_CHANNEL_POST & filters.Chat(
        chat_id=GERMAN.channel_id) & ~filters.CaptionRegex(
        re.compile(r"🔰 MN-Hauptquartier|MN-Team", re.IGNORECASE))

    application.add_handler(MessageHandler(news_edited & media, edit_channel))
    application.add_handler(MessageHandler(news_edited & filters.TEXT, edit_channel_text))

    # Record every GERMAN channel post for ptb-suggest's topic dedup. Own handler
    # group: it must run alongside the handlers above, not instead of them.
    application.add_handler(
        MessageHandler(news_post, record),
        group=99,
    )


def run_init_db():
    # Python 3.14 no longer creates a current event loop on demand, so do it
    # explicitly when there is none; run_polling then reuses that same loop.
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    if loop.is_running():
        loop.create_task(init_db())
    else:
        loop.run_until_complete(init_db())


def main():
    # A custom bot: FloodSafeBot waits out Telegram flood limits on every API
    # call. The request settings the builder used to take have to move here.
    bot = FloodSafeBot(
        token=TOKEN,
        request=HTTPXRequest(read_timeout=50),
        get_updates_request=HTTPXRequest(read_timeout=50),
        defaults=Defaults(parse_mode=ParseMode.HTML,
                          link_preview_options=LinkPreviewOptions(is_disabled=True)),
    )
    application = (ApplicationBuilder().bot(bot)
                   .persistence(PicklePersistence(filepath="persistence"))
                   .build())

    # Admin command for setting up custom commands
    application.add_handler(CommandHandler("set_cmd", set_cmd, filters.Chat(ADMINS)))

    # Register core posting pipeline handlers
    register_news(application)

    # Admin tools: /status, /retry, /delete and /add_poll in private chats
    register_status(application)
    register_manage(application)
    register_poll(application)

    # Moderation (@admin warn/ban actions) in the linked discussion groups
    register_moderation(application)

    # Run the same pipeline for GERMAN-channel posts made by other bots (ptb-suggest)
    register_handoff(application)

    # Register advertisement and promo handlers
    register_advertisement(application)
    register_promo(application)

    # Register plain /start (registered after register_promo so the
    # "/start promo_xx" deep-link regex above still takes precedence) and the
    # my_chat_member handler that reports missing channel permissions.
    register_start(application)

    # /lexikon explains pro-Russian and pro-Ukrainian war-rhetoric terms
    register_lexicon(application)

    register_video_downloader(application)

    # Combine multiple text/media sources into one post, publish directly to the channel
    register_synthesize(application)

    # Error handler - logs to both console and the log group topic
    application.add_error_handler(REPORTER.handler())

    # Ensure the offline Argos Translate fallback models are installed in the
    # mounted model volume (no-op if they are already there)
    try:
        install_argos_models()
    except Exception as e:
        logging.error(f"Could not ensure Argos Translate language packages are installed: {e}")

    # Initialize database schema
    try:
        run_init_db()
    except Exception as e:
        logging.error(f"Could not initialize database: {e}")

    logging.info("### PTB-MN (Posting Pipeline) RUNNING ###")

    application.run_polling(poll_interval=1, drop_pending_updates=False,
                            allowed_updates=HANDLED_UPDATE_TYPES)


if __name__ == "__main__":
    add_logging()
    main()
