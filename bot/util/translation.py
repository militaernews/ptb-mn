"""
Translation utilities.

Issue #8 – Handle formatting with translation better
-----------------------------------------------------
The previous approach used a single unnamed placeholder (║) to protect
HTML tags and flag emojis from being mangled by the translation engine.
This caused two problems:

1. The pattern `<[^a>]+>` intentionally skipped `<a href=...>` anchor
   tags, so hyperlinks were passed to the translator and often broken.
2. Using a single repeated placeholder meant that if the translator
   reordered, duplicated, or dropped placeholders, the wrong tokens
   were restored at the wrong positions.

Fix: replace every HTML tag (including `<a …>` / `</a>`) and every flag
emoji with a *numbered* placeholder `║N║` before translation and restore
them by index afterwards.  This makes restoration order-independent and
ensures that hyperlinks survive translation intact.

Anchor tags are protected for every target language (see _extract_anchor_tokens),
and every result is validated as well-formed Telegram HTML before it is returned
(see _html_is_valid): a provider that reorders or drops tags can no longer push
broken markup into a channel post.
"""

import asyncio
import logging
import os
import re
import time
from collections import OrderedDict
from difflib import SequenceMatcher
from html.parser import HTMLParser
from json import loads, load
from typing import Callable, Final, List, Optional, Tuple

import httpx
from data.lang import GERMAN, LANGUAGES
from pysbd import Segmenter
from settings.config import OLLAMA_HOST, OLLAMA_MIN_FREE_MB, OLLAMA_MODEL, OPENROUTER_API_KEY, RES_PATH
from social.twitter import TWEET_LENGTH
from util.helper import sanitize_text
from util.patterns import HASHTAG, AMP_PATTERN, QUOT_PATTERN

# Argos Translate pulls in torch, stanza and spaCy - roughly 200 MB of
# shared libraries that are only needed when Google Translate, the local
# Ollama model and OpenRouter have all failed. Import it lazily on the first
# fallback so the common path does not keep that in memory.
_argos_translate_module = None


def _get_argos_translate():
    global _argos_translate_module
    if _argos_translate_module is None:
        import torch

        if getattr(torch.load, "_ptb_weights_only_patched", False) is False:
            # stanza (used by Argos for sentence splitting) loads its checkpoints with
            # weights_only=True, which PyTorch >= 2.6 rejects for the legacy non-zipfile
            # checkpoints shipped inside the Argos packages. They are local, trusted
            # files, so restore the old default for this process.
            original_load = torch.load

            def _torch_load_weights_unrestricted(*args, **kwargs):
                kwargs["weights_only"] = False
                return original_load(*args, **kwargs)

            _torch_load_weights_unrestricted._ptb_weights_only_patched = True
            torch.load = _torch_load_weights_unrestricted

        import argostranslate.translate as argos_translate

        _argos_translate_module = argos_translate
    return _argos_translate_module

# Display names used in the Ollama translation prompt (last-resort fallback)
OLLAMA_LANG_NAMES = {
    "en": "English", "tr": "Turkish", "fa": "Persian", "ru": "Russian",
    "pt": "Portuguese", "es": "Spanish", "fr": "French", "it": "Italian",
    "ar": "Arabic", "id": "Indonesian",
}

flags_data = {lang.lang_key: load(open(rf"{RES_PATH}/{lang.lang_key}/flags.json", "r", encoding="utf-8")) for lang in
              [GERMAN] + LANGUAGES}

HASHTAG_PATTERN = re.compile(r'(\s{2,})?(#\w+\s)+', re.IGNORECASE)
FLAG_PATTERN = re.compile(
    r'(?:'
    r'🏳️‍🌈|'  # LGBT flag (white flag + ZWJ + rainbow)
    r'🏳️‍⚧️|'  # Transgender flag (white flag + ZWJ + transgender symbol)
    r'🏴‍☠️|'  # Pirate flag (black flag + ZWJ + skull and crossbones)
    r'🏴󠁧󠁢(?:󠁥󠁮󠁧|󠁳󠁣󠁴|󠁷󠁬󠁳)󠁿|'  # England, Scotland, Wales flags
    r'[\U0001F1E6-\U0001F1FF]{2}|'  # Country flags (regional indicators)
    r'🏴|'  # Black flag
    r'🏳'   # White flag
    r')',
    re.UNICODE
)

