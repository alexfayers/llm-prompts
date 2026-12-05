"""Runs the repo's own ruff config over its changed Python files."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from ..main_sync import run_git
from .quality_scope import quality_on

_CONFIG_FILES = ("ruff.toml", ".ruff.toml")


def _changed_python(repo: Path) -> list[str]:
    """Return changed and untracked Python files, relative to ``repo``."""
    changed = run_git(repo, "diff", "--name-only", "--diff-filter=d", "HEAD")
    untracked = run_git(repo, "ls-files", "--others", "--exclude-standard")
    names = f"{changed.stdout}\n{untracked.stdout}".split()
    return sorted({name for name in names if name.endswith(".py")})


def _has_ruff_config(repo: Path) -> bool:
    if any((repo / name).is_file() for name in _CONFIG_FILES):
        return True
    pyproject = repo / "pyproject.toml"
    return pyproject.is_file() and "[tool.ruff" in pyproject.read_text(encoding="utf-8")


def ruff_findings(cwd: str | Path) -> list[str]:
    """Return one line per ruff finding in the changed Python files of the repo at ``cwd``.

    Empty when the repo is not opted in, has no ruff config, ruff is missing or nothing changed.
    """
    top = run_git(Path(cwd), "rev-parse", "--show-toplevel")
    ruff = shutil.which("ruff")
    if top.returncode or not ruff or not quality_on(cwd):
        return []
    repo = Path(top.stdout.strip())
    files = _changed_python(repo)
    if not files or not _has_ruff_config(repo):
        return []
    ran = subprocess.run(
        [ruff, "check", "--output-format=concise", "--no-fix", *files],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in ran.stdout.splitlines() if line and ": " in line]
