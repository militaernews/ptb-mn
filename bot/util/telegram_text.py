"""Helpers for Telegram's message text limits.

Telegram counts text and media captions in UTF-16 code units after parsing the
HTML markup, and rejects messages above 4096 characters (text) or 1024
(caption). Long news posts routinely exceed that - especially once the
translation and the channel footer are appended - so this module splits
HTML-formatted text into valid, self-contained chunks and truncates it when it
has to stay a single message (edits).
"""

import html
import re
from typing import Final, List, Optional, Tuple

# Tags Telegram's HTML parse mode understands. Anything else that merely looks
# like markup (e.g. "5 < 10" or "<unknown>") is treated as plain text.
_TELEGRAM_TAGS: Final[frozenset] = frozenset({
    "b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre",
    "blockquote", "a", "tg-spoiler", "tg-emoji",
})

_TAG_RE = re.compile(r"<(/?)([a-zA-Z-]+)((?:\s[^>]*)?)>")
_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|\w+);")
_TOKEN_RE = re.compile(rf"<[^>]*>|{_ENTITY_RE.pattern}|.", re.DOTALL)

# (kind, raw, visible length); kind is "tag" or "text". Tags don't count toward
# Telegram's limit, text and HTML entities count by their parsed length.
Token = Tuple[str, str, int]
OpenTag = Tuple[str, str]  # (name, raw opening tag)


def _utf16_length(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _tag_info(raw: str) -> Optional[Tuple[bool, str, bool]]:
    """(is_closing, name, is_self_closing) for a supported HTML tag, else None."""
    match = _TAG_RE.fullmatch(raw)
    if match is None:
        return None
    name = match.group(2).lower()
    if name not in _TELEGRAM_TAGS:
        return None
    return bool(match.group(1)), name, raw.endswith("/>")


def _tokenize(text: str) -> List[Token]:
    tokens: List[Token] = []
    for raw in _TOKEN_RE.findall(text):
        if raw.startswith("<") and _tag_info(raw) is not None:
            tokens.append(("tag", raw, 0))
        elif _ENTITY_RE.fullmatch(raw) is not None:
            tokens.append(("text", raw, _utf16_length(html.unescape(raw))))
        else:
            tokens.append(("text", raw, _utf16_length(raw)))
    return tokens


def _apply_tag(raw: str, stack: List[OpenTag]) -> None:
    info = _tag_info(raw)
    if info is None:
        return
    is_closing, name, is_self_closing = info
    if is_closing:
        for index in range(len(stack) - 1, -1, -1):
            if stack[index][0] == name:
                del stack[index:]
                break
    elif not is_self_closing:
        stack.append((name, raw))


def _closing_tags(stack: List[OpenTag]) -> str:
    return "".join(f"</{name}>" for name, _ in reversed(stack))


def visible_length(text: str) -> int:
    """Length as Telegram counts it: after parsing the HTML, in UTF-16 code units."""
    return sum(length for _, _, length in _tokenize(text))


def truncate_html(text: str, limit: int, ellipsis: str = "") -> str:
    """Cut *text* to at most *limit* visible characters, keeping valid HTML.

    Open tags at the cut point are closed so the result still parses.
    """
    if visible_length(text) <= limit:
        return text

    reserve = _utf16_length(ellipsis)
    out: List[str] = []
    stack: List[OpenTag] = []
    visible = 0
    for kind, raw, length in _tokenize(text):
        if kind == "tag":
            _apply_tag(raw, stack)
            out.append(raw)
            continue
        if visible + length > limit - reserve:
            break
        out.append(raw)
        visible += length

    while out and not out[-1].startswith("<") and out[-1].isspace():
        out.pop()
    out.append(ellipsis)
    out.append(_closing_tags(stack))
    return "".join(out)


def split_html(text: str, limit: int) -> List[str]:
    """Split HTML-formatted *text* into chunks of at most *limit* visible characters.

    Every chunk is valid standalone HTML: tags open at a split point are closed
    at the end of one chunk and reopened (with their original attributes) at the
    start of the next. Splits prefer whitespace near the limit over cutting a
    word in half.
    """
    if limit <= 0:
        raise ValueError("limit must be positive")

    tokens = _tokenize(text)
    chunks: List[str] = []
    carried: List[OpenTag] = []  # tags open at the start of the next chunk

    while tokens:
        chunk: List[str] = [raw for _, raw in carried]
        stack: List[OpenTag] = list(carried)
        visible = 0
        # (chunk index, visible length, stack, source index) of the last whitespace.
        last_space: Optional[Tuple[int, int, List[OpenTag], int]] = None
        index = 0

        while index < len(tokens):
            kind, raw, length = tokens[index]
            if kind == "tag":
                _apply_tag(raw, stack)
                chunk.append(raw)
                index += 1
                continue
            if visible and visible + length > limit:
                break
            if html.unescape(raw).isspace():
                last_space = (len(chunk), visible, list(stack), index)
            chunk.append(raw)
            visible += length
            index += 1

        if index >= len(tokens):
            chunks.append("".join(chunk) + _closing_tags(stack))
            break

        # Prefer the last whitespace before the overflow, unless that would leave
        # a nearly empty chunk. Otherwise cut exactly where the limit is reached.
        if last_space is not None and last_space[1] >= max(1, limit // 4):
            cut, _, stack_at_cut, source_index = last_space
            # The whitespace stays at the end of this chunk (invisible there), so
            # no separator is lost between the two messages.
            chunks.append("".join(chunk[:cut + 1]) + _closing_tags(stack_at_cut))
            tokens = tokens[source_index + 1:]
            carried = stack_at_cut
        else:
            while chunk and not chunk[-1].startswith("<") and chunk[-1].isspace():
                chunk.pop()
            chunks.append("".join(chunk) + _closing_tags(stack))
            tokens = tokens[index:]
            carried = stack

    return [chunk for chunk in chunks if chunk]
