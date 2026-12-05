"""Deterministic wording checks for one line of prompt prose.

Code spans, double-quoted text, Jinja tags and link targets are skipped, so a
rule can still name the word it bans.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

MAX_SENTENCE_WORDS = 40
# A shorter sentence may repeat across files, as stock phrasing does.
MIN_REPEATED_WORDS = 8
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