# Combined pattern: ALL HTML tags (including <a href=...> and </a>) plus flag emojis.
# Using <[^>]+> instead of the old <[^a>]+> so that anchor tags are also protected.
_PROTECT_PATTERN = re.compile(
    r'<tg-emoji[^>]+>.*?</tg-emoji>|<[^>]+>|' + FLAG_PATTERN.pattern,
    re.IGNORECASE | re.UNICODE,
)

# Numbered placeholder template – must not appear in normal text
_PLACEHOLDER_TMPL = "║{n}║"
_PLACEHOLDER_RE = re.compile(r'║(\d+)║')
# Providers sometimes mangle a placeholder instead of dropping it entirely
# ("║0" without the closing marker, "[[0]" ...). Valid placeholders are all
# restored before validation, so any of these markers left afterwards is debris.
_PLACEHOLDER_DEBRIS_RE = re.compile(r'║\d*|\d*║|\[\[\d*\]?\]?|\d*\]\]')


def _extract_tokens(text: str) -> Tuple[str, List[str]]:
    """Replace all HTML tags and flag emojis with numbered placeholders.

    Returns the processed text and the list of extracted tokens in order.
    """
    tokens: List[str] = []

    def _replace(m: re.Match) -> str:
        idx = len(tokens)
        tokens.append(m.group(0))
        return _PLACEHOLDER_TMPL.format(n=idx)

    processed = _PROTECT_PATTERN.sub(_replace, text)
    return processed, tokens


def _restore_tokens(text: str, tokens: List[str]) -> str:
    """Restore numbered placeholders back to their original tokens."""
    def _replace(m: re.Match) -> str:
        idx = int(m.group(1))
        return tokens[idx] if idx < len(tokens) else m.group(0)

    return _PLACEHOLDER_RE.sub(_replace, text)


_HTML_TAG_PATTERN = re.compile(
    r'<tg-emoji[^>]+>.*?</tg-emoji>|<[^>]+>',
    re.IGNORECASE,
)


def _extract_flag_tokens(text: str) -> Tuple[str, List[str]]:
    """Placeholder-protect only flag emojis (not HTML tags), for non-English targets.

    See _strip_formatting for why HTML tags are stripped outright on those targets - but a
    single flag emoji is a much simpler token than a run of HTML tags/links, so it doesn't
    trigger the same "echo the input back untranslated" confusion, and flags need to survive
    translation intact for flag_to_hashtag() to turn them into a hashtag afterwards.
    """
    tokens: List[str] = []

    def _replace(m: re.Match) -> str:
        idx = len(tokens)
        tokens.append(m.group(0))
        return _PLACEHOLDER_TMPL.format(n=idx)

    processed = FLAG_PATTERN.sub(_replace, text)
    return processed, tokens


_ANCHOR_TAG_PATTERN = re.compile(r'</a>|<a(?:\s[^>]*)?>', re.IGNORECASE)


def _extract_anchor_tokens(text: str) -> Tuple[str, List[str]]:
    """Placeholder-protect <a …> / </a> tags so hyperlinks survive translation.

    Only anchor tags are protected, not the full run of formatting tags: a post
    has few links, so this asks far less of the translators than protecting
    every tag (which made them echo the input back, see _strip_formatting),
    while links are exactly the formatting that cannot be recovered from the
    translated text afterwards.
    """
    tokens: List[str] = []

    def _replace(m: re.Match) -> str:
        idx = len(tokens)
        tokens.append(m.group(0))
        return _PLACEHOLDER_TMPL.format(n=idx)

    processed = _ANCHOR_TAG_PATTERN.sub(_replace, text)
    return processed, tokens


def _strip_formatting(text: str) -> str:
    """Remove HTML tags outright instead of placeholder-protecting them.

    Placeholder-protecting formatting (see _extract_tokens) works well for English, but in
    practice some translation providers - especially the small/local LLM tiers - get thrown
    off by the "keep this placeholder untouched" instruction on other target languages and
    just echo the German input back untranslated instead. For every target language other
    than English, HTML formatting is stripped outright before translation, trading inline
    formatting/hyperlinks for a guaranteed real translation. Flag emojis are handled
    separately by _extract_flag_tokens and are not touched here.
    """
    return _HTML_TAG_PATTERN.sub('', text)


