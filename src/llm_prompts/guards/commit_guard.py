"""Cline-hooks plugin that blocks a commit or push until the tests passed on the same files."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, NotRequired, TypedDict, cast

from cline_hooks.core.plugin import HookResult, HooksPlugin
from cline_hooks.core.vocabulary import CanonicalHook, CanonicalTool, PluginScope
from cline_hooks.handlers.commands import (
    ParsedCommand,
    extract_commands,
    is_read_only_git,
)
from cline_hooks.handlers.search_scope import effective_cwd

from .. import home
from .gate import guards_active
from .receipts import ReceiptStore, review_block, reviewed, tree_fingerprint

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable

TEST_COMMAND_ENV = "PI_CONTEXT_TEST_CMD"
_PROMPTS = Path(__file__).parent.parent / "prompts"
_UNCHAINED = re.compile(r";|\||\n|(?<![&<>])&(?![&>])")
_ECHOED_EXIT = re.compile(r";\s*echo\s+(\w+)=\$\?\s*$")
_READ_ONLY_AFTER_TEST = frozenset({"echo", "printf", "true", "pwd", "ls", "cat"})
_TIMEOUT_VALUE_OPTIONS = frozenset({"-k", "--kill-after", "-s", "--signal"})
_UV_RUN_OPTIONS = frozenset({"--frozen", "--locked", "--offline", "--no-sync"})
_LOCKFILE_TOOLS = {
    "uv.lock": ("uv",),
    "pnpm-lock.yaml": ("pnpm", "node"),
    "package-lock.json": ("npm", "node"),
    "Cargo.lock": ("cargo", "rustc"),
    "yarn.lock": ("yarn", "node"),
    "bun.lock": ("bun",),
    "bun.lockb": ("bun",),
}
_SKIPPED_RUN = (
    "echo 'Skipped: the tests already passed on these exact files and tool versions.'"
)
_HEREDOC_BODY = re.compile(
    r"(?P<op><<(?P<dash>-)?\s*(?P<escape>\\?)(?P<quote>['\"]?)(?P<word>\w+)(?P=quote))"
    r"(?P<rest>[^\n]*\n).*?^(?(dash)\t*)(?P=word)$",
    re.DOTALL | re.MULTILINE,
)
_UNPARSED_RUN = "\0unparsed"
_UNPARSED_NOTE = "The test run was not counted: the shell line did not parse (for example, an unclosed parenthesis). Run the test command alone."
_BEFORE_RUN = "\0before run"
_UNSTAGED_FIXES = "\0unstaged fixes"
_START_UNSEEN = "\0start unseen"
_MARKS_KEPT = 64
_IN_PROGRESS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD")
_PUSH_IN_PROGRESS = (*_IN_PROGRESS, "REVERT_HEAD", "BISECT_LOG")
_GIT_VALUE_OPTIONS = (
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
)
_PUSH_VALUE_OPTIONS = ("--repo", "-o", "--push-option", "--receive-pack", "--exec")
_PUSH_REF_OPTIONS = ("--all", "--branches", "--mirror", "--tags")
_WHOLE_TREE_ADD_OPTIONS = frozenset({"all", "update"})
_PARTIAL_ADD_OPTIONS = frozenset(
    {"dry-run", "patch", "intent-to-add", "refresh"}
    | {"ignore-removal", "no-all", "pathspec-from-file"}
)
_INDEX_EDITING_ADD_OPTIONS = frozenset({"interactive", "edit"})
_UNSAFE_STEP_KINDS = frozenset(
    {"assignment", "commandsubstitution", "processsubstitution"}
)


class _Match(TypedDict):
    pattern: str
    file: NotRequired[str]


class _Gate(TypedDict):
    command: NotRequired[str]
    pattern: NotRequired[str | list[str]]
    all: NotRequired[list[str]]
    any: NotRequired[list[str]]
    match: NotRequired[_Match]


def _shell_nodes(line: str) -> list[Any] | None:
    """Return the bashlex nodes of a shell line, or None where it does not parse.

    Where the line does not parse as it is, the literal body of each heredoc whose delimiter is quoted is left out, and the result counts only where each such delimiter ends its word and starts a heredoc redirect, and the rest of its line holds no quote, backtick, `$(` or line continuation.
    """
    import bashlex  # type: ignore[import-untyped]
    import bashlex.ast  # type: ignore[import-untyped]
    import bashlex.errors  # type: ignore[import-untyped]

    try:
        return cast("list[Any]", bashlex.parse(line))
    except (bashlex.errors.ParsingError, IndexError):
        pass
    text, rewritten, end = "", set(), 0
    for m in _HEREDOC_BODY.finditer(line):
        if m["escape"] or m["quote"]:
            if not re.match(r"[\s;&|<>()]", m["rest"]) or re.search(
                r"['\"`]|\$\(|\\\n", m["rest"]
            ):
                return None
            text += line[end : m.start()]
            rewritten.add(len(text))
            text += f"<<{m['word']}{m['rest']}{m['word']}"
            end = m.end()
    try:
        nodes = bashlex.parse(text + line[end:]) if rewritten else None
    except (bashlex.errors.ParsingError, IndexError):
        return None
    redirects: set[int] = set()

    class Collect(bashlex.ast.nodevisitor):  # type: ignore[misc]
        def visitnode(self, n: Any) -> None:
            if n.kind == "redirect" and n.type == "<<":
                redirects.add(n.pos[0])

    for node in nodes or []:
        Collect().visit(node)
    return cast("list[Any]", nodes) if nodes and rewritten <= redirects else None


def _parse(command: str) -> list[ParsedCommand] | None:
    """Return the commands of a shell line, or None where it does not parse."""
    nodes = _shell_nodes(command)
    return None if nodes is None else extract_commands(nodes)


def _root(workspace_roots: list[str]) -> str:
    """Return the directory a shell call starts in."""
    return workspace_roots[0] if workspace_roots else os.getcwd()


def _repo(directory: str) -> tuple[Path, Path] | None:
    """Return the top level and git directory of the repo holding the directory, or None."""
    result = subprocess.run(
        ["git", "-C", directory, "rev-parse", "--show-toplevel", "--absolute-git-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = result.stdout.splitlines()
    return (
        (Path(lines[0]), Path(lines[1]))
        if result.returncode == 0 and len(lines) == 2
        else None
    )


@dataclass(frozen=True)
class _TestRun:
    """What counts as a repo's test run, or the block a broken gate gives."""

    label: str
    command: list[str] | None = None
    patterns: tuple[re.Pattern[str], ...] = ()
    error: str | None = None

    def matches(self, words: list[str]) -> bool:
        """Report whether the words are the command, or match a pattern in full, ignoring `uv run` lockfile or sync options."""
        stripped = _without_uv_run_options(words)
        if self.command is not None:
            return stripped == _without_uv_run_options(self.command) or (
                self.command == ["just"] and _just_with_uv_run(words)
            )
        return any(
            regex.fullmatch(shlex.join(candidate))
            for candidate in (words, stripped)
            for regex in self.patterns
        )


