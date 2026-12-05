"""Cline-hooks plugin that makes an agent read a skill, rule or workflow file in full before it filters one."""

from __future__ import annotations

import dataclasses
import glob
import logging
import os
from pathlib import Path
from typing import cast

from cline_hooks.core.plugin import HookResult, HooksPlugin
from cline_hooks.core.state import PluginStateStore
from cline_hooks.core.vocabulary import CanonicalHook, CanonicalTool, PluginScope
from cline_hooks.handlers.commands import extract_commands
from cline_hooks.handlers.search_scope import effective_cwd

from .gate import guards_active

READ_CAP_LINES = 2000
READ_CAP_BYTES = 50 * 1024
_RULE_FILES = frozenset({"SKILL.md", "AGENTS.md", "CLAUDE.md"})
_RULE_DIRS = frozenset({"rules", "workflows"})
_SKILL_PART_DEPTH = 3
_SHELL_READERS = frozenset(
    {
        "cat",
        "grep",
        "rg",
        "head",
        "tail",
        "sed",
        "awk",
        "less",
        "more",
        "nl",
        "bat",
        "tac",
        "cut",
    }
)
_SEARCHERS = frozenset({"grep", "rg"})
_PATTERN_READERS = _SEARCHERS | {"sed", "awk"}
_PATTERN_FLAGS = frozenset({"-e", "-f", "--regexp", "--file", "--expression"})
_NO_CONTENT_FLAGS = frozenset(
    {"--files-with-matches", "--files-without-match", "--count", "--quiet"}
)
_NO_CONTENT_LETTERS = {"grep": frozenset("lLcq"), "rg": frozenset("lcq")}
_AGENT_ROOTS = frozenset(
    {".pi", ".claude", ".clinerules", ".codex", ".kiro", ".gemini", ".agents"}
)


@dataclasses.dataclass
class _Reads:
    """The last line read in order from line 1 per file path, and the paths read or written in full."""

    covered: dict[str, int] = dataclasses.field(default_factory=dict)
    full: list[str] = dataclasses.field(default_factory=list)

    def mark_full(self, key: str) -> None:
        """Record a path as read in full, so later edits that add lines keep it read."""
        if key not in self.full:
            self.full.append(key)


_store = PluginStateStore("full-reads.json", _Reads)


def _installed_rule_dirs() -> set[Path]:
    """Return each agent's installed rules and workflows directory."""
    from ..install import _get_dirs

    return {
        dest.resolve()
        for dests in _get_dirs().values()
        for kind, dest in dests.items()
        if kind in _RULE_DIRS
    }


def _is_guarded(path: Path) -> bool:
    """Report a skill file, a skill part, or a rule or workflow file."""
    if path.suffix != ".md" or not path.is_file():
        return False
    if path.name in _RULE_FILES:
        return True
    if path.parent.name in _RULE_DIRS and _AGENT_ROOTS & {*path.parts}:
        return True
    if path.parent in _installed_rule_dirs():
        return True
    return any(
        (parent / "SKILL.md").is_file() for parent in path.parents[:_SKILL_PART_DEPTH]
    )


def _capped_end(lines: list[str], start: int) -> int:
    """Return the last line one uncapped read from `start` returns, under the read tool's line and byte caps."""
    size = 0
    for number, line in enumerate(lines[start - 1 : start - 1 + READ_CAP_LINES], start):
        size += len(line.encode())
        if size > READ_CAP_BYTES:
            return max(number - 1, start)
    return min(len(lines), start - 1 + READ_CAP_LINES)


def _message(path: Path, covered: int) -> str:
    """Return the block message for a partial read or shell filter of `path`."""
    resume = f" from line {covered + 1}" if covered else ""
    return (
        f"MUST read {path} in full before following or filtering it: a skill, rule or workflow read in part loses detail. "
        f"Read it with the read tool{resume}, without a limit, and continue each capped read from the next line."
    )


def _check_read(
    task_id: str, path: Path, start: int, end: int | None
) -> HookResult | None:
    """Block a read that skips lines not yet read or stops early on a file under the read cap, else record it."""
    lines = path.read_text(errors="replace").splitlines(keepends=True)
    key = str(path)

    def apply(state: _Reads) -> HookResult | None:
        covered = state.covered.get(key, 0)
        if key in state.full:
            return None
        over_cap = (
            len(lines) > READ_CAP_LINES
            or sum(len(line.encode()) for line in lines) > READ_CAP_BYTES
        )
        if start > covered + 1 or (
            end is not None and end < len(lines) and not over_cap
        ):
            return HookResult(block=_message(path, covered))
        state.covered[key] = max(
            covered, min(end or len(lines), _capped_end(lines, start))
        )
        if state.covered[key] >= len(lines):
            state.mark_full(key)
        return None

    return _store.update(task_id, apply)


