"""Flags changed code that is too long, duplicated, buried in tests or crowding its folder."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
from collections.abc import Container
from pathlib import Path, PurePosixPath

from cline_hooks.plugins.file_structure import MAX_FILES_PER_FOLDER

from ..main_sync import run_git
from ..settings import configured
from .quality_eslint import SUFFIXES as JS_SUFFIXES
from .quality_files import added_lines, changed_files, renamed_from

SOURCE_SUFFIXES = (".py", *JS_SUFFIXES)
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$"
)
_PYLINT_MESSAGE = re.compile(r"^\S+:\d+: R0801 ")
_PYLINT_START = re.compile(r"^\S+:\d+: ")
_PYLINT_END = re.compile(r"^(\*+ Module |-+$|Your code has been rated )")


def _size(path: str, source: str) -> int:
    """Return the statements of Python ``source`` that are not imports, else its lines."""
    if path.endswith(".py"):
        try:
            tree = ast.parse(source)
        except (SyntaxError, ValueError):
            pass
        else:
            return sum(
                isinstance(node, ast.stmt)
                and not isinstance(node, (ast.Import, ast.ImportFrom))
                for node in ast.walk(tree)
            )
    return len(source.splitlines())


def _base_size(repo: Path, path: str, base: str) -> int:
    """Return the size of ``path`` at ``base``, 0 when it is new."""
    shown = run_git(repo, "show", f"{base}:{path}")
    return 0 if shown.returncode else _size(path, shown.stdout)


def long_files(repo: Path, files: list[str], base: str) -> list[str]:
    """Flag each file over the limit that the change grew, by non-import statements for Python."""
    limit = int(configured("quality.max_file_lines"))
    old = renamed_from(repo, base)
    sources = {name: (repo / name).read_text(encoding="utf-8") for name in files}
    return [
        f"{name}: file has {length} lines, over the limit of {limit}, and the change grew it"
        f" from {was} to {now} {'non-import statements' if name.endswith('.py') else 'lines'}"
        for name, source in sources.items()
        if (length := len(source.splitlines())) > limit
        and (now := _size(name, source))
        > (was := _base_size(repo, old.get(name, name), base))
    ]


def _base_file_count(repo: Path, folder: str, base: str) -> int:
    """Return the files directly in ``folder`` at ``base``, 0 when it or ``base`` is missing."""
    listed = run_git(repo, "ls-tree", base, f"{folder}/").stdout.splitlines()
    return sum(line.split()[1] != "tree" for line in listed)


def _file_count(repo: Path, folder: str) -> int:
    """Return the tracked and unignored untracked files directly in ``folder``."""
    listed = run_git(
        repo,
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "--",
        f"{folder}/",
    ).stdout.splitlines()
    return sum(PurePosixPath(name).parent.as_posix() == folder for name in set(listed))


def _crowded_folders(repo: Path, files: list[str], base: str) -> list[str]:
    """Flag each non-root folder that a file the change adds takes to the folder limit or past it."""
    renamed = renamed_from(repo, base)
    added = {
        PurePosixPath(name).parent.as_posix()
        for name in files
        if name not in renamed
        and run_git(repo, "cat-file", "-e", f"{base}:{name}").returncode
    }
    counts = {folder: _file_count(repo, folder) for folder in sorted(added - {"."})}
    return [
        f"{folder}: folder has {count} files, at or over the limit of {MAX_FILES_PER_FOLDER}. "
        "Put new files in a short-named area subfolder, and do not move existing files."
        for folder, count in counts.items()
        if count >= MAX_FILES_PER_FOLDER
        and count > _base_file_count(repo, folder, base)
    ]


def _test_heavy(repo: Path, files: list[str], base: str) -> list[str]:
    ratio = int(configured("quality.max_test_ratio"))
    counts = added_lines(repo, files, base).items()
    tests = sum(
        max(added - removed, 0)
        for name, (added, removed) in counts
        if _TEST_PATH.search(name)
    )
    source = sum(added for name, (added, _) in counts if not _TEST_PATH.search(name))
    if (
        source
        and source >= int(configured("quality.min_test_ratio_lines"))
        and tests > ratio * source
    ):
        return [f"{tests} test lines for {source} source lines, over {ratio} to 1"]
    return []


def _pylint_duplicates(pylint: str, cwd: Path, files: list[str]) -> list[list[str]]:
    """Return each pylint duplicate-code message in ``files`` under ``cwd`` as its lines."""
    ran = subprocess.run(
        [
            pylint,
            "--disable=all",
            "--enable=duplicate-code",
            "--score=n",
            "--msg-template={path}:{line}: {msg_id} {msg}",
            *files,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    messages: list[list[str]] = []
    for line in ran.stdout.splitlines():
        if _PYLINT_START.match(line) or _PYLINT_END.match(line):
            messages.append([])
        if messages:
            messages[-1].append(line)
    return [message for message in messages if _PYLINT_MESSAGE.match(message[0])]


def _module_paths(message: list[str], files: list[str]) -> list[str]:
    """Return the file among ``files`` that each module of a duplicate-code message names."""
    dotted = {name.removesuffix(".py").replace("/", "."): name for name in files}
    found: list[str] = []
    for module in (line[2:].split(":")[0] for line in message if line.startswith("==")):
        found += [
            name
            for path, name in dotted.items()
            if path == module or path.endswith(f".{module}")
        ][:1]
    return found


def _code_lines(text: str, skip: Container[int] = ()) -> list[str]:
    """Return the stripped lines of ``text`` without blank, comment and ``skip`` lines, as pylint compares them."""
    return [
        stripped
        for number, line in enumerate(text.splitlines(), 1)
        if (stripped := line.strip())
        and not stripped.startswith("#")
        and number not in skip
    ]


def _docstring_lines(text: str) -> set[int]:
    """Return the line numbers of the module, class and function docstrings in Python ``text``."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    return {
        number
        for node in ast.walk(tree)
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        )
        and ast.get_docstring(node, clean=False) is not None
        for number in range(
            node.body[0].lineno, (node.body[0].end_lineno or node.body[0].lineno) + 1
        )
    }


