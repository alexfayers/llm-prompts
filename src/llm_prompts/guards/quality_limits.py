"""Flags changed code that is too long, duplicated or buried in tests."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..main_sync import run_git
from ..settings import configured
from .quality_eslint import SUFFIXES as JS_SUFFIXES
from .quality_files import added_lines, changed_files, renamed_from

_SOURCE_SUFFIXES = (".py", *JS_SUFFIXES)
_TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__)/|(^|/)test_[^/]*\.py$|_test\.py$|\.(test|spec)\.[jt]sx?$"
)
_PYLINT_MESSAGE = re.compile(r"^\S+:\d+: R0801 ")
_PYLINT_START = re.compile(r"^\S+:\d+: ")


def _base_length(repo: Path, path: str, base: str) -> int:
    """Return the line count of ``path`` at ``base``, 0 when it is new."""
    shown = run_git(repo, "show", f"{base}:{path}")
    return 0 if shown.returncode else len(shown.stdout.splitlines())


def _long_files(repo: Path, files: list[str], base: str) -> list[str]:
    """Flag each file over the limit that the change made longer."""
    limit = int(configured("quality.max_file_lines"))
    old = renamed_from(repo, base)
    lengths = {
        name: len((repo / name).read_text(encoding="utf-8").splitlines())
        for name in files
    }
    return [
        f"{name}: file has {length} lines, over the limit of {limit}"
        for name, length in lengths.items()
        if length > limit and length > _base_length(repo, old.get(name, name), base)
    ]


def _test_heavy(repo: Path, files: list[str], base: str) -> list[str]:
    ratio = int(configured("quality.max_test_ratio"))
    added = added_lines(repo, files, base)
    tests = sum(n for name, n in added.items() if _TEST_PATH.search(name))
    source = sum(added.values()) - tests
    if source and tests > ratio * source:
        return [f"{tests} test lines for {source} source lines, over {ratio} to 1"]
    return []


def _duplicates(repo: Path, files: list[str]) -> list[str]:
    """Return the pylint duplicate-code messages that mention a changed file, empty when pylint is missing.

    shortcut: Python only through pylint in the repo's .venv or on PATH, no jscpd, upgrade when its report format is verified.
    """
    if not any(name.endswith(".py") for name in files):
        return []
    venv_pylint = repo / ".venv" / "bin" / "pylint"
    pylint = str(venv_pylint) if venv_pylint.is_file() else shutil.which("pylint")
    if not pylint:
        return []
    ran = subprocess.run(
        [
            pylint,
            "--disable=all",
            "--enable=duplicate-code",
            "--msg-template={path}:{line}: {msg_id} {msg}",
            *run_git(repo, "ls-files", "*.py").stdout.split(),
        ],
        cwd=repo,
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
    return [
        message[0]
        for message in messages
        if _PYLINT_MESSAGE.match(message[0])
        and any(name in line for name in files for line in message)
    ]


def limit_findings(
    cwd: str | Path, only: str | Path | None = None, base: str = "HEAD"
) -> list[str]:
    """Return one line per size, duplication or test-ratio finding in the changed code of the repo at ``cwd``, or in ``only``.

    Empty when the repo is not opted in or nothing changed.
    """
    repo, files = changed_files(cwd, _SOURCE_SUFFIXES, only, base)
    if not files:
        return []
    return [
        *_long_files(repo, files, base),
        *_test_heavy(repo, files, base),
        *_duplicates(repo, files),
    ]
