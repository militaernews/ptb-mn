"""/add_poll - compose a translated poll in private chat, preview it, then publish.

Telegram polls can't carry HTML and have their own limits (question 1-300
characters, each option 1-100, 2-10 options), so the German draft is translated
per language with the regular provider cascade and then stripped/capped before
sending. The preview shows every language before anything is published.
"""

import html
import logging
import re
from typing import Dict, List, Optional, Tuple

from ptbkit import split_html
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Poll, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, ConversationHandler, MessageHandler, filters)

from data.db import insert_single2
from data.lang import GERMAN, LANGUAGES, Language
from settings.config import ADMINS
from util.strings import STRINGS
from util.translation import translate

QUESTION_LIMIT = 300
OPTION_LIMIT = 100
MAX_OPTIONS = 10

POLL_QUESTION = "poll_question"
POLL_OPTIONS = "poll_options"
POLL_MULTIPLE = "poll_multiple"
POLL_QUIZ = "poll_quiz"
POLL_CORRECT = "poll_correct"
POLL_TRANSLATIONS = "poll_translations"

ASK_QUESTION, ASK_OPTIONS, PREVIEW = range(3)

PUBLISH_ALL = "poll_publish_all"
PUBLISH_DE = "poll_publish_de"
TOGGLE_MULTIPLE = "poll_toggle_multiple"
TOGGLE_QUIZ = "poll_toggle_quiz"
RESTART = "poll_restart"
CANCEL = "poll_cancel"
CORRECT_PREFIX = "poll_correct_"

_HTML_TAG = re.compile(r"<[^>]+>")


def lang_of(update: Update) -> str:
    return STRINGS.lang_of(update.effective_user)


def poll_text(text: str, limit: int) -> str:
    """Plain text for a poll field: HTML stripped, whitespace collapsed, capped."""
    plain = html.unescape(_HTML_TAG.sub("", text or ""))
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain if len(plain) <= limit else plain[:limit - 1].rstrip() + "…"


def parse_options(text: str) -> Tuple[Optional[List[str]], Optional[str]]:
    """Options from one-per-line input: (options, None) or (None, string key)."""
    options = [line.strip() for line in (text or "").splitlines()]
    options = [option for option in options if option]
    if len(options) < 2:
        return None, "poll.reason_min"
    if len(options) > MAX_OPTIONS:
        return None, "poll.reason_max"
    if any(len(option) > OPTION_LIMIT for option in options):
        return None, "poll.reason_long"
    return options, None


def _draft(context: ContextTypes.DEFAULT_TYPE) -> Dict:
    return context.chat_data.setdefault("poll", {})


def _settings_text(lang: str, draft: Dict) -> str:
    options = "\n".join(f"{i + 1}) {option}" for i, option in enumerate(draft[POLL_OPTIONS]))
    correct = draft.get(POLL_CORRECT)
    extra = ""
    if draft[POLL_QUIZ]:
        extra = "\n" + STRINGS(lang, "poll.correct_set",
                              option=f"{correct + 1}) {draft[POLL_OPTIONS][correct]}" if correct is not None
                              else STRINGS(lang, "poll.correct_missing"))
    return STRINGS(lang, "poll.settings", question=draft[POLL_QUESTION], options=options) + extra


def _on_off(lang: str, state: bool) -> str:
    return STRINGS(lang, "poll.on") if state else STRINGS(lang, "poll.off")


def _settings_keyboard(lang: str, draft: Dict) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(STRINGS(lang, "poll.button_multiple", state=_on_off(lang, draft[POLL_MULTIPLE])),
                              callback_data=TOGGLE_MULTIPLE),
         InlineKeyboardButton(STRINGS(lang, "poll.button_quiz", state=_on_off(lang, draft[POLL_QUIZ])),
                              callback_data=TOGGLE_QUIZ)],
    ]
    if draft[POLL_QUIZ]:
        rows.append([
            InlineKeyboardButton(f"{i + 1}{'✅' if draft.get(POLL_CORRECT) == i else ''}",
                                 callback_data=f"{CORRECT_PREFIX}{i}")
            for i in range(len(draft[POLL_OPTIONS]))
        ])
    rows += [
        [InlineKeyboardButton(STRINGS(lang, "poll.button_publish_all"), callback_data=PUBLISH_ALL),
         InlineKeyboardButton(STRINGS(lang, "poll.button_publish_de"), callback_data=PUBLISH_DE)],
        [InlineKeyboardButton(STRINGS(lang, "poll.button_restart"), callback_data=RESTART),
         InlineKeyboardButton(STRINGS(lang, "poll.button_cancel"), callback_data=CANCEL)],
    ]
    return InlineKeyboardMarkup(rows)


