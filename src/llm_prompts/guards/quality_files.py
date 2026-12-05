"""Finds the changed files a code-quality check runs on."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from ..git.main_sync import run_git
from .quality_scope import quality_on


def changed_files(
    cwd: str | Path,
    suffixes: tuple[str, ...],
    only: str | Path | None = None,
    base: str = "HEAD",
) -> tuple[Path, list[str]]:
    """Return the repo root and its changed and untracked files ending in ``suffixes``, or just ``only`` when given.

    Files that the repo's .gitattributes marks ``linguist-generated`` are left out.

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
    return repo, sorted(wanted - _generated(repo, wanted))


def _generated(repo: Path, names: set[str]) -> set[str]:
    """Return the paths among ``names`` that the repo's .gitattributes marks ``linguist-generated``."""
    if not names:
        return set()
    fields = run_git(
        repo, "check-attr", "-z", "linguist-generated", "--", *names
    ).stdout.split("\0")
    return {
        path
        for path, value in zip(fields[0::3], fields[2::3], strict=False)
        if value in {"set", "true"}
    }


def _worktree_diff(repo: Path, base: str, *args: str) -> list[str]:
    """Return the NUL-split ``git diff`` of the working tree against ``base``, untracked files included and renames detected."""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        real = repo / run_git(repo, "rev-parse", "--git-path", "index").stdout.strip()
        if real.is_file():
            shutil.copy2(real, index)
        env = {"GIT_INDEX_FILE": str(index)}
        run_git(repo, "add", "-A", env=env)
        diff = run_git(repo, "diff", "--cached", "-M", "-z", *args, base, env=env)
    return diff.stdout.split("\0")


def renamed_from(repo: Path, base: str = "HEAD") -> dict[str, str]:
    """Map each path renamed since ``base``, staged or not, to its old path."""
    fields = _worktree_diff(repo, base, "--name-status", "--diff-filter=R")
    return {fields[i + 2]: fields[i + 1] for i in range(0, len(fields) - 2, 3)}


def added_lines(
    repo: Path, files: list[str], base: str = "HEAD"
) -> dict[str, tuple[int, int]]:
    """Return the lines each of ``files`` adds and removes: its diff against ``base``, a rename against its old path, or its length when ``base`` is missing."""
    if run_git(
        repo, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}"
    ).returncode:
        return {
            name: (len((repo / name).read_text(encoding="utf-8").splitlines()), 0)
            for name in files
        }
    counts: dict[str, tuple[int, int]] = dict.fromkeys(files, (0, 0))
    fields = iter(_worktree_diff(repo, base, "--numstat"))
    for field in fields:
        if not field:
            continue
        added, removed, name = field.split("\t")
        if not name:
            next(fields)
            name = next(fields)
        if name in files:
            counts[name] = (int(added), int(removed)) if added.isdigit() else (0, 0)
    return counts
