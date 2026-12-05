"""Runs the repo's own ruff config over its changed Python files."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .quality_files import changed_files

_CONFIG_FILES = ("ruff.toml", ".ruff.toml")


def _has_ruff_config(repo: Path) -> bool:
    if any((repo / name).is_file() for name in _CONFIG_FILES):
        return True
    pyproject = repo / "pyproject.toml"
    return pyproject.is_file() and "[tool.ruff" in pyproject.read_text(encoding="utf-8")


def ruff_findings(cwd: str | Path) -> list[str]:
    """Return one line per ruff finding in the changed Python files of the repo at ``cwd``.

    Empty when the repo is not opted in, has no ruff config, ruff is missing or nothing changed.
    """
    repo, files = changed_files(cwd, (".py",))
    ruff = shutil.which("ruff")
    if not files or not ruff or not _has_ruff_config(repo):
        return []
    ran = subprocess.run(
        [ruff, "check", "--output-format=concise", "--no-fix", *files],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in ran.stdout.splitlines() if line and ": " in line]