def flag_to_hashtag(text: str, lang_key: str = GERMAN.lang_key):
    if not HASHTAG.search(text):
        flags_in_caption = set(FLAG_PATTERN.findall(text))
        flag_names = sorted({
            flags_data[lang_key][flag]
            for flag in flags_in_caption
            if flag in flags_data[lang_key]
        })
        logging.debug(f"flag:::::::::::::: {flags_in_caption} - {flag_names}")
        hashtags = f"\n#{' #'.join(flag_names)}" if flag_names else ""
        text = f"{text}\n{hashtags}"

    logging.debug("--- Translated Text ---")
    logging.debug(text)

    return text


async def translate_message(
    target_lang: str,
    text: str,
    target_lang_deepl: str = None,
    lang_username: str = None,
) -> str | None:
    """Translate *text* to *target_lang* and post-process the result.

    If *lang_username* is provided, any internal t.me/<GERMAN.username>/<id>
    links in the translated text are rewritten to point to the equivalent
    message in the destination language channel (Issue #9).
    """
    if not text or text is None:
        return None

    translated_text = await translate(target_lang, text, target_lang_deepl)
    translated_text = flag_to_hashtag(translated_text, target_lang)

    if lang_username is not None:
        translated_text = await rewrite_internal_links(translated_text, target_lang, lang_username)

    return translated_text


# could be replaced by using multiple txt-files for the different languages
def get_hashtag(country_key: str, lang_key: str = GERMAN.lang_key) -> str:
    logging.debug("--- hashtag ---")

    try:
        filename = f"{RES_PATH}/{lang_key}/flags.json"
        logging.debug(filename)

        with open(filename, 'rb', ) as f:
            # todo: find a way to open this file up just once when iterating through langs
            return loads(f.read())[country_key]
    except Exception as e:
        logging.warning(f"Error when trying to get hashtag --- {e}")


GOOGLE_TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"
GOOGLE_TIMEOUT_SECONDS = 20.0
# The endpoint occasionally answers non-browser clients with a 302 instead of
# the JSON body; a regular browser UA avoids that.
GOOGLE_USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                     "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
# After Google answers 429, skip it for a while instead of hammering it on
# every line of every language - that only prolongs the block.
GOOGLE_COOLDOWN_SECONDS = 10 * 60
_google_blocked_until = 0.0


def google_cooldown_remaining() -> float:
    """Seconds left before Google Translate is tried again after a 429."""
    return max(0.0, _google_blocked_until - time.monotonic())


async def translate_google(text: str, target_lang: str) -> str:
    """Translation via Google's JSON endpoint (the one the Google Translate
    browser extension uses). Async with a timeout - deep_translator's scraper
    used blocking requests without one, freezing the whole bot whenever Google
    was slow, and its endpoint gets rate-limited far more often.
    """
    global _google_blocked_until
    if time.monotonic() < _google_blocked_until:
        raise Exception("rate-limited, cooling down")

    async with httpx.AsyncClient(timeout=GOOGLE_TIMEOUT_SECONDS,
                                headers={"User-Agent": GOOGLE_USER_AGENT}) as client:
        response = await client.post(
            GOOGLE_TRANSLATE_URL,
            params={"client": "gtx", "sl": "auto", "tl": target_lang, "dt": "t"},
            data={"q": text},
        )
    if response.status_code == 429:
        _google_blocked_until = time.monotonic() + GOOGLE_COOLDOWN_SECONDS
    response.raise_for_status()
    # [[["translated part", "source part", ...], ...], ...] - one entry per sentence
    return "".join(segment[0] for segment in response.json()[0] if segment[0])


ARGOS_TIMEOUT_SECONDS = 90.0
# Argos is CPU- and memory-heavy (it loads a model pair per language), so
# never run more than one translation at a time.
_argos_lock = asyncio.Lock()


async def translate_argos_async(text: str, target_lang: str) -> str:
    async with _argos_lock:
        return await asyncio.wait_for(asyncio.to_thread(translate_argos, text, target_lang), ARGOS_TIMEOUT_SECONDS)


def argos_busy() -> bool:
    """Whether an Argos translation is currently holding the (single) model lock."""
    return _argos_lock.locked()


