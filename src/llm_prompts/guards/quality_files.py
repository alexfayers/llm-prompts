"""Finds the changed files a code-quality check runs on."""

from __future__ import annotations

from pathlib import Path

from ..main_sync import run_git
from .quality_scope import quality_on


def changed_files(cwd: str | Path, suffixes: tuple[str, ...]) -> tuple[Path, list[str]]:
    """Return the repo root and its changed and untracked files ending in ``suffixes``.

    The list is empty when ``cwd`` is not in a repo or the repo is not opted in.
    """
    top = run_git(Path(cwd), "rev-parse", "--show-toplevel")
    if top.returncode or not quality_on(cwd):
        return Path(cwd), []
    repo = Path(top.stdout.strip())
    changed = run_git(repo, "diff", "--name-only", "--diff-filter=d", "HEAD")
    untracked = run_git(repo, "ls-files", "--others", "--exclude-standard")
    names = f"{changed.stdout}\n{untracked.stdout}".split()
    return repo, sorted({name for name in names if name.endswith(suffixes)})