def _from_command(command: str) -> _TestRun:
    """Return the test run of an exact command."""
    return _TestRun(f"`{command}`", shlex.split(command))


def _from_gate(gate: _Gate, source: Path) -> _TestRun:
    """Return the test run of a gate from the source file, with an error where a pattern does not compile."""
    if "command" in gate:
        return _from_command(gate["command"])
    pattern = gate.get("pattern", [])
    regexes = [pattern] if isinstance(pattern, str) else pattern
    compiled = []
    for regex in regexes:
        try:
            compiled.append(re.compile(regex))
        except re.error as error:
            return _TestRun(
                "",
                error=f"MUST fix the test gate pattern `{regex}` in {source}: {error}.",
            )
    return _TestRun(
        "a command matching " + " or ".join(f"`{regex}`" for regex in regexes),
        patterns=tuple(compiled),
    )


def _installed(command: str, toplevel: Path) -> bool:
    """Return whether the command's program is an executable path from the repo top level, or on PATH."""
    program = shlex.split(command)[0]
    return (
        shutil.which(str(toplevel / program) if "/" in program else program) is not None
    )


def _gate_files(toplevel: Path, removed: set[str]) -> Callable[[str], bool]:
    """Return the check of whether a path from the repo top level counts for gate detection: it is on disk, not in ``removed`` and, on an orphan branch, in the index too."""

    def git(*args: str) -> str:
        return os.fsdecode(
            subprocess.run(
                ["git", "-C", str(toplevel), *args], capture_output=True, check=False
            ).stdout
        )

    orphan = not git("rev-parse", "-q", "--verify", "HEAD") and git(
        "for-each-ref", "--count=1", "refs/heads"
    )
    return lambda name: (
        not _removed(toplevel / name, toplevel, removed)
        and (toplevel / name).exists()
        and (not orphan or bool(git("ls-files", "-z", "--", name)))
    )


def _removed(path: Path, toplevel: Path, removed: set[str]) -> bool:
    """Return whether the path is one of the ``removed`` repo-relative names, or a directory holding only files among them."""
    if not removed:
        return False
    files = (
        [path] if not path.is_dir() else [f for f in path.rglob("*") if not f.is_dir()]
    )
    return bool(files) and all(
        f.relative_to(toplevel).as_posix() in removed for f in files
    )


def _detected_gate(toplevel: Path, removed: set[str]) -> _TestRun | None:
    """Return the test run of the gate overlay, then core, test-gates.json detects without the ``removed`` paths, or None."""
    from ..install import _discover_overlay_paths
    from ..overlay_merge import TEST_GATES, merged_test_gates

    present = _gate_files(toplevel, removed)

    gates = [
        (cast("_Gate", gate), root / TEST_GATES)
        for root in [*_discover_overlay_paths(quiet=True), _PROMPTS]
        for gate in merged_test_gates([root])
    ]
    for gate, source in gates:
        if "command" not in gate and "pattern" not in gate:
            continue
        if "command" in gate and not _installed(gate["command"], toplevel):
            continue
        every = gate.get("all", [])
        some = gate.get("any")
        match = gate.get("match")
        if not all(map(present, every)):
            continue
        if some is not None and not any(map(present, some)):
            continue
        file = match and (
            match.get("file")
            or next((n for n in [*every, *(some or [])] if present(n)), None)
        )
        if match and not (
            file
            and present(file)
            and re.search(
                match["pattern"],
                (toplevel / file).read_text(encoding="utf-8", errors="replace"),
                re.MULTILINE,
            )
        ):
            continue
        return _from_gate(gate, source)
    return None


def _test_gate(toplevel: Path, removed: set[str] | None = None) -> _TestRun | None:
    """Return the repo's test run: the env setting as a command, else the gate detected without the ``removed`` paths, else None."""
    configured = os.environ.get(TEST_COMMAND_ENV)
    return (
        _from_command(configured)
        if configured
        else _detected_gate(toplevel, removed or set())
    )


def _run_fingerprint(toplevel: Path) -> str:
    """Return the tree fingerprint with the versions of the tools of each lockfile."""
    tools = [
        tool
        for lockfile, lockfile_tools in _LOCKFILE_TOOLS.items()
        if (toplevel / lockfile).exists()
        for tool in lockfile_tools
    ]
    return tree_fingerprint(toplevel, tools)


def _run_key(toplevel: Path, directory: str, words: list[str]) -> str:
    """Return the receipt key of a test run: its directory relative to the repo, then its command."""
    return (
        f"{os.path.relpath(os.path.realpath(directory), toplevel)}\0{shlex.join(words)}"
    )


def _gate_words(words: list[str]) -> list[str]:
    """Drop a leading `timeout [options] <duration>` from the words."""
    if words[0] != "timeout":
        return words
    index = 1
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in _TIMEOUT_VALUE_OPTIONS else 1
    return words[index + 1 :]


def _without_uv_run_options(words: list[str]) -> list[str]:
    """Drop the lockfile or sync options that directly follow a leading `uv run`."""
    if words[:2] != ["uv", "run"]:
        return words
    index = 2
    while index < len(words) and words[index] in _UV_RUN_OPTIONS:
        index += 1
    return [*words[:2], *words[index:]]


def _just_with_uv_run(words: list[str]) -> bool:
    """Report whether the words are `just --set uv_run <value>` with a value of `uv run` and only lockfile or sync options."""
    if len(words) != 4 or words[:3] != ["just", "--set", "uv_run"]:
        return False
    value = words[3].split()
    return value[:2] == ["uv", "run"] and _UV_RUN_OPTIONS.issuperset(value[2:])


