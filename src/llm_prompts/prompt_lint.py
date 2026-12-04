"""Deterministic wording checks for one line of prompt prose.

Code spans, double-quoted text, Jinja tags and link targets are skipped, so a
rule can still name the word it bans.
"""

from __future__ import annotations

import re

MAX_SENTENCE_WORDS = 40
_SKIPPED = re.compile(r'(`+).+?\1|"[^"]*"|\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}|\]\([^)]*\)')
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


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
    found = [name for name, pattern in CHECKS.items() if pattern.search(prose)]
    # shortcut: counts a sentence's words within one line, so a sentence wrapped
    # across lines is measured in parts. Join wrapped lines if that lets yap through.
    if any(
        len(sentence.split()) > MAX_SENTENCE_WORDS
        for sentence in _SENTENCE_END.split(prose)
    ):
        found.append("long-sentence")
    return found