def _check_shell(task_id: str, command: str, cwd: str) -> HookResult | None:
    """Block a shell reader of a skill, rule or workflow file not yet read in full."""
    import bashlex  # type: ignore[import-untyped]
    import bashlex.errors  # type: ignore[import-untyped]

    try:
        commands = extract_commands(bashlex.parse(command))
    except (bashlex.errors.ParsingError, NotImplementedError):
        return None
    reads = _store.get(task_id)
    covered = reads.covered
    unread: list[Path] = []
    for index, cmd in enumerate(commands):
        if cmd.name not in _SHELL_READERS or (
            cmd.name in _SEARCHERS and _shows_no_content(cmd.name, cmd.flags)
        ):
            continue
        base = effective_cwd(commands, index, cwd)
        skips_pattern = cmd.name in _PATTERN_READERS and not _PATTERN_FLAGS & {
            *cmd.flags
        }
        for arg in [
            *(cmd.args[1:] if skips_pattern else cmd.args),
            *cmd.redirect_inputs,
        ]:
            matches = glob.glob(os.path.expanduser(arg), root_dir=base) or [arg]
            for path in (Path(base, match).resolve() for match in matches):
                if str(path) not in reads.full and _is_guarded(path):
                    unread.append(path)
    if not unread:
        return None
    return HookResult(
        block="\n".join(_message(path, covered.get(str(path), 0)) for path in unread)
    )


def _shows_no_content(name: str, flags: list[str]) -> bool:
    """Report grep or rg options that print only file names, counts or nothing."""
    return any(
        flag in _NO_CONTENT_FLAGS
        or (
            flag[:1] == "-"
            and flag[1:2] != "-"
            and _NO_CONTENT_LETTERS[name] & {*flag[1:]}
        )
        for flag in flags
    )


def _credit_write(task_id: str, path: Path) -> None:
    """Count a guarded file the agent just wrote as read in full."""
    if not _is_guarded(path):
        return
    _store.update(task_id, lambda state: state.mark_full(str(path)))


def _resolved(cwd: str, parameters: object) -> Path:
    """Return the absolute path a file tool call names."""
    path = parameters.get("path") if isinstance(parameters, dict) else None
    return (Path(cwd) / os.path.expanduser(str(path or ""))).resolve()


# Update prompts/shared/rules/hooks-llm-prompts.md if this guard's behavior changes.
class FullReadGuard(HooksPlugin):
    """Blocks a partial read or shell filter of a skill, rule or workflow file until the agent has read it in full."""

    def on_hook(
        self, hook_name: str, *, logger: logging.Logger, **kwargs: object
    ) -> HookResult | None:
        """Check pi read calls and shell lines that read a guarded file, where the guards are active."""
        if not guards_active():
            return None
        task_id = cast("str", kwargs.get("task_id") or "")
        roots = cast("list[str]", kwargs.get("workspace_roots") or [])
        cwd = roots[0] if roots else os.getcwd()
        if (
            hook_name == PluginScope.TRACK_TOOL_USE
            and kwargs.get("tool_name") == CanonicalTool.WRITE
        ):
            _credit_write(task_id, _resolved(cwd, kwargs.get("parameters")))
            return None
        if hook_name == CanonicalHook.PRE_COMPACT:
            _store.reset(task_id)
            return None
        if hook_name == PluginScope.PRE_SHELL:
            return _check_shell(task_id, cast("str", kwargs.get("command") or ""), cwd)
        if (
            hook_name != CanonicalHook.PRE_TOOL_USE
            or kwargs.get("tool_name") != CanonicalTool.READ
        ):
            return None
        parameters = cast("dict[str, object]", kwargs.get("parameters") or {})
        path = _resolved(cwd, parameters)
        if not _is_guarded(path):
            return None
        start = parameters.get("start_line")
        end = parameters.get("end_line")
        return _check_read(
            task_id,
            path,
            start if isinstance(start, int) else 1,
            end if isinstance(end, int) else None,
        )