def _decided(
    commands: list[ParsedCommand], line: str, tool_result: str | None, *, started: bool
) -> list[int]:
    """Return the indexes of the unpiped steps whose result decides the shell call: the last step, every step joined by `&&` that only read-only steps writing no file follow, or the only simple command after the last `;` or newline, redirected to a file and followed by `; echo <name>=$?`, whose last `<name>=` line in the result is `<name>=0`, unchecked where the call has only started."""
    steps = [index for index, cmd in enumerate(commands) if cmd.name != "cd"]
    echoed = _ECHOED_EXIT.search(line)
    if steps and echoed:
        start = _echoed_step_start(line)
        steps = [
            index
            for index in steps
            if start is not None and commands[index].name_end > start
        ]
        codes = re.findall(rf"^{echoed[1]}=(\d+)$", tool_result or "", re.MULTILINE)
        if (
            len(steps) != 2
            or not commands[steps[0]].redirect_outputs
            or not (started or codes[-1:] == ["0"])
        ):
            return []
        steps = steps[:1]
    elif _UNCHAINED.search(line):
        steps = steps[-1:]
    return [
        index
        for index in steps
        if not commands[index].piped_from
        and not any(other.piped_from is commands[index] for other in commands)
        and not any(
            later.name not in _READ_ONLY_AFTER_TEST
            or any(target != "/dev/null" for target in later.redirect_outputs)
            for later in commands[index + 1 :]
        )
    ]


def _is_operator(node: Any, *ops: str) -> bool:
    """Report whether the bashlex node is one of the operators ``ops``."""
    return node is not None and node.kind == "operator" and node.op in ops


def _echoed_step_start(line: str) -> int | None:
    """Return where the step before the line's last `; echo` starts, or None unless that step is one simple command that only `;`, a newline or `cd <dir> &&` steps separate from earlier steps."""
    nodes = _shell_nodes(line)
    if nodes is None:
        return None
    parts: list[Any] = []
    for node in nodes:
        parts += [None, *(node.parts if node.kind == "list" else [node])]
    before = len(parts) - 4
    while (
        before > 1
        and _is_operator(parts[before], "&&")
        and parts[before - 1] is not None
        and parts[before - 1].kind == "command"
        and getattr(parts[before - 1].parts[0], "word", None) == "cd"
    ):
        before -= 2
    if before < 0 or not all(
        part is None or _is_operator(part, ";", "\n")
        for part in (parts[before], parts[-2])
    ):
        return None
    step = parts[-3]
    return step.pos[0] if step is not None and step.kind == "command" else None


def _step(
    commands: list[ParsedCommand], index: int, roots: list[str]
) -> tuple[Path, str, list[str]] | None:
    """Return the repo top level, directory and gate words of the command at ``index``, or None outside a repo. The words name the program as typed, or by its basename where only that matches the gate."""
    cmd = commands[index]
    directory = effective_cwd(commands, index, roots[0] if roots else os.getcwd())
    repo = _repo(directory)
    if not repo:
        return None
    typed, base = (
        _gate_words([name, *cmd.words])
        for name in (cmd.typed_name or cmd.name, cmd.name)
    )
    gate = typed != base and _test_gate(repo[0])
    return (
        repo[0],
        directory,
        base if gate and not gate.matches(typed) and gate.matches(base) else typed,
    )


def _gate_run(
    commands: list[ParsedCommand], index: int, roots: list[str]
) -> tuple[Path, str, list[str]] | None:
    """Return the repo top level, directory and words of the command at ``index`` where it is the repo's test run, else None."""
    step = _step(commands, index, roots)
    gate = step and _test_gate(step[0])
    return step if step and gate and gate.matches(step[2]) else None


