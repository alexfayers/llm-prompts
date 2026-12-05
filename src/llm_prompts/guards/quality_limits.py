"""Flags changed code that is too long, duplicated, buried in tests or crowding its folder."""

from __future__ import annotations

import ast
import io
import re
import shutil
import subprocess
import tarfile
import tempfile
from collections import Counter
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
        if _PYLINT_START.match(line):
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


def _base_duplicates(
    repo: Path, pylint: str, base: str, paths: set[str]
) -> Counter[frozenset[str]]:
    """Count the duplicates at ``base`` per set of files, checking only ``paths``, empty when ``base`` is missing."""
    tree = set(run_git(repo, "ls-tree", "-r", "--name-only", base).stdout.splitlines())
    names = sorted(paths & tree)
    if not names:
        return Counter()
    packages = {
        f"{parent}/__init__.py"
        for name in names
        for parent in PurePosixPath(name).parents
        if f"{parent}/__init__.py" in tree
    }
    archive = subprocess.run(
        ["git", "-C", str(repo), "archive", base, "--", *names, *packages],
        capture_output=True,
        check=False,
    )
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(tmp, filter="data")
        return Counter(
            frozenset(_module_paths(message, names))
            for message in _pylint_duplicates(pylint, Path(tmp), names)
        )


def _duplicates(repo: Path, files: list[str], base: str) -> list[str]:
    """Return the pylint duplicate-code messages that mention a changed file and are new since ``base``, empty when pylint is missing.

    shortcut: Python only through pylint in the repo's .venv or on PATH, no jscpd, upgrade when its report format is verified.
    """
    if not any(name.endswith(".py") for name in files):
        return []
    venv_pylint = repo / ".venv" / "bin" / "pylint"
    pylint = str(venv_pylint) if venv_pylint.is_file() else shutil.which("pylint")
    if not pylint:
        return []
    tracked = run_git(repo, "ls-files", "*.py").stdout.split()
    current = [
        message
        for message in _pylint_duplicates(pylint, repo, tracked)
        if any(name in line for name in files for line in message)
    ]
    if not current:
        return []
    old = renamed_from(repo, base)
    keyed = [
        (message[0], frozenset(old.get(p, p) for p in _module_paths(message, tracked)))
        for message in current
    ]
    known = _base_duplicates(repo, pylint, base, {p for _, key in keyed for p in key})
    found = []
    for first, key in keyed:
        if known[key]:
            known[key] -= 1
        else:
            found.append(first)
    return found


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
