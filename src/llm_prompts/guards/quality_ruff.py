"""Runs the repo's own ruff config over its changed Python files."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from ..settings import configured
from .quality_files import changed_files

_CONFIG_FILES = ("ruff.toml", ".ruff.toml")
_LIMITS = {
    "max-complexity": ("lint.mccabe.max-complexity", "max_complexity"),
    "max-statements": ("lint.pylint.max-statements", "max_function_size"),
}


def _limit_options(repo: Path) -> list[str]:
    """Return ruff options that enable the size rules, with our limit where the repo sets none."""
    text = "".join(
        (repo / name).read_text(encoding="utf-8")
        for name in (*_CONFIG_FILES, "pyproject.toml")
        if (repo / name).is_file()
    )
    return [
        "--extend-select=C901,PLR0915",
        *(
            f"--config={key}={configured(f'quality.{setting}')}"
            for name, (key, setting) in _LIMITS.items()
            if name not in text
        ),
    ]


def _has_ruff_config(repo: Path) -> bool:
    if any((repo / name).is_file() for name in _CONFIG_FILES):
        return True
    pyproject = repo / "pyproject.toml"
    return pyproject.is_file() and "[tool.ruff" in pyproject.read_text(encoding="utf-8")


def ruff_findings(
    cwd: str | Path, only: str | Path | None = None, base: str = "HEAD"
) -> list[str]:
    """Return one line per ruff finding in the changed Python files of the repo at ``cwd``, or in ``only``.

    Empty when the repo is not opted in, has no ruff config, ruff is missing or nothing changed.
    """
    repo, files = changed_files(cwd, (".py",), only, base)
    ruff = shutil.which("ruff")
    if not files or not ruff or not _has_ruff_config(repo):
        return []
    ran = subprocess.run(
        [
            ruff,
            "check",
            "--output-format=concise",
            "--no-fix",
            *_limit_options(repo),
            *files,
        ],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in ran.stdout.splitlines() if line and ": " in line]
