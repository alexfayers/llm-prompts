"""Runs the repo's own eslint config over its changed JavaScript and TypeScript files."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .quality_files import changed_files

_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")
_CONFIG_PREFIXES = ("eslint.config.", ".eslintrc")


def _has_eslint_config(repo: Path) -> bool:
    if any(path.name.startswith(_CONFIG_PREFIXES) for path in repo.iterdir()):
        return True
    package = repo / "package.json"
    return package.is_file() and "eslintConfig" in json.loads(
        package.read_text(encoding="utf-8")
    )


def eslint_findings(cwd: str | Path) -> list[str]:
    """Return one line per eslint finding in the changed JavaScript and TypeScript files of the repo at ``cwd``.

    Empty when the repo is not opted in, has no eslint config, the repo has no local eslint or nothing changed.
    """
    repo, files = changed_files(cwd, _SUFFIXES)
    eslint = repo / "node_modules" / ".bin" / "eslint"
    if not files or not eslint.is_file() or not _has_eslint_config(repo):
        return []
    ran = subprocess.run(
        [str(eslint), "--format=unix", *files],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in ran.stdout.splitlines() if line and ": " in line]