def _python_lines(text: str) -> tuple[list[str], set[str]]:
    """Return the code lines of Python ``text`` without docstrings, and the stripped docstring lines."""
    docstrings = _docstring_lines(text)
    lines = text.splitlines()
    return _code_lines(text, docstrings), {
        lines[number - 1].strip() for number in docstrings
    }


def _copies(lines: list[str], block: list[str]) -> int:
    """Return how many times ``block`` appears as consecutive ``lines``."""
    size = len(block)
    return sum(lines[i : i + size] == block for i in range(len(lines) - size + 1))


def _duplicates(repo: Path, files: list[str], base: str) -> list[str]:
    """Return the pylint duplicate-code messages that mention a changed file and show a block some file holds more often than at ``base``, or not in a row as shown, empty when pylint is missing.

    shortcut: Python only through pylint in the repo's .venv or on PATH, no jscpd, upgrade when its report format is verified.
    """
    if not any(name.endswith(".py") for name in files):
        return []
    venv_pylint = repo / ".venv" / "bin" / "pylint"
    pylint = str(venv_pylint) if venv_pylint.is_file() else shutil.which("pylint")
    if not pylint:
        return []
    python = sorted(
        {*run_git(repo, "ls-files", "*.py").stdout.split()}
        | {name for name in files if name.endswith(".py")}
    )
    current = [
        message
        for message in _pylint_duplicates(pylint, repo, python)
        if message[0].split(":")[0] in files
        or {*_module_paths(message, python)} & {*files}
    ]
    if not current:
        return []
    old = renamed_from(repo, base)
    texts: dict[str, tuple[list[str], list[str], set[str]]] = {}

    def lines(path: str) -> tuple[list[str], list[str], set[str]]:
        if path not in texts:
            shown = run_git(repo, "show", f"{base}:{old.get(path, path)}")
            now, docstrings = _python_lines((repo / path).read_text(encoding="utf-8"))
            then = _python_lines("" if shown.returncode else shown.stdout)[0]
            texts[path] = (then, now, docstrings)
        return texts[path]

    def gained(message: list[str], paths: list[str]) -> bool:
        docstrings = {text for path in paths for text in lines(path)[2]}
        block = [line for line in _block(message) if line not in docstrings]
        for path in paths:
            then, now, _ = lines(path)
            copies = _copies(now, block)
            if not copies or copies > _copies(then, block):
                return True
        return False

    return [
        message[0]
        for message in current
        if not (paths := _module_paths(message, python)) or gained(message, paths)
    ]


def _block(message: list[str]) -> list[str]:
    """Return the code lines that a duplicate-code message shows, without blank and comment lines."""
    return _code_lines(
        "\n".join(line for line in message[1:] if not line.startswith("=="))
    )


def limit_findings(
    cwd: str | Path, only: str | Path | None = None, base: str = "HEAD"
) -> list[str]:
    """Return one line per size, folder, duplication or test-ratio finding in the changed code of the repo at ``cwd``, or in ``only``.

    Empty when the repo is not opted in or nothing changed.
    """
    repo, files = changed_files(cwd, SOURCE_SUFFIXES, only, base)
    if not files:
        return []
    return [
        *long_files(repo, files, base),
        *_crowded_folders(repo, files, base),
        *_test_heavy(repo, files, base),
        *_duplicates(repo, files, base),
    ]
