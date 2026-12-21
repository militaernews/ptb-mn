"""Look up loaded war-rhetoric terms in the German dictionary resource.

The resource (bot/res/dictionary/de.md) is the long-form translation
dictionary: one bullet per term, with its literal meaning, its function in
the Russia-Ukraine discourse, a perspective label and a recommended German
rendering. This module only indexes it - it never rewrites posted text.
Name normalisation for posts stays in util/dictionary.py.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from pathlib import Path

RESOURCE = Path(__file__).resolve().parent.parent / "res" / "dictionary" / "de.md"

_ENTRY = re.compile(r"^- \*\*(?P<term>.+?)\*\* \[(?P<lang>RU|UK|EN|DE)\]")


@dataclass(frozen=True)
class Entry:
    term: str
    lang: str
    body: str
    aliases: tuple[str, ...]


def _normalise(text: str) -> str:
    text = text.lower().replace("’", "'").replace("`", "'")
    text = re.sub(r"[„“”\"«»*_]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip(" .:;,-")


def _aliases(term: str) -> tuple[str, ...]:
    """Index a term by its full form and by every slash-separated variant."""
    variants = {term}
    for part in re.split(r"\s*/\s*", term):
        part = re.sub(r"\([^)]*\)", "", part).strip()
        if part:
            variants.add(part)
    out = []
    for variant in variants:
        normalised = _normalise(variant)
        # Single letters and very short fragments would match everywhere.
        if len(normalised) >= 3 or " " in normalised:
            out.append(normalised)
    return tuple(dict.fromkeys(out))


def _strip_markdown(text: str) -> str:
    text = text.replace("**", "").replace("`", "")
    text = re.sub(r"(?<!\w)\*(?!\s)|(?<!\s)\*(?!\w)", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _load() -> list[Entry]:
    entries: list[Entry] = []
    seen: set[str] = set()
    for line in RESOURCE.read_text(encoding="utf-8").splitlines():
        match = _ENTRY.match(line)
        if not match:
            continue
        term = _strip_markdown(match.group("term"))
        lang = match.group("lang")
        rest = line[match.end():].lstrip(" ·")
        body = _strip_markdown(rest)
        key = _normalise(term)
        if key in seen:
            continue
        seen.add(key)
        entries.append(Entry(term=term, lang=lang, body=body, aliases=_aliases(term)))
    return entries


ENTRIES: list[Entry] = _load()

_INDEX: dict[str, Entry] = {}
for _entry in ENTRIES:
    for _alias in _entry.aliases:
        _INDEX.setdefault(_alias, _entry)


def lookup(query: str, limit: int = 3) -> list[Entry]:
    """Exact match first, then entries whose alias contains the query."""
    query = _normalise(query)
    if not query:
        return []
    exact = _INDEX.get(query)
    if exact:
        return [exact]
    hits: list[Entry] = []
    for alias, entry in _INDEX.items():
        if query in alias and entry not in hits:
            hits.append(entry)
            if len(hits) >= limit:
                break
    return hits


def scan(text: str, limit: int = 5) -> list[Entry]:
    """Entries whose term occurs in a free text, longest term first."""
    normalised = _normalise(text)
    hits: list[Entry] = []
    for alias in sorted(_INDEX, key=len, reverse=True):
        if alias not in normalised:
            continue
        entry = _INDEX[alias]
        if entry not in hits:
            hits.append(entry)
            if len(hits) >= limit:
                break
    return hits


def format_entry(entry: Entry) -> str:
    """Telegram-HTML rendering of one entry."""
    return f"<b>{html.escape(entry.term)}</b> [{entry.lang}]\n{html.escape(entry.body)}"
