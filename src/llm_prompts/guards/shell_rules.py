"""Cline-hooks plugin that blocks or corrects shell patterns the rule text no longer states under pi."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, cast

from cline_hooks.core.plugin import HookResult, HooksPlugin, hookimpl
from cline_hooks.core.vocabulary import PluginScope
from cline_hooks.handlers.commands import CommandRule, ParsedCommand, extract_commands

from .gate import guards_active
from .git_directory import git_directory, is_linked_worktree, subcommand_at

_PI_VARS = Path(__file__).parents[1] / "prompts" / "pi" / "vars.json"
_ASK_TOOL = json.loads(_PI_VARS.read_text(encoding="utf-8"))["TOOL_ASK_QUESTION"]

_PORT_MESSAGE = (
    "MUST NOT kill processes by port. "
    "MUST run `lsof -i :<port>` to read the PID, then `kill <pid>` in a separate command."
)
_DASH_LETTERS = re.compile(r"(?<!\S)-([a-zA-Z]+)")
_VOLUME_MESSAGE = (
    "MUST NOT delete a Docker volume to reset state - it may hold pre-existing data. "
    'MUST delete only the specific test rows, e.g. with `psql -c "DELETE FROM <table> WHERE <condition>"` or `sqlite3 <db> "DELETE ..."`. '
    f"Where the whole volume must go, MUST call the `{_ASK_TOOL}` tool and ask the user to remove it."
)

_INLINE_JSON_MESSAGE = (
    "MUST extract or filter JSON by running `jq` (e.g. `jq -r '.version' package.json` "
    "or `<command> | jq '<filter>'`), not an inline `python -c` or `node -e` script."
)
_PYTHON = re.compile(r"python[\d.]*")
_SCRIPT_FLAGS = {
    "python": ({"-c"}, {"-W", "-X"}),
    "node": (
        {"-e", "--eval", "-p", "--print", "-pe", "-ep"},
        {"-r", "--require", "--import", "--loader"},
    ),
}
_JSON_CALL = re.compile(r"\bjson\.(loads?|tool)\b|JSON\.parse")

_SET_OPTIONS = re.compile(r"[-+][a-zA-Z]+")
_LITERAL_WORD = re.compile(r"[\w./:=@%+,^-]+")
_ERREXIT_ADVICE = "MUST check each command's exit code with `<command> || exit 1`."
_BARE_SET_MESSAGE = (
    "MUST NOT use set -e. MUST NOT pass `set` only words that may expand to nothing - it prints every shell variable. "
    f"MUST remove the `set` call, or pass literal options such as `set -u`. {_ERREXIT_ADVICE}"
)
_ERREXIT_NOTE = f"Removed `-e` from `set`: MUST NOT use set -e. {_ERREXIT_ADVICE}"

_STASH_MESSAGE = (
    "MUST NOT use `git stash` in a linked worktree: every worktree shares one stash list, "
    "so a pop or apply can take another session's stash. "
    "MUST save changes with `git diff > <file>.patch` and `git apply <file>.patch`, or a temp commit."
)
_STASH_READS = {"list", "show", "create"}


def _sets_errexit_option(cmd: ParsedCommand, _all: list[ParsedCommand]) -> bool:
    """Report `set -o errexit`, also grouped like `-eo errexit`."""
    return "errexit" in cmd.args and any(
        flag[1:2] != "-" and "o" in flag[1:] for flag in cmd.flags
    )


class _MaybeBareSet(Exception):
    """A `set -e` whose remaining words may expand to nothing, so it would print every shell variable."""


def _set_edits(command: Any) -> list[tuple[int, int, str]]:
    """Return the (start, end, text) edits that take `-e` out of a parsed `set` command, else none."""
    words = [part for part in command.parts if part.kind == "word"]
    if not words or words[0].word != "set":
        return []
    edits: list[tuple[int, int, str]] = []
    kept = 0
    sets_something = False
    arguments = iter(words[1:])
    for word in arguments:
        if not _SET_OPTIONS.fullmatch(word.word):
            rest = [word, *arguments]
            kept += len(rest)
            sets_something |= any(_LITERAL_WORD.fullmatch(w.word) for w in rest)
            break
        letters = word.word[1:]
        stripped = letters.replace("e", "") if word.word[0] == "-" else letters
        if stripped != letters:
            edits.append((*word.pos, f"-{stripped}" if stripped else ""))
        kept += bool(stripped)
        sets_something |= bool(stripped) or stripped == letters
        if "o" in letters:
            value = next(arguments, None)
            kept += value is not None
    if not edits:
        return []
    if kept and not sets_something:
        raise _MaybeBareSet
    if not kept:
        edits.append((*words[0].pos, "true"))
    return edits


def _all_set_edits(node: Any) -> list[tuple[int, int, str]]:
    """Return the `-e` removals of every `set` command under the parsed node."""
    edits = _set_edits(node) if node.kind == "command" else []
    children = [
        *(getattr(node, "parts", None) or []),
        *(getattr(node, "list", None) or []),
        *([node.command] if getattr(node, "command", None) else []),
        *([node.output] if hasattr(getattr(node, "output", None), "kind") else []),
    ]
    return edits + [edit for child in children for edit in _all_set_edits(child)]


def _without_errexit(command: str) -> str | None:
    """Return the shell line without `-e` in its `set` commands, or None where it has none.

    Raises:
        _MaybeBareSet: A `set -e` would be left with only words that may expand to nothing.
    """
    import bashlex  # type: ignore[import-untyped]
    import bashlex.errors  # type: ignore[import-untyped]

    try:
        edits = [
            edit for node in bashlex.parse(command) for edit in _all_set_edits(node)
        ]
    except (bashlex.errors.ParsingError, NotImplementedError):
        return None
    for start, end, text in sorted(edits, reverse=True):
        if not text:
            start = len(command[:start].rstrip(" \t"))
        command = command[:start] + text + command[end:]
    return command if edits else None


def _lists_pids_by_port(text: str) -> bool:
    """Report options that, together, list the PIDs on a port: `-t` and `-i`."""
    return {"t", "i"} <= set("".join(_DASH_LETTERS.findall(text)))


def _kill_of_lsof(cmd: ParsedCommand, _all: list[ParsedCommand]) -> bool:
    """Report a kill whose argument is an `lsof` that lists PIDs by port."""
    return any("lsof" in arg and _lists_pids_by_port(arg) for arg in cmd.args)


def _lsof_into_kill(cmd: ParsedCommand, all_commands: list[ParsedCommand]) -> bool:
    """Report an `lsof` that lists PIDs by port in a line that also kills."""
    kills = any(
        c.name == "kill" or (c.name == "xargs" and "kill" in c.args)
        for c in all_commands
    )
    return kills and _lists_pids_by_port(" ".join(cmd.flags))


def _runtime(name: str) -> str:
    """Return the `_SCRIPT_FLAGS` key of a Python or Node command name, else an empty string."""
    return "python" if _PYTHON.fullmatch(name) else "node" if name == "node" else ""


def _inline_script(name: str, words: list[str]) -> str:
    """Return the inline script a Python, Node or `uv run` command line runs, else an empty string."""
    if name == "uv":
        rest = words[words.index("run") + 1 :] if "run" in words else []
        program = next((i for i, word in enumerate(rest) if _runtime(word)), None)
        return (
            ""
            if program is None
            else _inline_script(rest[program], rest[program + 1 :])
        )
    runtime = _runtime(name)
    if not runtime:
        return ""
    script_flags, value_flags = _SCRIPT_FLAGS[runtime]
    takes_value = False
    for word, after in zip(words, [*words[1:], ""]):
        if takes_value:
            takes_value = False
        elif word in script_flags:
            return after
        elif word[:1] != "-":
            return ""
        else:
            takes_value = word in value_flags
    return ""


def _parses_json_inline(command: str) -> bool:
    """Report a shell line that runs an inline Python or Node script that parses JSON."""
    import bashlex
    import bashlex.errors

    try:
        commands = extract_commands(bashlex.parse(command))
    except (bashlex.errors.ParsingError, NotImplementedError):
        return False
    return any(_JSON_CALL.search(_inline_script(c.name, c.words)) for c in commands)


def _stashes(cmd: ParsedCommand) -> bool:
    """Report a `git stash` that changes the stash list."""
    words = cmd.words[subcommand_at(cmd.words) :]
    return (
        cmd.name == "git"
        and words[:1] == ["stash"]
        and (words[1:2] or [""])[0] not in _STASH_READS
    )


def _stashes_in_linked_worktree(command: str, roots: list[str]) -> bool:
    """Report a shell line that runs a `git stash` that changes the stash list in a linked worktree."""
    import bashlex
    import bashlex.errors

    try:
        commands = extract_commands(bashlex.parse(command))
    except (bashlex.errors.ParsingError, NotImplementedError):
        return False
    return any(
        _stashes(cmd) and is_linked_worktree(git_directory(commands, index, roots))
        for index, cmd in enumerate(commands)
    )


def _removes_volumes(cmd: ParsedCommand, _all: list[ParsedCommand]) -> bool:
    """Report `docker compose down` with `-v` or `--volumes`, and `docker volume rm|prune`."""
    compose_down = (
        cmd.name == "docker-compose" or "compose" in cmd.args
    ) and "down" in cmd.args
    return (compose_down and bool({"-v", "--volumes"} & set(cmd.flags))) or (
        "volume" in cmd.args and bool({"rm", "remove", "prune"} & set(cmd.args))
    )


class ShellRules(HooksPlugin):
    """Contributes command rules for `set -o errexit`, kill by port and Docker volume removal, blocks inline JSON scripts and `git stash` in a linked worktree, and drops `-e` from `set`."""

    def on_hook(
        self, hook_name: str, *, logger: logging.Logger, **kwargs: object
    ) -> HookResult | None:
        """Block inline JSON scripts and `git stash` in a linked worktree, else return the shell line without `-e` in its `set` calls, where the guards are active."""
        if hook_name != PluginScope.PRE_SHELL or not guards_active():
            return None
        command = cast("str", kwargs.get("command") or "")
        if _parses_json_inline(command):
            return HookResult(block=_INLINE_JSON_MESSAGE)
        roots = cast("list[str]", kwargs.get("workspace_roots") or [])
        if _stashes_in_linked_worktree(command, roots):
            return HookResult(block=_STASH_MESSAGE)
        try:
            fixed = _without_errexit(command)
        except _MaybeBareSet:
            return HookResult(block=_BARE_SET_MESSAGE)
        if fixed is None:
            return None
        return HookResult(updated_input={"command": fixed}, notes=[_ERREXIT_NOTE])

    @hookimpl
    def command_rules(self) -> list[CommandRule]:
        """Return the rules where the guards are active, else none."""
        if not guards_active():
            return []
        return [
            CommandRule(
                command="set",
                message=f"MUST NOT use set -o errexit. {_ERREXIT_ADVICE}",
                validator=_sets_errexit_option,
            ),
            CommandRule(
                command="fuser", blocked_flags=frozenset({"-k"}), message=_PORT_MESSAGE
            ),
            CommandRule(command="kill", message=_PORT_MESSAGE, validator=_kill_of_lsof),
            CommandRule(
                command="lsof", message=_PORT_MESSAGE, validator=_lsof_into_kill
            ),
            CommandRule(
                command="docker", message=_VOLUME_MESSAGE, validator=_removes_volumes
            ),
            CommandRule(
                command="docker-compose",
                message=_VOLUME_MESSAGE,
                validator=_removes_volumes,
            ),
        ]