def translate_argos(text: str, target_lang: str) -> str:
    """Offline fallback translation via Argos Translate.

    Argos only ships a direct de->en model; every other target is reached by
    Argos pivoting through English automatically, as long as both the de->en
    and en->target packages are installed (see util/argos_setup.py).
    """
    return _get_argos_translate().translate(text, "de", target_lang)


_LLM_PLACEHOLDER_RE = re.compile(r'\[\[(\d+)\]\]')


def _to_llm_placeholder_format(text: str) -> str:
    """Small/local LLMs (and some free cloud ones) handle the rare ║N║
    box-drawing placeholder unreliably - e.g. qwen2.5:3b would either echo
    the German input back untouched or start mixing in Chinese characters
    when asked to preserve it. Bracket-style [[N]] placeholders are far more
    common in LLM training data (software localization/templating) and
    survive translation reliably, so LLM-based tiers use them instead and
    convert back to ║N║ afterward for the shared restore step.
    """
    return _PLACEHOLDER_RE.sub(lambda m: f"[[{m.group(1)}]]", text)


def _from_llm_placeholder_format(text: str) -> str:
    return _LLM_PLACEHOLDER_RE.sub(lambda m: f"║{m.group(1)}║", text)


# Telegram's supported HTML tags (core.telegram.org/bots/api#html-style).
_TELEGRAM_TAGS: Final[frozenset] = frozenset({
    "b", "strong", "i", "em", "u", "ins", "s", "strike", "del",
    "a", "code", "pre", "blockquote", "tg-spoiler", "tg-emoji", "span",
})