def _language_name(lang: Language) -> str:
    return lang.username or lang.lang_key


def _preview_block(lang: Language, question: str, options: List[str]) -> str:
    option_lines = "\n".join(f"{i + 1}) {option}" for i, option in enumerate(options))
    return f"<b>{_language_name(lang)}</b>\n❓ {html.escape(question)}\n{html.escape(option_lines)}"


def _preview_text(draft: Dict, lang: str) -> str:
    translations: Dict[str, Tuple[str, List[str]]] = draft.get(POLL_TRANSLATIONS, {})
    blocks = [_preview_block(GERMAN, draft[POLL_QUESTION], draft[POLL_OPTIONS])]
    for language in LANGUAGES:
        translated = translations.get(language.lang_key)
        if translated is None:
            blocks.append(f"<b>{_language_name(language)}</b>\n⚠️ {STRINGS(lang, 'poll.translation_failed')}")
        else:
            blocks.append(_preview_block(language, *translated))
    return "\n\n".join(blocks)


async def _translate_all(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Translate question and options once and keep them for preview and publish."""
    draft = _draft(context)
    translations = {}
    for lang in LANGUAGES:
        try:
            question = poll_text(await translate(lang.lang_key, draft[POLL_QUESTION], lang.lang_key_deepl),
                                 QUESTION_LIMIT)
            options = [poll_text(await translate(lang.lang_key, option, lang.lang_key_deepl), OPTION_LIMIT)
                       for option in draft[POLL_OPTIONS]]
            translations[lang.lang_key] = (question, options)
        except Exception as e:
            logging.warning(f"Poll translation for {lang.lang_key} failed: {e}")
    draft[POLL_TRANSLATIONS] = translations


async def _send_preview(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = lang_of(update)
    draft = _draft(context)
    chat_id = update.effective_chat.id

    for part in split_html(_preview_text(draft, lang), 4000):
        await context.bot.send_message(chat_id=chat_id, text=part)

    await context.bot.send_message(chat_id=chat_id, text=_settings_text(lang, draft),
                                   reply_markup=_settings_keyboard(lang, draft))
    return PREVIEW


async def start_poll(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.chat_data["poll"] = {POLL_MULTIPLE: False, POLL_QUIZ: False, POLL_CORRECT: None}
    await update.message.reply_text(STRINGS(lang_of(update), "poll.start"))
    return ASK_QUESTION


async def ask_question(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    question = poll_text(update.message.text or "", 10 ** 6)
    if not question or len(question) > QUESTION_LIMIT:
        await update.message.reply_text(STRINGS(lang_of(update), "poll.question_invalid", limit=QUESTION_LIMIT))
        return ASK_QUESTION
    _draft(context)[POLL_QUESTION] = question
    await update.message.reply_text(STRINGS(lang_of(update), "poll.ask_options", max=MAX_OPTIONS,
                                            limit=OPTION_LIMIT))
    return ASK_OPTIONS


async def ask_options(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    lang = lang_of(update)
    options, problem = parse_options(update.message.text)
    if options is None:
        await update.message.reply_text(STRINGS(lang, "poll.options_invalid", reason=STRINGS(lang, problem),
                                                max=MAX_OPTIONS, limit=OPTION_LIMIT))
        return ASK_OPTIONS
    draft = _draft(context)
    draft[POLL_OPTIONS] = options
    draft[POLL_CORRECT] = None
    await update.message.reply_text(STRINGS(lang, "poll.translating"))
    await _translate_all(context)
    return await _send_preview(update, context)


async def preview_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    lang = lang_of(update)
    draft = _draft(context)
    data = query.data or ""

    if data == CANCEL:
        await query.answer()
        context.chat_data.pop("poll", None)
        await query.edit_message_text(STRINGS(lang, "poll.cancelled"))
        return ConversationHandler.END

    if data == RESTART:
        await query.answer()
        context.chat_data["poll"] = {POLL_MULTIPLE: False, POLL_QUIZ: False, POLL_CORRECT: None}
        await query.edit_message_text(STRINGS(lang, "poll.start"))
        return ASK_QUESTION

    if data == TOGGLE_MULTIPLE:
        draft[POLL_MULTIPLE] = not draft[POLL_MULTIPLE]
        if draft[POLL_MULTIPLE]:
            draft[POLL_QUIZ] = False
            draft[POLL_CORRECT] = None
        await query.answer()
    elif data == TOGGLE_QUIZ:
        draft[POLL_QUIZ] = not draft[POLL_QUIZ]
        if draft[POLL_QUIZ]:
            draft[POLL_MULTIPLE] = False
        else:
            draft[POLL_CORRECT] = None
        await query.answer()
    elif data.startswith(CORRECT_PREFIX):
        draft[POLL_CORRECT] = int(data[len(CORRECT_PREFIX):])
        await query.answer()
    elif data in (PUBLISH_ALL, PUBLISH_DE):
        if draft[POLL_QUIZ] and draft.get(POLL_CORRECT) is None:
            await query.answer(STRINGS(lang, "poll.correct_missing"), show_alert=True)
            return PREVIEW
        await query.answer()
        await query.edit_message_reply_markup(None)
        await publish_poll(context, update.effective_chat.id, lang, all_channels=data == PUBLISH_ALL)
        context.chat_data.pop("poll", None)
        return ConversationHandler.END

    await query.edit_message_text(_settings_text(lang, draft), reply_markup=_settings_keyboard(lang, draft))
    return PREVIEW


def _targets(all_channels: bool) -> List[Language]:
    return [GERMAN] + (LANGUAGES if all_channels else [])


async def publish_poll(context: ContextTypes.DEFAULT_TYPE, report_chat_id: int, lang: str,
                       all_channels: bool) -> None:
    draft = _draft(context)
    translations: Dict[str, Tuple[str, List[str]]] = draft.get(POLL_TRANSLATIONS, {})
    results = []

    for language in _targets(all_channels):
        if language.lang_key == GERMAN.lang_key:
            question, options = draft[POLL_QUESTION], draft[POLL_OPTIONS]
        else:
            translated = translations.get(language.lang_key)
            if translated is None:
                results.append(STRINGS(lang, "poll.result_failed", channel=language.username,
                                       error="translation failed"))
                continue
            question, options = translated

        try:
            msg = await context.bot.send_poll(
                chat_id=language.channel_id,
                question=question,
                options=options,
                is_anonymous=True,
                allows_multiple_answers=draft[POLL_MULTIPLE],
                type=Poll.QUIZ if draft[POLL_QUIZ] else Poll.REGULAR,
                correct_option_id=draft.get(POLL_CORRECT) if draft[POLL_QUIZ] else None,
            )
            await insert_single2(msg, language.lang_key)
            results.append(STRINGS(lang, "poll.result_posted", channel=language.username))
        except Exception as e:
            logging.exception(f"Poll posting to {language.lang_key} failed")
            results.append(STRINGS(lang, "poll.result_failed", channel=language.username,
                                   error=html.escape(str(e))))

    await context.bot.send_message(chat_id=report_chat_id, text="\n".join(results))


async def cancel_poll(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.chat_data.pop("poll", None)
    await update.message.reply_text(STRINGS(lang_of(update), "poll.cancelled"))
    return ConversationHandler.END


def register_poll(app: Application):
    text_input = filters.TEXT & ~filters.COMMAND

    app.add_handler(ConversationHandler(
        entry_points=[CommandHandler("add_poll", start_poll, filters=filters.Chat(ADMINS))],
        states={
            ASK_QUESTION: [MessageHandler(text_input, ask_question)],
            ASK_OPTIONS: [MessageHandler(text_input, ask_options)],
            PREVIEW: [CallbackQueryHandler(
                preview_callback,
                pattern=rf"^({PUBLISH_ALL}|{PUBLISH_DE}|{TOGGLE_MULTIPLE}|{TOGGLE_QUIZ}|{RESTART}|{CANCEL}|{CORRECT_PREFIX}\d+)$")],
        },
        fallbacks=[CommandHandler("cancel", cancel_poll)],
    ))
