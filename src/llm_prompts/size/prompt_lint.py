"""Deterministic wording checks for one line of prompt prose.

Code spans, double-quoted text, Jinja tags and link targets are skipped, so a
rule can still name the word it bans.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from typing import NamedTuple

MAX_SENTENCE_WORDS = 40
# A shorter sentence may repeat across files, as stock phrasing does.
MIN_REPEATED_WORDS = 8
LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")
BLOCK_START = re.compile(r"[#|><]|\{[%#]|([-*_])(?:[ \t]*\1){2,}[ \t]*$")
_FENCE = re.compile(r"`{3,}|~{3,}")
_CODE_INDENT = 4
_TAB_STOP = 4
_SKIPPED = re.compile(r'(`+).+?\1|"[^"]*"|\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}|\]\([^)]*\)')
# A sentence ends at . ! or ? and any Markdown closers, before a space, a Jinja
# tag or the line end, except in e.g. and i.e.
_SENTENCE_END = re.compile(
    r"((?<![eE]\.[gG])(?<![iI]\.[eE])[.!?][*_)\]]*)(?:\s+|(?=\{%)|$)"
)


def _words(*words: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.IGNORECASE)


CHECKS: dict[str, re.Pattern[str]] = {
    "banned-word": _words(
        "seams?", "corpus", "master", "slave", "whitelist", "blacklist"
    ),
    "non-ascii": re.compile(r"[^\x00-\x7f]"),
    "semicolon": re.compile(";"),
    "hedge": _words("probably", "perhaps", "maybe", "I think", "arguably"),
    "ai-word": _words(
        "actually",
        "additionally",
        "align with",
        "bolstered",
        "crucial",
        "deep dive",
        "delve",
        "enduring",
        "enhance",
        "garner",
        "interplay",
        "intricate",
        "intricacies",
        "meticulous",
        "meticulously",
        "pivotal",
        "quietly",
        "showcase",
        "testament",
        "valuable",
        "vibrant",
    ),
    "staged-opener": _words(
        "let's dive in",
        "let's explore",
        "let's break this down",
        "here's what you need to know",
        "now let's look at",
        "without further ado",
        "heads up",
        "quick note",
        "here's the thing",
        "the thing is",
        "let's be honest",
        "real talk",
    ),
}


def lint_line(line: str) -> list[str]:
    """Return the names of the checks a prose line fails.

    Args:
        line: One source line outside frontmatter and fenced code.
    """
    prose = _SKIPPED.sub("", line)
    return [name for name, pattern in CHECKS.items() if pattern.search(prose)]


class ProseLine(NamedTuple):
    """One source line outside frontmatter and fenced code."""

    number: int
    text: str | None
    lazy: bool


def prose_lines(text: str) -> Iterator[ProseLine]:
    """Yield the lines of a source outside frontmatter and fenced code.

    Frontmatter and lines inside ``` or ~~~ fences are skipped. A delimiter
    indented `_CODE_INDENT` or more past its list item's text is not a fence,
    and a fence ends where a line dedents out of its list item. Tabs indent
    to `_TAB_STOP`-column stops. A fence's opening line has no text. A lazy
    continuation is a column-0 prose line directly after a list item's line.

    Args:
        text: Source text.
    """
    from ..render.template import split_frontmatter

    lines = text.splitlines()
    split = split_frontmatter(text)
    start = len(split[0]) + 2 if split else 0
    fence, fence_column, in_item = "", 0, False
    columns: list[int] = []
    for number, line in enumerate(lines[start:], start + 1):
        stripped = line.lstrip()
        indent = len(line[: len(line) - len(stripped)].expandtabs(_TAB_STOP))
        if fence and stripped and indent < fence_column:
            fence = ""
        if stripped and not fence:
            columns = [c for c in columns if c <= indent]
        column = fence_column if fence else (columns[-1] if columns else 0)
        delimiter = _FENCE.match(stripped) if indent - column < _CODE_INDENT else None
        if fence:
            if (
                delimiter
                and delimiter[0].startswith(fence)
                and not stripped[delimiter.end() :].strip()
            ):
                fence = ""
            continue
        if delimiter:
            fence, fence_column, in_item = delimiter[0], column, False
            yield ProseLine(number, None, False)
            continue
        item = LIST_ITEM.match(line)
        lazy = False
        if not stripped or BLOCK_START.match(line):
            in_item = False
        elif item:
            in_item = True
            columns.append(len(line[: item.end()].expandtabs(_TAB_STOP)))
        elif in_item and line == stripped:
            lazy = True
        yield ProseLine(number, line, lazy)


def lint_text(text: str) -> list[tuple[int, str]]:
    """Return ``(line number, check name)`` for each check a prose line fails.

    Args:
        text: Source text. Frontmatter and fenced code are skipped.
    """
    return [
        (line.number, name)
        for line in prose_lines(text)
        if line.text is not None
        for name in lint_line(line.text)
    ]


def _mask(span: re.Match[str]) -> str:
    """Blank a skipped span's text, keeping Jinja tag delimiters.

    A link target becomes closers, so a sentence can end inside its link text.
    """
    if span[0].startswith("{%"):
        return "{%" + "x" * (len(span[0]) - 4) + "%}"
    if span[0].startswith("]("):
        return "]" + ")" * (len(span[0]) - 1)
    return "x" * len(span[0])


def _split_sentences(text: str) -> tuple[list[str], str]:
    """Split a line at sentence ends outside code spans, quotes and Jinja tags.

    Args:
        text: One stripped line of prose.

    Returns:
        The line's finished sentences, and the unfinished rest.
    """
    masked = _SKIPPED.sub(_mask, text)
    done, start = [], 0
    for end in _SENTENCE_END.finditer(masked):
        done.append(text[start : end.end(1)])
        start = end.end()
    return done, text[start:]


def sentences(lines: Iterable[tuple[int, str]]) -> Iterator[tuple[int, str]]:
    """Join wrapped prose lines into sentences.

    Args:
        lines: ``(line number, prose)`` pairs in source order. Empty prose ends
            a paragraph, so a sentence never runs past it.

    Yields:
        ``(first line number, sentence)`` pairs.
    """
    start, parts = 0, list[str]()
    for number, text in [*lines, (0, "")]:
        if not text.strip():
            if parts:
                yield start, " ".join(parts)
            parts = []
            continue
        done, rest = _split_sentences(text.strip())
        for piece in [*done, rest]:
            if not piece:
                continue
            start = start if parts else number
            parts.append(piece)
            if piece is not rest:
                yield start, " ".join(parts)
                parts = []


def word_count(sentence: str) -> int:
    """Count a sentence's prose words, without code spans and quoted text."""
    return len(_SKIPPED.sub(" ", sentence).split())