class _TelegramHTMLValidator(HTMLParser):
    """Collects the reasons a fragment would fail Telegram's HTML parser."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.stack: List[str] = []
        self.errors: List[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in _TELEGRAM_TAGS:
            self.errors.append(f"unsupported tag <{tag}>")
            return
        if tag == "a" and not dict(attrs).get("href"):
            self.errors.append("<a> without href")
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}>")
        else:
            self.stack.pop()


def _html_is_valid(text: str) -> bool:
    """Whether *text* is well-formed Telegram HTML.

    Guards the final translation: a provider can reorder or drop tags even when
    every placeholder survived, and Telegram rejects a post with broken markup
    ("can't parse entities"). Leftover placeholder markers are invalid too.
    """
    if _PLACEHOLDER_DEBRIS_RE.search(text):
        return False
    validator = _TelegramHTMLValidator()
    try:
        validator.feed(text)
        validator.close()
    except Exception:
        return False
    return not validator.errors and not validator.stack


def _translation_prompt(text: str, language_name: str) -> str:
    return (
        f"Translate the following German text into {language_name}.\n"
        f"Keep every placeholder token of the exact form [[number]] exactly as it is, "
        "in the same order and quantity - never translate, remove, or alter them.\n"
        "Reply with only the translated text, nothing else - no explanations, no quotes.\n\n"
        f"{_to_llm_placeholder_format(text)}"
    )


def _available_memory_mb() -> Optional[int]:
    """Available host memory in MB (Linux `MemAvailable`), or None if unknown."""
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as meminfo:
            for line in meminfo:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


async def translate_ollama(text: str, target_lang: str) -> str:
    """Fallback translation via a local Ollama model."""
    available_mb = _available_memory_mb()
    if available_mb is not None and available_mb < OLLAMA_MIN_FREE_MB:
        # A cold load of the model needs ~2 GB. On a memory-tight host the kernel
        # would OOM-kill this bot instead of the model server, so skip the tier.
        raise RuntimeError(
            f"not enough free memory ({available_mb} MB available, {OLLAMA_MIN_FREE_MB} MB required)"
        )

    language_name = OLLAMA_LANG_NAMES.get(target_lang, target_lang)

    # Short timeout on purpose: on a memory-tight host a cold model load can take
    # minutes (or get OOM-killed), and every language of a post would pay that
    # wait before falling through to OpenRouter. Ollama is best-effort - a warm
    # model answers well within this budget.
    async with httpx.AsyncClient(timeout=45.0) as client:
        response = await client.post(
            f"{OLLAMA_HOST}/api/generate",
            json={"model": OLLAMA_MODEL, "prompt": _translation_prompt(text, language_name), "stream": False},
        )
        response.raise_for_status()
        return _from_llm_placeholder_format(response.json()["response"].strip())


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
# Free OpenRouter models, tried in order, used only as a last-resort translation
# fallback once Google, Argos and Ollama have all failed. OpenRouter's free-tier
# catalog changes over time, so entries here occasionally go stale - that's
# harmless, a stale model just fails fast and the loop moves to the next one.
OPENROUTER_TRANSLATE_MODELS = [
    "google/gemma-4-31b-it:free",
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3.5-lightning:free",
    "google/gemma-4-26b-a4b-it:free",
    "liquid/lfm-3-1.7b:free",
]


async def translate_openrouter(text: str, target_lang: str) -> str:
    """Last-resort fallback translation via free OpenRouter models."""
    if not OPENROUTER_API_KEY:
        raise Exception("OPENROUTER_API_KEY not configured")

    language_name = OLLAMA_LANG_NAMES.get(target_lang, target_lang)
    headers = {
        "Authorization": f"Bearer {OPENROUTER_API_KEY}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/militaernews/ptb-mn",
        "X-Title": "ptb-mn Translation Fallback",
    }

    last_error = None
    async with httpx.AsyncClient(timeout=30.0) as client:
        for model in OPENROUTER_TRANSLATE_MODELS:
            try:
                response = await client.post(
                    OPENROUTER_URL,
                    headers=headers,
                    json={
                        "model": model,
                        "messages": [{"role": "user", "content": _translation_prompt(text, language_name)}],
                        "temperature": 0.2,
                    },
                )
                if response.status_code in (401, 403):
                    # The key itself is rejected - every other model would fail the same way
                    last_error = f"OPENROUTER_API_KEY rejected ({response.status_code})"
                    break
                response.raise_for_status()
                translated = response.json()["choices"][0]["message"]["content"].strip()
                if translated:
                    return _from_llm_placeholder_format(translated)
            except Exception as e:
                last_error = e
                logging.warning(f"OpenRouter translation via {model} failed for {target_lang}: {e}")

    raise Exception(f"All OpenRouter translation models failed for {target_lang}: {last_error}")


def _placeholders_preserved(text: str, tokens: List[str]) -> bool:
    """Whether every numbered placeholder that protects an HTML tag or flag
    emoji is still present in *text*. MT engines - especially when pivoting
    through an intermediate language, as Argos does for every non-English
    target - can mangle or drop these placeholders instead of leaving them
    untouched, silently corrupting formatting/hyperlinks/flags. A translation
    that fails this check is discarded rather than published.
    """
    return all(_PLACEHOLDER_TMPL.format(n=i) in text for i in range(len(tokens)))


# None of the 10 target languages (en, tr, fa, ru, pt, es, fr, it, ar, id) use CJK script,
# so any CJK character in a translation is always contamination, never a legitimate result.
# Seen in production: the small local Ollama model (qwen2.5:3b) occasionally starts mixing
# Chinese characters into otherwise-correct translations, e.g. for Indonesian ("Bu是一個...").
_CJK_RE = re.compile(
    r'[぀-ヿ㐀-䶿一-鿿가-힯豈-﫿]'
)


def _has_unexpected_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def _is_untranslated_echo(candidate: str, source_text: str) -> bool:
    """Whether *candidate* is just the (German) source text handed back unchanged.

    Some providers, when confused (e.g. by formatting placeholders they were told not to
    touch), play it safe and return the input verbatim instead of translating it. That's
    worse than an outright failure since it looks superficially like a valid result, so it
    has to be detected and rejected explicitly rather than published as a "translation".
    """
    return candidate.strip().casefold() == source_text.strip().casefold()


def _translation_acceptable(candidate: Optional[str], tokens: List[str], source_text: str) -> bool:
    if not candidate:
        return False
    if _is_untranslated_echo(candidate, source_text):
        return False
    if _has_unexpected_cjk(candidate):
        return False
    return _placeholders_preserved(candidate, tokens)


def _content_lines(text: str) -> List[str]:
    return [line for line in text.split("\n") if line.strip()]


_LETTER_RE = re.compile(r'[^\W\d_]')
_ECHO_MIN_WORDS = 4
_ECHO_SIMILARITY = 0.9
_MIN_LENGTH_RATIO = 0.5


def _is_echo_line(source_line: str, candidate_line: str) -> bool:
    """Whether a translated line is (nearly) the German source line - e.g. a
    title the provider skipped while translating the rest, or a line with just
    an article changed. Short lines are exempt, they may legitimately stay the
    same (names, places).
    """
    source_plain = _PLACEHOLDER_RE.sub("", source_line).strip().casefold()
    if len(source_plain.split()) < _ECHO_MIN_WORDS:
        return False
    candidate_plain = _PLACEHOLDER_RE.sub("", candidate_line).strip().casefold()
    return SequenceMatcher(None, source_plain, candidate_plain).ratio() >= _ECHO_SIMILARITY


def _structure_preserved(candidate: str, source: str) -> bool:
    """Whether a translation of a multi-line post kept its shape: same number of
    lines (a provider dropping the whole body after the title has been seen in
    production), not drastically shorter, and no line left in German.
    """
    source_lines = _content_lines(source)
    candidate_lines = _content_lines(candidate)
    if len(source_lines) != len(candidate_lines):
        return False
    if len(candidate.strip()) < _MIN_LENGTH_RATIO * len(source.strip()):
        return False
    return not any(_is_echo_line(s, c) for s, c in zip(source_lines, candidate_lines))


def _placeholders_kept(candidate: str, source: str) -> bool:
    return set(_PLACEHOLDER_RE.findall(source)) <= set(_PLACEHOLDER_RE.findall(candidate))


async def _translate_first_acceptable(text: str, target_lang: str, accept: Callable[[str], bool]) -> Optional[str]:
    """Try the providers in order (Google, then the offline Argos, free
    OpenRouter models and the local Ollama model as fallbacks) and return the
    first translation `accept` approves of, or None.
    """
    providers = (
        ("Google Translate", lambda: translate_google(text, target_lang)),
        ("Argos Translate", lambda: translate_argos_async(text, target_lang)),
        ("OpenRouter translation", lambda: translate_openrouter(text, target_lang)),
        ("Ollama translation", lambda: translate_ollama(text, target_lang)),
    )
    for name, run in providers:
        try:
            candidate = await run()
            if candidate and accept(candidate):
                return candidate
            logging.warning(f"{name} returned an unusable result for {target_lang}")
        except Exception as e:
            logging.warning(f"{name} failed for {target_lang}: {e}")

    return None


# A line formatted as a whole - e.g. "🇨🇷🔒 <b>Titel</b>", "<blockquote>Zitat</blockquote>" or "<a href=…>Quelle</a>":
# leading emojis/flag placeholders, one tag around the rest, trailing punctuation.
_WRAPPED_LINE_RE = re.compile(
    r'^(?P<pre>(?:║\d+║|[^\w<])*)'
    r'(?P<open><(?P<tag>b|strong|i|em|u|ins|s|strike|del|code|tg-spoiler|blockquote|a)(?:\s[^>]*)?>)'
    r'(?P<inner>.*)'
    r'(?P<close></(?P=tag)>)'
    r'(?P<post>[\s.,:;!?…]*)$',
    re.IGNORECASE,
)
_LEADING_SYMBOLS_RE = re.compile(r'^(?:║\d+║|[^\w<])*')
_TRAILING_PUNCTUATION_RE = re.compile(r'[\s.,:;!?…]*$')


def _wrapped_line(line: str) -> Optional[re.Match]:
    match = _WRAPPED_LINE_RE.match(line)
    if match is None or match.group("close") in match.group("inner"):
        return None  # e.g. "<b>A</b> text <b>B</b>" - not one tag around the whole line
    return match


def _plain_line(line: str) -> str:
    """The text of a line as sent to the translator - formatting stripped."""
    match = _wrapped_line(line)
    if match is None:
        return _strip_formatting(line)
    return f"{match.group('pre')}{_strip_formatting(match.group('inner'))}{match.group('post')}"


def _rewrap_line(source_line: str, translated_line: str) -> str:
    """Put a whole-line formatting (bold title, link, …) of `source_line` back
    around its translation, keeping leading emojis and trailing punctuation
    outside of it like in the source.
    """
    match = _wrapped_line(source_line)
    if match is None:
        return translated_line

    pre, core, post = "", translated_line, ""
    if match.group("pre").strip():
        pre_end = _LEADING_SYMBOLS_RE.match(core).end()
        pre, core = core[:pre_end], core[pre_end:]
    if match.group("post").strip():
        post_start = _TRAILING_PUNCTUATION_RE.search(core).start()
        core, post = core[:post_start], core[post_start:]
    return f"{pre}{match.group('open')}{core}{match.group('close')}{post}"


async def _translate_by_lines(flag_protected: str, target_lang: str) -> Optional[str]:
    """Translate with all formatting stripped except for lines formatted as a
    whole, which get their formatting re-applied around the translated line.
    Tries the post as a whole first, then line by line if no provider returns
    a translation that keeps the post's line structure.
    """
    source_lines = flag_protected.split("\n")
    plain_lines = [_plain_line(line) for line in source_lines]
    plain_text = "\n".join(plain_lines)

    whole = await _translate_first_acceptable(
        plain_text, target_lang,
        lambda c: _placeholders_kept(c, plain_text) and not _is_untranslated_echo(c, plain_text)
                  and not _has_unexpected_cjk(c) and _structure_preserved(c, plain_text),
    )
    if whole is not None:
        translated_lines = iter(_content_lines(whole))
        translated = [next(translated_lines) if plain.strip() else plain for plain in plain_lines]
    else:
        logging.warning(f"No whole-post translation kept the structure for {target_lang}, translating line by line")
        translated = []
        for plain in plain_lines:
            if not _LETTER_RE.search(_PLACEHOLDER_RE.sub("", plain)):
                translated.append(plain)  # blank, or just emojis/flags/punctuation
                continue
            line = await _translate_first_acceptable(
                plain, target_lang,
                lambda c, plain=plain: _placeholders_kept(c, plain) and not _has_unexpected_cjk(c)
                                       and len(_content_lines(c)) == 1 and not _is_echo_line(plain, c),
            )
            if line is None:
                return None
            translated.append(line.strip())

    return "\n".join(_rewrap_line(source, line) for source, line in zip(source_lines, translated))


# ---------------------------------------------------------------------------
# Translation cache
# ---------------------------------------------------------------------------
# Edits, retries and repeated snippets re-translate identical text for the
# same language over and over, and every miss runs the full provider cascade.
# A small in-memory LRU absorbs that; it is deliberately not persisted - news
# text ages out quickly and a restart simply starts cold again.
TRANSLATION_CACHE_SIZE: Final[int] = 512

_translation_cache: "OrderedDict[Tuple[str, str], str]" = OrderedDict()
_cache_hits = 0
_cache_misses = 0


def clear_translation_cache() -> None:
    global _cache_hits, _cache_misses
    _translation_cache.clear()
    _cache_hits = _cache_misses = 0


def translation_cache_stats() -> Tuple[int, int, int]:
    """(entries, hits, misses) of the in-memory translation cache."""
    return len(_translation_cache), _cache_hits, _cache_misses


def _cache_lookup(key: Tuple[str, str]) -> Optional[str]:
    global _cache_hits, _cache_misses
    value = _translation_cache.get(key)
    if value is None:
        _cache_misses += 1
        return None
    _translation_cache.move_to_end(key)
    _cache_hits += 1
    return value


def _cache_store(key: Tuple[str, str], value: str) -> None:
    _translation_cache[key] = value
    _translation_cache.move_to_end(key)
    while len(_translation_cache) > TRANSLATION_CACHE_SIZE:
        _translation_cache.popitem(last=False)


async def translate(target_lang: str, text: str, target_lang_deepl: str = None) -> str:
    logging.debug("---------------------------- text ----------------------------")
    logging.debug(text)

    sub_text = sanitize_text(text)
    cache_key = (target_lang, sub_text)
    cached = _cache_lookup(cache_key)
    if cached is not None:
        logging.debug(f"translation cache hit for {target_lang}")
        return cached
    translated_text = None

    # Placeholder-protecting all formatting (numbered ║N║ tokens for HTML tags/flag
    # emojis) works reliably for English, so English keeps inline formatting and links.
    # For other target languages it makes some providers - especially the small/local
    # LLM tiers - echo the German input back untranslated, so there formatting is
    # stripped before translation, except that lines formatted as a whole (titles,
    # link lines) get it re-applied afterwards (see _translate_by_lines). Flag emojis
    # are placeholder-protected in both cases so they (and the hashtag flag_to_hashtag
    # derives from them) survive translation.
    if target_lang == "en":
        text_to_translate, tokens = _extract_tokens(sub_text)
        translated_text = await _translate_first_acceptable(
            text_to_translate, target_lang,
            lambda c: _translation_acceptable(c, tokens, text_to_translate)
                      and _structure_preserved(c, text_to_translate),
        )

    if translated_text is None:
        # Protect anchor tags as well, so hyperlinks survive the translation.
        anchor_protected, anchor_tokens = _extract_anchor_tokens(sub_text)
        flag_protected, flag_tokens = _extract_flag_tokens(anchor_protected)
        tokens = anchor_tokens + flag_tokens
        translated_text = await _translate_by_lines(flag_protected, target_lang)

        if translated_text is None and anchor_tokens:
            # Providers that choke on the placeholders get a second chance with
            # the anchors stripped - a post without its link beats no post.
            logging.warning(f"No provider kept the anchor placeholders for {target_lang}, retrying without links")
            flag_protected, tokens = _extract_flag_tokens(sub_text)
            translated_text = await _translate_by_lines(flag_protected, target_lang)

    if not translated_text:
        # Let the failure propagate so the caller logs it to the bot log group
        # rather than publishing a corrupted or untranslated post.
        raise RuntimeError(f"All translation providers failed to produce a usable translation for {target_lang}")

    # Restore HTML tags and emojis by index
    translated_text = _restore_tokens(translated_text, tokens)

    translated_text = AMP_PATTERN.sub(r"&", translated_text)
    translated_text = QUOT_PATTERN.sub(r'"', translated_text)

    if not _html_is_valid(translated_text):
        # Never publish broken markup: a provider may have reordered tags even
        # when every placeholder was present, or left placeholder markers
        # behind. Telegram would reject the post ("can't parse entities"), so
        # send it as plain text instead.
        logging.warning(f"Translation for {target_lang} is not valid Telegram HTML - sending plain text")
        translated_text = _strip_formatting(_PLACEHOLDER_DEBRIS_RE.sub("", translated_text))

    logging.debug(f"translated text ----------------- {text, tokens, sub_text, translated_text}")
    _cache_store(cache_key, translated_text)
    return translated_text


# Pattern that matches t.me/<username>/<message_id> links (plain URL or inside href="...")
_INTERNAL_LINK_RE = re.compile(
    r'(https://t\.me/)' + re.escape(GERMAN.username) + r'/(\d+)',
    re.IGNORECASE,
)


async def rewrite_internal_links(
    text: str,
    lang_key: str,
    lang_username: str,
) -> str:
    """Replace t.me/<GERMAN.username>/<de_msg_id> links with the equivalent link
    in the destination language channel.

    For every match the DB is queried for the corresponding message ID in
    *lang_key*.  If a mapping is found the link is rewritten to
    t.me/<lang_username>/<lang_msg_id>; otherwise the original link is kept.
    """
    # Import here to avoid circular imports at module load time
    from data.db import get_lang_msg_id_for_de_msg_id

    if not _INTERNAL_LINK_RE.search(text):
        return text

    async def _replace(m: re.Match) -> str:
        de_msg_id = int(m.group(2))
        lang_msg_id: Optional[int] = await get_lang_msg_id_for_de_msg_id(de_msg_id, lang_key)
        if lang_msg_id is not None:
            return f"{m.group(1)}{lang_username}/{lang_msg_id}"
        # No mapping found – keep the original DE link
        return m.group(0)

    # re.sub does not support async callbacks; iterate manually
    result = text
    for m in list(_INTERNAL_LINK_RE.finditer(text)):
        replacement = await _replace(m)
        result = result.replace(m.group(0), replacement, 1)

    return result


def segment_text(text: str) -> str:
    segmenter = Segmenter(language='de', clean=False)

    tx = ""
    for s in segmenter.segment(text):
        if len(f"{tx} {s}") < TWEET_LENGTH - 20:
            tx += f" {s.lstrip()}"

    logging.debug(f"----- tx {tx} -----")

    return tx