def _git_diff(toplevel: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    """Run `git diff` between the index and working tree of the repo, without external diff or text conversion."""
    return subprocess.run(
        ["git", "-C", str(toplevel), "diff", "--no-ext-diff", "--no-textconv", *args],
        capture_output=True,
        check=False,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )


def _unstaged(toplevel: Path) -> dict[str, str]:
    """Return a hash of the working tree content and mode of each tracked file whose content or mode differs from the index."""
    # shortcut: hashes every unstaged file twice (git blob and sha256) on each marked shell call, so large unstaged binaries slow each call; hash by stat (size, mtime) once that cost shows up.
    git = ["git", "-C", str(toplevel)]
    run = partial(subprocess.run, capture_output=True, check=False)
    fields = os.fsdecode(run([*git, "diff-files", "-z"]).stdout).split("\0")
    entries = {
        name: meta[1:].split(" ")
        for meta, name in zip(fields[::2], fields[1::2], strict=False)
    }
    present = [
        (name, blob)
        for name, (old_mode, new_mode, blob, *_) in entries.items()
        if old_mode == new_mode
        and new_mode in ("100644", "100755")
        and not {"\n", "\r"} & set(name)
        and not name.startswith('"')
        and (toplevel / name).is_file()
    ]
    touched: set[str] = set()
    if present:
        hashed = run(
            [*git, "hash-object", "--stdin-paths"],
            input=os.fsencode("\n".join(name for name, _ in present)),
        )
        worktree = os.fsdecode(hashed.stdout).split()
        if hashed.returncode == 0 and len(worktree) == len(present):
            touched = {
                name
                for (name, blob), new in zip(present, worktree, strict=True)
                if blob == new
            }
    return {
        name: hashlib.sha256(
            b"file\0" + new_mode.encode() + b"\0" + path.read_bytes()
            if path.is_file()
            else b"none"
        ).hexdigest()
        for name, (_, new_mode, *_) in entries.items()
        if name not in touched and (path := toplevel / name)
    }


def _add_mark(key: str, snapshot: dict[str, str], old: str | None) -> str:
    """Return the stored start snapshots with the snapshot under the key as the latest, keeping the latest ones."""
    marks = json.loads(old or "{}")
    marks.pop(key, None)
    marks[key] = snapshot
    return json.dumps(dict(list(marks.items())[-_MARKS_KEPT:]))


def _drop_mark(key: str, old: str | None) -> str:
    """Return the stored start snapshots without the one under the key."""
    return json.dumps({k: v for k, v in json.loads(old or "{}").items() if k != key})


def _change_paths(added: set[str], removed: set[str], old: str | None) -> str:
    """Return the stored paths with the added ones and without the removed ones."""
    return json.dumps(sorted({*json.loads(old or "[]"), *added} - removed))


def _dirty(toplevel: Path) -> bool:
    """Report whether the repo has uncommitted or untracked changes."""
    status = subprocess.run(
        ["git", "-C", str(toplevel), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )
    return bool(status.stdout.strip())


def _git_out(toplevel: Path, *args: str) -> str | None:
    """Return a git command's stripped output, or None where it fails."""
    result = subprocess.run(
        ["git", "-C", str(toplevel), *args], capture_output=True, text=True, check=False
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _subcommand_at(words: list[str]) -> int:
    """Return the index of the git subcommand in the words after `git`, past the global options and their values."""
    index = 0
    while index < len(words) and words[index].startswith("-"):
        index += 2 if words[index] in _GIT_VALUE_OPTIONS else 1
    return index


def _push_remote(toplevel: Path) -> str:
    """Return the remote a git push that names none sends to, as git picks it for the current branch."""
    branch = _git_out(toplevel, "symbolic-ref", "-q", "--short", "HEAD")
    keys = [
        f"branch.{branch}.pushRemote",
        "remote.pushDefault",
        f"branch.{branch}.remote",
    ]
    return next(
        (remote for key in keys if (remote := _git_out(toplevel, "config", key))),
        "origin",
    )


def _push_refspecs(toplevel: Path, words: list[str]) -> tuple[str, list[str]]:
    """Return the remote and the refspecs a git push sends, with `HEAD` for a push that names none, and none for a delete or a push of refs by option."""
    positional: list[str] = []
    by_option = False
    args = iter(words[_subcommand_at(words) + 1 :])
    for word in args:
        if word in ("-d", "--delete"):
            return "", []
        by_option = by_option or word in _PUSH_REF_OPTIONS
        if word in _PUSH_VALUE_OPTIONS:
            next(args, "")
        elif not word.startswith("-"):
            positional.append(word)
    refspecs = positional[1:] or ([] if by_option else ["HEAD"])
    return (positional[0] if positional else _push_remote(toplevel)), refspecs


def _push_target(toplevel: Path, refspec: str) -> tuple[str, str] | None:
    """Return the source and the destination branch of a refspec, or None where it sends no commit to a branch."""
    source, colon, destination = refspec.removeprefix("+").partition(":")
    if not colon:
        destination = source
        if source in ("HEAD", "@"):
            destination = (
                _git_out(toplevel, "symbolic-ref", "-q", "--short", "HEAD") or ""
            )
    branch = destination.removeprefix("refs/heads/")
    tag = f"refs/tags/{source.removeprefix('refs/tags/')}"
    if (
        not source
        or not branch
        or branch.startswith("refs/")
        or _git_out(toplevel, "rev-parse", "--verify", "-q", tag)
    ):
        return None
    return source, branch


def _unreviewed(toplevel: Path, refspecs: list[str]) -> bool:
    """Report whether a refspec sends a branch other than `origin/HEAD`'s whose diff against it had no clean review.

    shortcut: an `--all` or `--mirror` push goes unchecked, upgrade when such a push skips a review.
    """
    default = _git_out(toplevel, "rev-parse", "--abbrev-ref", "origin/HEAD") or ""
    return any(
        target[1] != default.partition("/")[2] and not reviewed(toplevel, target[0])
        for spec in refspecs
        if (target := _push_target(toplevel, spec))
    )


def _emptied_branch(toplevel: Path, remote: str, refspec: str) -> str | None:
    """Return a message where the refspec sends a commit with nothing beyond the remote default branch to another remote branch that holds commits beyond it, else None.

    shortcut: reads the remote from its remote-tracking refs, so a URL remote, a remote without `<remote>/HEAD` or `origin/HEAD`, a branch not fetched yet and an `--all` or `--mirror` push go unchecked, upgrade when such a push empties a PR branch.
    """
    target = _push_target(toplevel, refspec)
    default = _git_out(
        toplevel, "rev-parse", "--abbrev-ref", f"{remote}/HEAD"
    ) or _git_out(toplevel, "rev-parse", "--abbrev-ref", "origin/HEAD")
    if not target or not default or target[1] == default.partition("/")[2]:
        return None
    source, branch = target
    lost = _git_out(
        toplevel,
        "rev-list",
        "--count",
        f"refs/remotes/{remote}/{branch}",
        "--not",
        default,
    )
    ahead = _git_out(toplevel, "rev-list", "--count", source, "--not", default)
    if lost in (None, "0") or ahead != "0":
        return None
    return f"MUST NOT git push {refspec}: {source} holds no commits beyond {default}, so the push would drop {remote}/{branch}'s commits and close its PR. If this reset is intentional, run the exact same command again to proceed."


def _blocked_once(store: str, toplevel: Path, command: str) -> bool:
    """Report whether to block the command in the repo: True the first time, False when it runs again right after its block."""
    retries = ReceiptStore(home.state_dir(store))
    if retries.fresh(toplevel, command):
        retries.record(toplevel, "")
        return False
    retries.record(toplevel, command)
    return True


def _push_block(repo: tuple[Path, Path], words: list[str], command: str) -> str | None:
    """Return a block message where a git push sends HEAD mid-operation, or empties a remote branch unless the command runs again right after its block, else None."""
    remote, refspecs = _push_refspecs(repo[0], words)
    if any((repo[1] / marker).exists() for marker in _PUSH_IN_PROGRESS) and any(
        spec.removeprefix("+").startswith(("HEAD", "@")) for spec in refspecs
    ):
        return "MUST finish or abort the rebase, merge, cherry-pick, revert or bisect in progress before git push of HEAD: HEAD is not the branch's real tip yet."
    emptied = next(
        (
            block
            for spec in refspecs
            if (block := _emptied_branch(repo[0], remote, spec))
        ),
        None,
    )
    return (
        emptied
        if emptied and _blocked_once("empty-push-blocks.json", repo[0], command)
        else None
    )


def _git_verb(cmd: ParsedCommand) -> str | None:
    """Return `commit` or `push` where the command is a git commit or push, else None."""
    if cmd.name != "git" or is_read_only_git(cmd):
        return None
    subcommand = cmd.words[_subcommand_at(cmd.words) :][:1]
    return subcommand[0] if subcommand in (["commit"], ["push"]) else None


def _git_directory(commands: list[ParsedCommand], index: int, roots: list[str]) -> str:
    """Return the directory the command at ``index`` runs git in, following each ``-C``, ``--work-tree`` and ``--git-dir`` option before the subcommand, as git does."""
    directory = effective_cwd(commands, index, roots[0] if roots else os.getcwd())
    words = iter(commands[index].words)
    for word in words:
        if not word.startswith("-"):
            break
        option, _, attached = word.partition("=")
        if option in _GIT_VALUE_OPTIONS and not attached:
            attached = next(words, "")
        if word.startswith("-C") and option != "-C":
            option, attached = "-C", word[2:]
        if option == "-C" or option == "--work-tree":
            directory = os.path.join(
                directory, os.path.expandvars(os.path.expanduser(attached))
            )
        elif option == "--git-dir":
            directory = os.path.dirname(
                os.path.join(
                    directory, os.path.expandvars(os.path.expanduser(attached))
                )
            )
    return directory


@dataclass(frozen=True)
class _OptionSpec:
    """The options of a git command, from its `-h` list."""

    short: dict[str, str]
    long: tuple[str, ...]
    value: frozenset[str] = frozenset()
    attached_value: frozenset[str] = frozenset()

    def parse(self, words: list[str]) -> tuple[set[str], list[str]] | None:
        """Return the full option names and the pathspecs of the arguments, or None where an option is unknown or ambiguous."""
        names = [*self.long, *(f"no-{name}" for name in self.long)]
        options: set[str] = set()
        pathspecs: list[str] = []
        rest = iter(words)
        for word in rest:
            if word == "--":
                pathspecs.extend(rest)
            elif word.startswith("--"):
                name, equals, _ = word[2:].partition("=")
                matches = (
                    [name]
                    if name in names
                    else [full for full in names if full.startswith(name)]
                )
                if len(matches) != 1:
                    return None
                options.add(matches[0])
                if matches[0] in self.value and not equals:
                    next(rest, None)
            elif word.startswith("-") and word != "-":
                for position, letter in enumerate(word[1:], 2):
                    if letter not in self.short:
                        return None
                    options.add(self.short[letter])
                    if self.short[letter] in self.value | self.attached_value:
                        if self.short[letter] in self.value and position == len(word):
                            next(rest, None)
                        break
            else:
                pathspecs.append(word)
        return options, pathspecs


_ADD_SHORT_OPTIONS = {
    "n": "dry-run",
    "v": "verbose",
    "i": "interactive",
    "p": "patch",
    "e": "edit",
    "f": "force",
    "u": "update",
    "N": "intent-to-add",
    "A": "all",
}
_ADD_OPTIONS = _OptionSpec(
    _ADD_SHORT_OPTIONS,
    (
        *_ADD_SHORT_OPTIONS.values(),
        *("renormalize", "ignore-removal", "refresh", "ignore-errors"),
        *("ignore-missing", "sparse", "chmod", "pathspec-from-file"),
        "pathspec-file-nul",
    ),
    frozenset({"chmod", "pathspec-from-file"}),
)
_COMMIT_SHORT_OPTIONS = {
    "q": "quiet",
    "v": "verbose",
    "F": "file",
    "m": "message",
    "c": "reedit-message",
    "C": "reuse-message",
    "s": "signoff",
    "t": "template",
    "e": "edit",
    "S": "gpg-sign",
    "a": "all",
    "i": "include",
    "p": "patch",
    "o": "only",
    "n": "no-verify",
    "z": "null",
    "u": "untracked-files",
}
_COMMIT_OPTIONS = _OptionSpec(
    _COMMIT_SHORT_OPTIONS,
    (
        *_COMMIT_SHORT_OPTIONS.values(),
        *("author", "date", "fixup", "squash", "reset-author", "trailer"),
        *("cleanup", "status", "interactive", "verify", "dry-run", "short"),
        *("branch", "ahead-behind", "porcelain", "long", "amend"),
        *("post-rewrite", "pathspec-from-file", "pathspec-file-nul"),
    ),
    frozenset(
        {"file", "message", "reedit-message", "reuse-message", "template"}
        | {"author", "date", "fixup", "squash", "trailer", "cleanup"}
        | {"pathspec-from-file"}
    ),
    frozenset({"gpg-sign", "untracked-files"}),
)


_RM_SHORT_OPTIONS = {"n": "dry-run", "r": "recursive", "f": "force", "q": "quiet"}
_RM_OPTIONS = _OptionSpec(
    _RM_SHORT_OPTIONS,
    (
        *_RM_SHORT_OPTIONS.values(),
        *("cached", "ignore-unmatch", "sparse", "pathspec-from-file"),
        "pathspec-file-nul",
    ),
    frozenset({"pathspec-from-file"}),
)


def _removed_earlier(
    command: str,
    commands: list[ParsedCommand],
    index: int,
    roots: list[str],
    toplevel: Path,
) -> set[str]:
    """Return the repo-relative names of the tracked files that the `git rm` steps right before the command at ``index`` delete from disk, in the repo at ``toplevel``.

    Only `git rm`, `git add` and `cd` steps may sit between such a removal and the command, in a line of simple commands joined to it by `&&`.
    A negated step, or one with an assignment or a substitution, ends the scan. A dry run, a removal from the index alone or one with a glob counts for none.
    """
    removed: set[str] = set()
    steps = _chained_steps(command, index)
    if steps is None:
        return removed
    for earlier in reversed(range(index)):
        cmd = commands[earlier]
        if (
            steps[earlier].kind != "command"
            or _kinds(steps[earlier]) & _UNSAFE_STEP_KINDS
        ):
            break
        if cmd.name == "cd":
            continue
        words = cmd.words[_subcommand_at(cmd.words) :]
        if cmd.name != "git" or words[:1] not in (["rm"], ["add"]):
            break
        directory = _git_directory(commands, earlier, roots)
        repo = _repo(directory)
        parsed = _RM_OPTIONS.parse(words[1:])
        if words[0] == "add" or not repo or repo[0] != toplevel or not parsed:
            continue
        if (
            parsed[1]
            and not parsed[0] & {"dry-run", "cached", "pathspec-from-file"}
            and not any(set(pathspec) & set("*?[") for pathspec in parsed[1])
        ):
            removed |= _ls_files(directory, "--", *parsed[1])
    return removed


def _and_chain(command: str, count: int) -> list[Any] | None:
    """Return the bashlex nodes of the line's first ``count`` simple commands, or None unless `&&` alone joins them."""
    nodes = _shell_nodes(command)
    if nodes is None or len(nodes) != 1:
        return None
    parts = nodes[0].parts if nodes[0].kind == "list" else [nodes[0]]
    leading = parts[: 2 * count - 1]
    commands = leading[::2]
    return (
        commands
        if len(commands) == count
        and all(part.kind == "command" for part in commands)
        and all(part.kind == "operator" and part.op == "&&" for part in leading[1::2])
        else None
    )


def _kinds(node: Any) -> set[str]:
    """Return the kinds of the bashlex node and of every node inside it, leaving out a `$(cat <<EOF ...)` substitution, which only prints its heredoc."""
    import bashlex.ast

    kinds: set[str] = set()

    class Collect(bashlex.ast.nodevisitor):  # type: ignore[misc]
        def visitnode(self, n: Any) -> None:
            parts = getattr(getattr(n, "command", None), "parts", [])
            if not (
                n.kind == "commandsubstitution"
                and [part.kind for part in parts] == ["word", "redirect"]
                and parts[0].word == "cat"
                and parts[1].type in ("<<", "<<-")
            ):
                kinds.add(n.kind)

    Collect().visit(node)
    return kinds


def _ls_files(directory: str, *args: str) -> set[str]:
    """Return the repo-relative names `git ls-files` lists in the directory, or none where it fails."""
    listed = subprocess.run(
        ["git", "-C", directory, "ls-files", "--full-name", "-z", *args],
        capture_output=True,
        check=False,
    )
    return (
        {name for name in os.fsdecode(listed.stdout).split("\0") if name}
        if listed.returncode == 0
        else set()
    )


def _named(names: set[str]) -> str:
    """Return the names as a list of code spans, with undecodable bytes escaped."""
    return ", ".join(
        f"`{os.fsencode(name).decode(errors='backslashreplace')}`"
        for name in sorted(names)
    )


def _add_prefix(toplevel: Path, names: set[str]) -> str | None:
    """Return a `git -C <toplevel> add -- <names> &&` prefix that stages the names before a `git commit` in the same shell call, or None where a name cannot sit in a code span or is not valid UTF-8."""
    try:
        for name in names:
            name.encode()
    except UnicodeEncodeError:
        return None
    if any("\n" in name or "`" in name for name in names):
        return None
    pathspecs = [f":(literal){name}" for name in sorted(names)]
    return f"{shlex.join(['git', '-C', str(toplevel), 'add', '--', *pathspecs])} &&"


def _chained_steps(command: str, index: int) -> list[Any] | None:
    """Return the bashlex nodes of the line's simple commands up to the one at ``index``, or None unless `&&` alone joins them and that command has no assignment or substitution."""
    steps = _and_chain(command, index + 1)
    if steps is None or _kinds(steps[index]) & _UNSAFE_STEP_KINDS:
        return None
    return steps


def _left_out(directory: str, words: list[str], names: set[str]) -> set[str]:
    """Return the names a `git commit` with the arguments leaves out of the commit, by its pathspecs."""
    parsed = _COMMIT_OPTIONS.parse(words)
    if parsed is None or "pathspec-from-file" in parsed[0]:
        return names
    options, pathspecs = parsed
    if not pathspecs or "include" in options:
        return set()
    return names - _ls_files(directory, "--", *pathspecs)


def _staged_by_commit(directory: str, words: list[str]) -> set[str]:
    """Return the repo-relative names of the tracked, changed files that a `git commit -a` with the arguments stages."""
    parsed = _COMMIT_OPTIONS.parse(words)
    if parsed is None or "all" not in parsed[0] or parsed[1]:
        return set()
    return _ls_files(directory, "-m", "--", ":/")


def _added_earlier(
    command: str,
    commands: list[ParsedCommand],
    index: int,
    roots: list[str],
    toplevel: Path,
) -> set[str]:
    """Return the repo-relative names of the tracked, changed files that the `git add` steps right before the command at ``index`` stage in full.

    Only `git add` and `cd` steps may sit between such an add and the command, in a line of simple commands joined to it by `&&`.
    An add that edits the index by hand counts for none.
    Neither does any add before a step, or the command itself, with an assignment or a substitution.
    """
    added: set[str] = set()
    steps = _chained_steps(command, index)
    if steps is None:
        return added
    for earlier in reversed(range(index)):
        cmd = commands[earlier]
        if _kinds(steps[earlier]) & _UNSAFE_STEP_KINDS:
            break
        if cmd.name == "cd":
            continue
        words = cmd.words[_subcommand_at(cmd.words) :]
        if cmd.name != "git" or words[:1] != ["add"]:
            break
        directory = _git_directory(commands, earlier, roots)
        repo = _repo(directory)
        parsed = _ADD_OPTIONS.parse(words[1:])
        if not parsed or parsed[0] & _INDEX_EDITING_ADD_OPTIONS:
            break
        if not repo or repo[0] != toplevel:
            continue
        options, pathspecs = parsed
        if options & _PARTIAL_ADD_OPTIONS or not (
            pathspecs or options & _WHOLE_TREE_ADD_OPTIONS
        ):
            continue
        added |= _ls_files(directory, "-m", "--", *(pathspecs or [":/"]))
    return added


class CommitGuard(HooksPlugin):
    """Records passing test runs and blocks a commit or push without one on the current files."""

    def on_hook(
        self, hook_name: str, *, logger: logging.Logger, **kwargs: object
    ) -> HookResult | None:
        """Dispatch a shell event to the receipt recording or the commit check."""
        if not guards_active():
            return None
        if hook_name == PluginScope.PRE_SHELL:
            command = cast("str", kwargs.get("command") or "")
            roots = cast("list[str]", kwargs.get("workspace_roots") or [])
            self._mark(command, roots)
            return self._skip(command, roots) or self._check(command, roots)
        if (
            hook_name == CanonicalHook.POST_TOOL_USE
            and kwargs.get("tool_name") == CanonicalTool.SHELL
            and kwargs.get("success")
        ):
            return self._record(
                cast("dict[str, str]", kwargs.get("parameters") or {}),
                cast("list[str]", kwargs.get("workspace_roots") or []),
                cast("str | None", kwargs.get("tool_result")),
            )
        return None

    def _record(
        self,
        parameters: dict[str, str],
        workspace_roots: list[str],
        tool_result: str | None,
    ) -> HookResult | None:
        """Store a receipt where a passing call's result shows the repo's test command passed as a step that decides the call. The start of the run must have been seen. The files it left changed but unstaged are stored, so a commit waits until they are staged."""
        line = parameters.get("command", "")
        if "action" in parameters:
            return None
        commands = _parse(line)
        if commands is None:
            return self._unparsed(line, workspace_roots)
        for index in _decided(commands, line, tool_result, started=False):
            run = _gate_run(commands, index, workspace_roots)
            if run:
                toplevel, directory, words = run
                receipts, key = ReceiptStore(), _run_key(*run)
                marks = receipts.update(
                    toplevel,
                    _BEFORE_RUN,
                    partial(_drop_mark, key),
                )
                started = json.loads(marks or "{}").get(key)
                if started is None:
                    receipts.record(toplevel, tree_fingerprint(toplevel), _START_UNSEEN)
                    return None
                after = _unstaged(toplevel)
                changed = {
                    name
                    for name in started.keys() | after.keys()
                    if started.get(name) != after.get(name)
                }
                if changed:
                    receipts.update(
                        toplevel,
                        _UNSTAGED_FIXES,
                        partial(_change_paths, changed, set()),
                    )
                receipts.record(toplevel, tree_fingerprint(toplevel))
                receipts.record(
                    toplevel,
                    _run_fingerprint(toplevel),
                    _run_key(toplevel, directory, words),
                )
                return None
        return None

    def _mark(self, command: str, workspace_roots: list[str]) -> None:
        """Store the repo's unstaged changes at the start of each step that may decide the shell line, keeping the latest marks per repo, so the record of a test run finds the files it changed."""
        commands = _parse(command) or []
        for index in _decided(commands, command, None, started=True):
            step = commands[index].name not in _READ_ONLY_AFTER_TEST and _step(
                commands, index, workspace_roots
            )
            if step:
                ReceiptStore().update(
                    step[0],
                    _BEFORE_RUN,
                    partial(_add_mark, _run_key(*step), _unstaged(step[0])),
                )

    def _unparsed(self, line: str, workspace_roots: list[str]) -> HookResult | None:
        """Mark the repo's current files and return a note where an unparsed line names the repo's test command."""
        repo = _repo(_root(workspace_roots))
        gate = repo and _test_gate(repo[0])
        if not repo or not gate or not gate.command:
            return None
        named = r"\s+".join(map(re.escape, gate.command))
        if not re.search(
            rf"(?<![\w-]){named}(?![\w-])", _HEREDOC_BODY.sub(r"\g<op>\g<rest>", line)
        ):
            return None
        ReceiptStore().record(repo[0], tree_fingerprint(repo[0]), _UNPARSED_RUN)
        return HookResult(notes=[_UNPARSED_NOTE])

    def _skip(self, command: str, workspace_roots: list[str]) -> HookResult | None:
        """Return a replacement command that skips a test run by itself where the same command last passed on the same files and tool versions."""
        commands = _parse(command)
        if not commands or len(commands) > 1 or _UNCHAINED.search(command):
            return None
        run = _gate_run(commands, 0, workspace_roots)
        if (
            not run
            or commands[0].redirect_outputs
            or not ReceiptStore().fresh(
                run[0], _run_fingerprint(run[0]), _run_key(*run)
            )
        ):
            return None
        return HookResult(
            updated_input={"command": _SKIPPED_RUN},
            fallback_notes=[
                "MUST NOT run the tests again: they already passed on these exact files and tool versions."
            ],
        )

    def _check(self, command: str, workspace_roots: list[str]) -> HookResult | None:
        """Return a block for a git commit or push in a repo whose tests have not passed on its current files."""
        commands = _parse(command)
        for index, cmd in enumerate(commands or []):
            if (
                commands
                and cmd.name == "gh"
                and cmd.words[:2] == ["pr", "create"]
                and not _asks_help(cmd.words, 2)
            ):
                repo = _repo(effective_cwd(commands, index, _root(workspace_roots)))
                if repo and _unreviewed(repo[0], ["HEAD"]):
                    return HookResult(block=review_block("gh pr create"))
            verb = _git_verb(cmd)
            if verb is None or commands is None:
                continue
            directory = _git_directory(commands, index, workspace_roots)
            repo = _repo(directory)
            if not repo:
                continue
            in_progress = any((repo[1] / marker).exists() for marker in _IN_PROGRESS)
            pushed = verb == "push" and _push_block(repo, cmd.words, command)
            if pushed:
                return HookResult(block=pushed)
            if verb == "push" and _unreviewed(
                repo[0], _push_refspecs(repo[0], cmd.words)[1]
            ):
                return HookResult(block=review_block("git push"))
            gate = _test_gate(
                repo[0],
                _removed_earlier(command, commands, index, workspace_roots, repo[0])
                if verb == "commit"
                else set(),
            )
            if not gate or in_progress:
                continue
            if verb == "push" and _dirty(repo[0]):
                return HookResult(
                    block="MUST commit or stash all changes before git push."
                )
            if gate.error:
                return HookResult(block=gate.error)
            receipts, fingerprint = ReceiptStore(), tree_fingerprint(repo[0])
            fixes = json.loads(receipts.stored(repo[0], _UNSTAGED_FIXES) or "[]")
            if fixes:
                words = cmd.words[_subcommand_at(cmd.words) + 1 :]
                unadded = (
                    set(fixes)
                    - _added_earlier(command, commands, index, workspace_roots, repo[0])
                    - (
                        _staged_by_commit(directory, words)
                        if verb == "commit"
                        else set()
                    )
                )
                pathspecs = [f":(literal){name}" for name in sorted(unadded)]
                if pathspecs:
                    diff = _git_diff(repo[0], "--name-only", "-z", "--", *pathspecs)
                    unstaged = (
                        unadded
                        if diff.returncode
                        else {n for n in os.fsdecode(diff.stdout).split("\0") if n}
                    )
                    if unstaged:
                        return HookResult(
                            block=f"MUST stage the fixes the test run made to {_named(unstaged)} before git {verb}."
                            + (
                                (
                                    f" Put `{prefix}` right before the git commit in the same shell call: tool calls sent together run at the same time."
                                    if _chained_steps(command, index)
                                    and (prefix := _add_prefix(repo[0], unstaged))
                                    else " Stage them in a shell call of its own, and wait for its result before the commit."
                                )
                                if verb == "commit"
                                else ""
                            )
                        )
                left_out = verb == "commit" and _left_out(directory, words, set(fixes))
                if left_out:
                    return HookResult(
                        block=f"MUST commit the fixes the test run made to {_named(left_out)}: the pathspecs of the git commit leave them out."
                    )
                receipts.update(
                    repo[0],
                    _UNSTAGED_FIXES,
                    partial(_change_paths, set(), unadded),
                )
            if not receipts.fresh(repo[0], fingerprint):
                unparsed = (
                    " A test run on these files was not counted: its shell line did not parse."
                    if receipts.fresh(repo[0], fingerprint, _UNPARSED_RUN)
                    else " A test run on these files was not counted: the guard did not see it start. Run the tests again."
                    if receipts.fresh(repo[0], fingerprint, _START_UNSEEN)
                    else ""
                )
                return HookResult(
                    block=f"MUST run {gate.label} and see it pass on the current files before git {verb}. A run counts with a prefix such as `cd <dir> &&` or `timeout`, or redirected to a file. It also counts redirected and followed by `; echo rc=$?` where the tool result shows `rc=0`, or followed by `&& echo`, `printf`, `true`, `pwd`, `ls` or `cat` writing to no file except /dev/null. It doesn't count when piped or followed by anything else.{unparsed}"
                )
        return None


_PRIMARY_BLOCKED = {
    "commit",
    "reset",
    "cherry-pick",
    "rebase",
    "revert",
    "am",
    "merge",
    "pull",
    "stash",
    "push",
}
_FF_ONLY = {"merge", "pull"}
_STASH_ALLOWED = {"list", "show", "push", "save"}
_PRIMARY_MESSAGE = (
    "MUST NOT change the primary checkout. Work in a worktree:"
    " `git worktree add -b <login>/<slug> ../<repo>-worktrees/<slug> origin/main`."
    " To land it, rebase it onto main there, then run `git merge --ff-only <branch>` here,"
    " then `git worktree remove <path> && git branch -d <branch>`."
    " In llm-prompts, cline-hooks and mcp-memory, land with `llm-prompts contribute sync`."
    " If this change is intentional, run the exact same command again to proceed."
)


def creates_pr(command: str) -> bool:
    """Report whether a shell line runs `gh pr create`."""
    return any(_primary_verb(cmd) == "pr create" for cmd in _parse(command) or [])


def _primary_verb(cmd: ParsedCommand) -> str | None:
    """Return the verb of a git or gh call that changes a checkout's branch, else None."""
    if cmd.name == "gh":
        creates = cmd.words[:2] == ["pr", "create"] and not _asks_help(cmd.words, 2)
        return "pr create" if creates else None
    if cmd.name != "git" or is_read_only_git(cmd):
        return None
    verb = next((word for word in cmd.words if word in _PRIMARY_BLOCKED), None)
    if verb is not None and _asks_help(cmd.words, cmd.words.index(verb) + 1):
        return None
    if verb in _FF_ONLY and "--ff-only" in cmd.words:
        return None
    if verb == "stash" and not {"pop", "apply"} & set(cmd.words):
        return None
    if verb is None and cmd.words[:1] == ["branch"] and _forces(cmd.words[1:]):
        return "branch --force"
    return verb


def _asks_help(words: list[str], position: int) -> bool:
    """Whether the word at the position, right after the verb, asks for help."""
    return words[position : position + 1] in (["--help"], ["-h"])


def _forces(words: list[str]) -> bool:
    """Whether the options force a branch move: ``--force`` or a short-option group holding ``f``."""
    return any(
        word == "--force" or (word[:1] == "-" and word[1:2] != "-" and "f" in word)
        for word in words
    )


def _is_primary(directory: str) -> Path | None:
    """Return the top level of the repo holding the directory where it is the primary checkout, else None."""
    result = subprocess.run(
        [
            "git",
            "-C",
            directory,
            "rev-parse",
            "--show-toplevel",
            "--absolute-git-dir",
            "--git-common-dir",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    lines = result.stdout.splitlines()
    if result.returncode != 0 or len(lines) != 3:
        return None
    toplevel, git_dir, common = (
        Path(lines[0]),
        Path(lines[1]),
        Path(directory, lines[2]).resolve(),
    )
    if git_dir != common or any((git_dir / marker).exists() for marker in _IN_PROGRESS):
        return None
    return toplevel


def _reapply_commands(toplevel: Path) -> set[tuple[str, ...]]:
    """Return the git calls of each command llm-prompts printed to reapply what a sync set aside in the checkout."""
    from ..main_sync import saved_conflicts  # ruff: ignore[import-outside-top-level]

    commands = {
        (cmd.name, *words)
        for line in saved_conflicts(toplevel)
        for cmd in _parse(line.partition("reapply them with: ")[2]) or []
        for words in (cmd.words, [word for word in cmd.words if word != "--index"])
    }
    if any(command[:2] == ("git", "rebase") for command in commands):
        commands |= {
            ("git", "rebase", f"--{step}") for step in ("continue", "skip", "abort")
        }
    return commands


class PrimaryCheckoutGuard(HooksPlugin):
    """Blocks agent changes to a repo's primary checkout, so work happens in worktrees; the exact same command again proceeds."""

    def on_hook(
        self, hook_name: str, *, logger: logging.Logger, **kwargs: object
    ) -> HookResult | None:
        """Block a branch-changing git or gh call in a primary checkout, once per exact command."""
        if hook_name != PluginScope.PRE_SHELL:
            return None
        command = cast("str", kwargs.get("command") or "")
        roots = cast("list[str]", kwargs.get("workspace_roots") or [])
        commands = _parse(command) or []
        for index, cmd in enumerate(commands):
            if _primary_verb(cmd) is None:
                continue
            toplevel = _is_primary(_git_directory(commands, index, roots))
            if toplevel is None or (cmd.name, *cmd.words) in _reapply_commands(
                toplevel
            ):
                continue
            if not _blocked_once("primary-blocks.json", toplevel, command):
                return None
            return HookResult(block=_PRIMARY_MESSAGE)
        return None
