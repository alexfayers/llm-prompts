"""Finds the changed files a code-quality check runs on."""

from __future__ import annotations

from pathlib import Path

from ..main_sync import run_git
from .quality_scope import quality_on


def changed_files(
    cwd: str | Path,
    suffixes: tuple[str, ...],
    only: str | Path | None = None,
    base: str = "HEAD",
) -> tuple[Path, list[str]]:
    """Return the repo root and its changed and untracked files ending in ``suffixes``, or just ``only`` when given.

    Changes are measured against ``base``.

    The list is empty when ``cwd`` is not in a repo or the repo is not opted in.
    """
    top = run_git(Path(cwd), "rev-parse", "--show-toplevel")
    if top.returncode or not quality_on(cwd):
        return Path(cwd), []
    repo = Path(top.stdout.strip())
    changed = run_git(repo, "diff", "--name-only", "--diff-filter=d", base)
    untracked = run_git(repo, "ls-files", "--others", "--exclude-standard")
    names = f"{changed.stdout}\n{untracked.stdout}".split()
    wanted = {name for name in names if name.endswith(suffixes)}
    if only is not None:
        wanted &= {Path(only).resolve().relative_to(repo.resolve()).as_posix()}
    return repo, sorted(wanted)


def added_lines(repo: Path, files: list[str], base: str = "HEAD") -> dict[str, int]:
    """Return the lines each of ``files`` adds: its diff against ``base``, or its length when untracked."""
    counts: dict[str, int] = {}
    for line in run_git(
        repo, "diff", "--numstat", base, "--", *files
    ).stdout.splitlines():
        added, _, name = line.split("\t")
        counts[name] = int(added) if added.isdigit() else 0
    for name in files:
        if name not in counts:
            counts[name] = len((repo / name).read_text(encoding="utf-8").splitlines())
    return counts
