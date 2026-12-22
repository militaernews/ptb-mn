"""End-to-end tests for the channel posting pipeline.

A real ``Application`` dispatches real ``Update`` objects through the handlers
registered by ``register_news``; only the Telegram HTTP layer (a recording
``Bot`` subclass), the database and the external services (translation,
Twitter) are faked. This covers the wiring that unit tests can't: which chats
get which message, how long captions are split, and where errors are reported.
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from telegram import Update
from telegram.constants import MessageLimit, ParseMode
from telegram.error import RetryAfter
from telegram.ext import ApplicationBuilder, Defaults

# Import the bot the way it runs in production (python -m bot.main / python main.py
# from the bot directory) - mixing `bot.channel.common` with `channel.common`
# would create two module instances and patching one wouldn't affect the other.
BOT = os.path.join(os.path.dirname(__file__), "..", "bot")
sys.path.insert(0, BOT)

from channel import common, special, text as text_channel  # noqa: E402
from data.lang import GERMAN, LANGUAGES  # noqa: E402
from data.model import PHOTO, Post  # noqa: E402
from main import register_news  # noqa: E402
from settings.config import LOG_GROUP, THREAD_ID  # noqa: E402
from ptbkit.flood import FloodSafeBot  # noqa: E402
from ptbkit import visible_length  # noqa: E402


class FakeBot(FloodSafeBot):
    """A FloodSafeBot whose network is replaced: it records every API call and
    answers with plausible Telegram responses, so the real PTB machinery - and
    the real flood-wait retry - runs."""

    def __init__(self, flood_on: str | None = None):
        super().__init__(token="0:test", defaults=Defaults(parse_mode=ParseMode.HTML))
        # TelegramObject only allows underscore attributes after freezing.
        self._calls = []
        self._next_message_id = 1000
        self._flood_on = flood_on
        self._attempts = {}

    @property
    def calls(self):
        return self._calls

    @property
    def attempts(self):
        return self._attempts

    def _new_id(self) -> int:
        self._next_message_id += 1
        return self._next_message_id

    def _message(self, data) -> dict:
        message = {
            "message_id": self._new_id(),
            "date": 0,
            "chat": {"id": int(data.get("chat_id", -1)), "type": "channel", "title": "Test"},
        }
        if data.get("text") is not None:
            message["text"] = data["text"]
        if data.get("caption") is not None:
            message["caption"] = data["caption"]
        return message

    async def _post_once(self, endpoint, data, **kwargs):
        self._attempts[endpoint] = self._attempts.get(endpoint, 0) + 1
        if self._flood_on == endpoint and self._attempts[endpoint] == 1:
            raise RetryAfter(retry_after=0)
        data = dict(data)
        self.calls.append(SimpleNamespace(endpoint=endpoint, data=data))

        if endpoint == "getMe":
            return {"id": 1, "is_bot": True, "first_name": "Test", "username": "testbot",
                    "can_join_groups": True, "can_read_all_group_messages": False,
                    "supports_inline_queries": False}
        if endpoint == "answerCallbackQuery":
            return True
        if endpoint == "editMessageReplyMarkup":
            return True
        if endpoint == "sendPoll":
            return {**self._message(data), "poll": {
                "id": "1", "question": data["question"],
                "options": [{"text": option.text, "voter_count": 0, "persistent_id": str(i)}
                            for i, option in enumerate(data["options"])],
                "total_voter_count": 0, "is_closed": False, "is_anonymous": True,
                "type": data.get("type", "regular"), "allows_multiple_answers": False,
                "allows_revoting": False, "members_only": False}}
        if endpoint in {"sendMessage", "sendPhoto", "sendVideo", "sendAnimation",
                        "editMessageText", "editMessageCaption"}:
            return self._message(data)
        if endpoint == "copyMessage":
            return {"message_id": self._new_id()}
        if endpoint == "getFile":
            return {"file_id": data["file_id"], "file_unique_id": "u1", "file_size": 1}
        if endpoint == "sendMediaGroup":
            return [self._message(data) for _ in data.get("media", [])]
        if endpoint in {"deleteMessage", "pinChatMessage", "unpinChatMessage"}:
            return True
        raise AssertionError(f"unexpected Telegram API call: {endpoint}")

    def calls_to(self, endpoint):
        return [call.data for call in self.calls if call.endpoint == endpoint]


def photo_post(caption: str, message_id: int = 500) -> dict:
    return {
        "message_id": message_id,
        "date": 1700000000,
        "chat": {"id": GERMAN.channel_id, "type": "channel", "title": "MN"},
        "photo": [{"file_id": "photo-1", "file_unique_id": "u1", "width": 100, "height": 100}],
        "caption": caption,
    }


def text_post(text: str, message_id: int = 501) -> dict:
    return {
        "message_id": message_id,
        "date": 1700000000,
        "chat": {"id": GERMAN.channel_id, "type": "channel", "title": "MN"},
        "text": text,
    }


async def make_application(bot: FakeBot):
    app = ApplicationBuilder().bot(bot).build()
    await app.initialize()
    register_news(app)
    return app


@pytest.fixture
async def application():
    bot = FakeBot()
    app = await make_application(bot)
    try:
        yield app, bot
    finally:
        await app.shutdown()


async def dispatch(app, post: dict):
    await app.process_update(Update.de_json({"update_id": 1, "channel_post": post}, app.bot))


async def dispatch_update(app, payload: dict):
    await app.process_update(Update.de_json({"update_id": 2, **payload}, app.bot))


def private_message(message_id: int, text: str, user_id: int = 42) -> dict:
    message = {"message_id": message_id, "date": 1700000000,
               "chat": {"id": user_id, "type": "private", "first_name": "Admin"},
               "from": {"id": user_id, "is_bot": False, "first_name": "Admin"},
               "text": text}
    if text.startswith("/"):
        # PTB recognises commands by their bot_command entity, not the text.
        message["entities"] = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}]
    return {"message": message}


@pytest.fixture
def media_deps():
    """Fake DB + Twitter for the single-media path; translation echoes a marker."""
    with (
        patch.object(common, "get_post_id", AsyncMock(return_value=42)),
        patch.object(common, "query_replies4", AsyncMock(return_value=None)),
        patch.object(common, "insert_single3", AsyncMock(return_value=42)) as insert,
        patch.object(common, "insert_single2", AsyncMock(return_value=42)),
        patch.object(common, "tweet_files", AsyncMock()) as tweet,
        patch("channel.recording.record_main_post", AsyncMock()),
        patch.object(common, "translate_message",
                     AsyncMock(side_effect=lambda lang, text, *a, **k: f"[{lang}] {text}")) as translate,
    ):
        yield SimpleNamespace(insert=insert, tweet=tweet, translate=translate)


@pytest.mark.asyncio
async def test_short_media_post_is_copied_to_every_language(application, media_deps):
    app, bot = application

    await dispatch(app, photo_post("Kurze Meldung aus dem Kanal."))

    copies = bot.calls_to("copyMessage")
    assert len(copies) == len(LANGUAGES)
    for copy, lang in zip(copies, LANGUAGES):
        assert copy["chat_id"] == lang.channel_id
        assert "Kurze Meldung aus dem Kanal." in copy["caption"]
        assert visible_length(copy["caption"]) <= MessageLimit.CAPTION_LENGTH
    # Nothing overflows, so no follow-up text messages.
    assert bot.calls_to("sendMessage") == []
    assert media_deps.insert.await_count == len(LANGUAGES)
    # The German post itself got the footer added.
    german_edits = [call for call in bot.calls_to("editMessageCaption") if call["chat_id"] == GERMAN.channel_id]
    assert len(german_edits) == 1
    assert GERMAN.footer in german_edits[0]["caption"]


@pytest.mark.asyncio
async def test_flood_wait_is_retried_instead_of_dropping_the_post(media_deps):
    # The first copyMessage is answered with 429 + retry_after by the fake network.
    bot = FakeBot(flood_on="copyMessage")
    app = await make_application(bot)
    try:
        with patch("asyncio.sleep", AsyncMock()):
            await dispatch(app, photo_post("Kurze Meldung aus dem Kanal."))
    finally:
        await app.shutdown()

    assert bot.attempts["copyMessage"] == len(LANGUAGES) + 1
    assert len(bot.calls_to("copyMessage")) == len(LANGUAGES)


@pytest.mark.asyncio
async def test_over_long_media_post_is_not_translated(application, media_deps):
    app, bot = application
    long_caption = " ".join(f"Deutscher Satz {i}." for i in range(150))

    await dispatch(app, photo_post(long_caption))

    # Too long to be posted with its footer: nothing goes to any language
    # channel and the slow translation is not even attempted.
    assert bot.calls_to("copyMessage") == []
    assert media_deps.insert.await_count == 0
    media_deps.translate.assert_not_awaited()

    warnings = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    assert any("not translated" in call["text"] for call in warnings)


@pytest.mark.asyncio
async def test_media_caption_too_long_for_a_language_is_skipped_and_reported(application, media_deps):
    app, bot = application
    # Fits the German channel with its footer, but not the translated caption.
    caption = "B" * 700

    with patch.object(common, "translate_message",
                      AsyncMock(side_effect=lambda lang, text, *a, **k: f"[{lang}] {text} " + "X" * 300)):
        await dispatch(app, photo_post(caption))

    assert bot.calls_to("copyMessage") == []
    assert media_deps.insert.await_count == 0

    warnings = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    skipped = [call for call in warnings if "not posted" in call["text"]]
    assert len(skipped) == len(LANGUAGES)


@pytest.mark.asyncio
async def test_text_post_too_long_for_a_language_is_skipped_and_reported(application):
    app, bot = application
    # Fits the German channel with its footer, but not the translated version.
    german_text = "A" * 3900

    with (
        patch.object(text_channel, "insert_single2", AsyncMock(side_effect=range(77, 200))) as insert,
        patch.object(text_channel, "query_replies", AsyncMock(return_value=None)),
        patch.object(text_channel, "tweet_text", AsyncMock()) as tweet,
        patch.object(text_channel, "translate_message",
                     AsyncMock(side_effect=lambda lang, text, *a, **k: f"[{lang}] {text} " + "X" * 150)),
        patch("channel.recording.record_main_post", AsyncMock()),
    ):
        await dispatch(app, text_post(german_text))

    # Only the German post's own row is stored - no language got a fragmented post.
    assert insert.await_count == 1

    sends = [call for call in bot.calls_to("sendMessage") if call["chat_id"] != LOG_GROUP]
    assert sends == []

    warnings = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    skipped = [call for call in warnings if "not posted" in call["text"]]
    assert len(skipped) == len(LANGUAGES)

    # The German post is still tweeted on the German account, no language else.
    assert [call.args[1] for call in tweet.await_args_list] == ["de"]


@pytest.mark.asyncio
async def test_over_long_text_post_is_not_translated(application):
    app, bot = application
    long_text = " ".join(f"Deutsches Wort {i}." for i in range(700))

    with (
        patch.object(text_channel, "insert_single2", AsyncMock(side_effect=range(77, 200))) as insert,
        patch.object(text_channel, "query_replies", AsyncMock(return_value=None)),
        patch.object(text_channel, "tweet_text", AsyncMock()),
        patch.object(text_channel, "translate_message", AsyncMock()) as translate,
        patch("channel.recording.record_main_post", AsyncMock()),
    ):
        await dispatch(app, text_post(long_text))

    assert insert.await_count == 1
    translate.assert_not_awaited()

    sends = [call for call in bot.calls_to("sendMessage") if call["chat_id"] != LOG_GROUP]
    assert sends == []

    warnings = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    assert any("not translated" in call["text"] for call in warnings)


@pytest.mark.asyncio
async def test_failed_translation_is_reported_to_the_log_group(application):
    app, bot = application

    with (
        patch.object(common, "get_post_id", AsyncMock(return_value=42)),
        patch.object(common, "query_replies4", AsyncMock(return_value=None)),
        patch.object(common, "insert_single2", AsyncMock(return_value=42)),
        patch("channel.recording.record_main_post", AsyncMock()),
        patch.object(common, "translate_message", AsyncMock(side_effect=RuntimeError("providers down"))),
    ):
        await dispatch(app, photo_post("Meldung, deren Übersetzung scheitert."))

    reports = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    assert reports, f"expected an error report in {LOG_GROUP}"
    assert all(call.get("message_thread_id") == THREAD_ID for call in reports)
    assert "providers down" in reports[0]["text"]


@pytest.mark.asyncio
async def test_over_long_album_caption_is_not_translated():
    bot = FakeBot()
    posts = [Post(post_id=1, lang="de", msg_id=10, reply_id=None, file_type=PHOTO,
                  file_id="file-1", text=" ".join(f"Satz {i}." for i in range(200)),
                  media_group_id="mg-1", spoiler=False)]
    context = SimpleNamespace(bot=bot, job=SimpleNamespace(name="mg-1", data=10))

    with (
        patch.object(common, "query_files", AsyncMock(return_value=posts)),
        patch.object(common, "get_post_id2", AsyncMock(return_value=1)),
        patch.object(common, "query_replies3", AsyncMock(return_value=None)),
        patch.object(common, "insert_single3", AsyncMock()) as insert,
        patch.object(common, "tweet_files", AsyncMock()),
        patch.object(common, "translate_message", AsyncMock()) as translate,
    ):
        await common.share_in_other_channels(context)

    # Too long to be posted with its footer: no album goes out, nothing is translated.
    assert bot.calls_to("sendMediaGroup") == []
    assert insert.await_count == 0
    translate.assert_not_awaited()

    warnings = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    assert any("not translated" in call["text"] for call in warnings)


@pytest.mark.asyncio
async def test_media_edit_uses_the_post_id_mapping(application):
    app, bot = application
    edited = photo_post("Neue Bildunterschrift #tag", message_id=600)
    edited["media_group_id"] = "mg-7"

    with (
        patch.object(common, "get_msg_id",
                     AsyncMock(side_effect=lambda de_id, lang: {"en": 9001, "tr": 9002}.get(lang))) as mapping,
        patch.object(common, "get_file_id", AsyncMock(return_value="photo-1")),
        patch.object(common, "update_post", AsyncMock()),
        patch.object(common, "translate_message", AsyncMock(return_value="<b>Neue Übersetzung</b>")),
        patch.object(common, "log_error", AsyncMock()) as log,
    ):
        update = Update.de_json({"update_id": 8, "edited_channel_post": edited}, app.bot)
        context = SimpleNamespace(bot=bot, job=SimpleNamespace(data=update))
        await common._apply_channel_edit(context)

    # One lookup per language, each edit goes to that language's message - never
    # to a neighbour shifted by an earlier failed post.
    assert mapping.await_count == len(LANGUAGES)
    language_edits = [call for call in bot.calls_to("editMessageCaption") if call["chat_id"] != GERMAN.channel_id]
    assert {call["message_id"] for call in language_edits} == {9001, 9002}
    assert log.await_count == 0
    # The German post got its footer back - hashtags stay, they fit here.
    german_edits = [call for call in bot.calls_to("editMessageCaption") if call["chat_id"] == GERMAN.channel_id]
    assert len(german_edits) == 1
    assert GERMAN.footer in german_edits[0]["caption"]
    assert "#tag" in german_edits[0]["caption"]


@pytest.mark.asyncio
async def test_media_edit_drops_hashtags_before_the_footer(application):
    app, bot = application
    edited = photo_post("x" * 970 + "\n\n#Irak #Iran #USA", message_id=602)

    with (
        patch.object(common, "get_msg_id", AsyncMock(return_value=None)),
        patch.object(common, "get_file_id", AsyncMock(return_value=None)),
        patch.object(common, "update_post", AsyncMock()),
    ):
        update = Update.de_json({"update_id": 9, "edited_channel_post": edited}, app.bot)
        context = SimpleNamespace(bot=bot, job=SimpleNamespace(data=update))
        await common._apply_channel_edit(context)

    german_edits = [call for call in bot.calls_to("editMessageCaption") if call["chat_id"] == GERMAN.channel_id]
    assert len(german_edits) == 1
    assert GERMAN.footer in german_edits[0]["caption"]
    assert "#Irak" not in german_edits[0]["caption"]
    assert visible_length(german_edits[0]["caption"]) <= MessageLimit.CAPTION_LENGTH


@pytest.mark.asyncio
async def test_edit_of_post_with_hashtags_is_processed(application):
    app, bot = application

    await dispatch_update(app, {"edited_channel_post": photo_post("Neue Bildunterschrift #tag", message_id=600)})
    assert app.job_queue.get_jobs_by_name("edit-600"), "edits of posts with hashtags must reach the edit handler"

    # The special bot-authored formats stay excluded.
    await dispatch_update(app, {"edited_channel_post": photo_post("Danke MN-Team", message_id=601)})
    assert not app.job_queue.get_jobs_by_name("edit-601")


@pytest.mark.asyncio
async def test_text_edit_is_truncated_to_the_limit():
    bot = FakeBot()
    update = Update.de_json({"update_id": 7, "edited_channel_post": text_post("x")}, bot)
    context = SimpleNamespace(bot=bot, job=SimpleNamespace(data=update))

    with (
        patch.object(text_channel, "get_msg_id", AsyncMock(return_value=321)),
        patch.object(text_channel, "update_text", AsyncMock()),
        patch.object(text_channel, "translate_message",
                     AsyncMock(return_value=" ".join(f"Wort {i}." for i in range(2000)))),
    ):
        await text_channel._apply_channel_edit_text(context)

    edits = [call for call in bot.calls_to("editMessageText") if call["chat_id"] != GERMAN.channel_id]
    assert len(edits) == len(LANGUAGES)
    assert all(visible_length(edit["text"]) <= MessageLimit.MAX_TEXT_LENGTH for edit in edits)

    # The German text post got its footer back too.
    german_edits = [call for call in bot.calls_to("editMessageText") if call["chat_id"] == GERMAN.channel_id]
    assert len(german_edits) == 1
    assert GERMAN.footer in german_edits[0]["text"]

    warnings = [call for call in bot.calls_to("sendMessage") if call["chat_id"] == LOG_GROUP]
    assert len(warnings) == 1
    assert "truncated" in warnings[0]["text"]


@pytest.mark.asyncio
async def test_add_poll_conversation_previews_and_publishes():
    from private import poll as poll_module

    bot = FakeBot()
    app = await make_application(bot)
    try:
        with (
            patch.object(poll_module, "ADMINS", frozenset({42})),
            patch.object(poll_module, "translate",
                         AsyncMock(side_effect=lambda lang, text, *a: f"[{lang}] {text}")),
            patch.object(poll_module, "insert_single2", AsyncMock()) as insert,
        ):
            poll_module.register_poll(app)
            await dispatch_update(app, private_message(1, "/add_poll"))
            await dispatch_update(app, private_message(2, "Wichtigste Frage?"))
            await dispatch_update(app, private_message(3, "Antwort A\nAntwort B"))
            await dispatch_update(app, {"callback_query": {
                "id": "cb1", "from": {"id": 42, "is_bot": False, "first_name": "Admin"},
                "chat_instance": "1", "data": "poll_publish_de",
                "message": {"message_id": 999, "date": 1700000000,
                            "chat": {"id": 42, "type": "private", "first_name": "Admin"},
                            "text": "settings"}}})
    finally:
        await app.shutdown()

    polls = bot.calls_to("sendPoll")
    assert len(polls) == 1
    assert polls[0]["chat_id"] == GERMAN.channel_id
    assert polls[0]["question"] == "Wichtigste Frage?"
    assert [option.text for option in polls[0]["options"]] == ["Antwort A", "Antwort B"]
    insert.assert_awaited_once()


@pytest.mark.asyncio
async def test_breaking_news_footer_starts_on_a_new_line(application):
    app, bot = application
    with (
        patch.object(special, "insert_single2", AsyncMock()),
        patch.object(special, "tweet_local_file", AsyncMock()),
        patch.object(special, "translate_message",
                     AsyncMock(side_effect=lambda lang, text, *a, **k: f"[{lang}] {text}")),
        patch("channel.recording.record_main_post", AsyncMock()),
    ):
        await dispatch(app, text_post(
            "#EILMELDUNG 🚨\n\n🇷🇺🇺🇦🪫 Stromausfall im Süden der Ukraine.\n\n#Russland #Ukraine"))

    german_photos = [call for call in bot.calls_to("sendPhoto") if call["chat_id"] == GERMAN.channel_id]
    assert len(german_photos) == 1
    # Not "#Ukraine🔰 Verpasse nichts!" - the footer is its own line.
    assert "\n" + GERMAN.footer in german_photos[0]["caption"]
