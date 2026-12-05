"""Cline-hooks plugin that blocks commit, PR and issue text that breaks the wording checks."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, cast

from cline_hooks.core.plugin import HookResult, HooksPlugin
from cline_hooks.core.vocabulary import PluginScope
from cline_hooks.handlers.search_scope import effective_cwd

from ..prompt_lint import lint_text
from .commit_guard import _parse
from .gate import guards_active
from .shell.nodes import HEREDOC_BODY

if TYPE_CHECKING:
    import logging

    from cline_hooks.handlers.commands import ParsedCommand

BLOCKING_CHECKS = ("banned-word", "non-ascii", "semicolon")
_STDIN = "-"
_TEXT, _FILE = "text", "file"
_COMMIT_FLAGS = {"m": _TEXT, "message": _TEXT, "F": _FILE, "file": _FILE}
_GH_FLAGS = {
    "t": _TEXT,
    "title": _TEXT,
    "b": _TEXT,
    "body": _TEXT,
    "F": _FILE,
    "body-file": _FILE,
}
_FORMS = {
    ("git", "commit"): ("commit message", _COMMIT_FLAGS),
    ("gh", "pr", "create"): ("PR text", _GH_FLAGS),
    ("gh", "pr", "edit"): ("PR text", _GH_FLAGS),
    ("gh", "issue", "create"): ("issue text", _GH_FLAGS),
    ("gh", "issue", "comment"): ("issue text", _GH_FLAGS),
}


def _flag_values(words: list[str], flags: dict[str, str]) -> list[tuple[str, str]]:
    """Return the ``(kind, value)`` of each flag in ``flags`` among the words, for `-x v`, `-xv`, `-qx v`, `--name v` and `--name=v`."""
    found: list[tuple[str, str]] = []
    rest = iter(words)
    for word in rest:
        if word.startswith("--"):
            name, equals, value = word[2:].partition("=")
            if name in flags:
                found.append((flags[name], value if equals else next(rest, "")))
        elif word.startswith("-") and word != _STDIN:
            for position, letter in enumerate(word[1:], 2):
                if letter in flags:
                    found.append((flags[letter], word[position:] or next(rest, "")))
                    break
    return found


def _form(cmd: ParsedCommand) -> tuple[str, dict[str, str], list[str]] | None:
    """Return the text source name, flags and remaining words of a command that carries commit, PR or issue text, or None."""
    words = [cmd.name, *cmd.words]
    for names, (source, flags) in _FORMS.items():
        if tuple(words[: len(names)]) == names:
            return source, flags, words[len(names) :]
    return None


def _file_text(cwd: str, name: str) -> str:
    """Return the text of a file named by a flag, or an empty string where it cannot be read."""
    try:
        return (Path(cwd) / name).read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def _heredoc_bodies(line: str) -> list[str]:
    """Return the body of each heredoc in the shell line."""
    return [
        m[0].removeprefix(m["op"] + m["rest"]).removesuffix(m["word"])
        for m in HEREDOC_BODY.finditer(line)
    ]


def failures(command: str, root: str) -> list[tuple[str, int, str]]:
    """Return ``(source, line number, check)`` for each blocking check the commit, PR and issue text in the shell line fails."""
    commands = _parse(command) or []
    texts: list[tuple[str, str]] = []
    for index, cmd in enumerate(commands):
        form = _form(cmd)
        if form is None:
            continue
        source, flags, words = form
        cwd = effective_cwd(commands, index, root)
        for kind, value in _flag_values(words, flags):
            if kind == _FILE and value != _STDIN:
                texts.append((source, _file_text(cwd, value)))
            elif kind == _TEXT or value == _STDIN:
                texts.append((source, value))
    if any("<<" in text or text == _STDIN for _, text in texts):
        texts += [(texts[0][0], body) for body in _heredoc_bodies(command)]
    return [
        (source, number, check)
        for source, text in texts
        for number, check in lint_text(text)
        if check in BLOCKING_CHECKS
    ]


class ArtifactText(HooksPlugin):
    """Blocks a commit, PR or issue whose text has a banned word, a non-ASCII character or a semicolon."""

    def on_hook(
        self, hook_name: str, *, logger: logging.Logger, **kwargs: object
    ) -> HookResult | None:
        """Return a block naming each failed check and line on PreShell."""
        if not guards_active() or hook_name != PluginScope.PRE_SHELL:
            return None
        roots = cast("list[str]", kwargs.get("workspace_roots") or [])
        found = failures(
            cast("str", kwargs.get("command") or ""),
            roots[0] if roots else os.getcwd(),
        )
        if not found:
            return None
        return HookResult(
            block="Blocked: this text breaks the wording rules.\n"
            + "\n".join(
                f"  [{check}] {source} at line {number} - reword the line."
                for source, number, check in dict.fromkeys(found)
            )
        )
