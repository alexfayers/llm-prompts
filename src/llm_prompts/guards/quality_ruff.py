"""Runs the repo's own ruff config over its changed Python files."""

from __future__ import annotations

import re
import shutil
import subprocess
from functools import cache
from pathlib import Path

from ..config.settings import configured
from ..git.main_sync import run_git
from .quality_files import changed_files, renamed_from

_CONFIG_FILES = ("ruff.toml", ".ruff.toml")
_LIMITS = {
    "max-complexity": ("lint.mccabe.max-complexity", "max_complexity"),
    "max-statements": ("lint.pylint.max-statements", "max_function_size"),
}
_SIZE = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+):\d+: (?P<rule>C901|PLR0915) .*\((?P<value>\d+) > \d+\)$"
)
_DEF = re.compile(r"^(\s*)(?:async\s+)?(?:def|class)\s+(\w+)")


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


def _ruff(repo: Path, ruff: str, *args: str, stdin: str | None = None) -> list[str]:
    ran = subprocess.run(
        [
            ruff,
            "check",
            "--output-format=concise",
            "--no-fix",
            *_limit_options(repo),
            *args,
        ],
        cwd=repo,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in ran.stdout.splitlines() if line and ": " in line]


def _qualified_name(lines: list[str], index: int) -> str:
    """Return the dotted name of the function defined at ``lines[index]``, such as ``Class.method``."""
    match = _DEF.match(lines[index])
    if not match:
        return ""
    names, indent = [match[2]], len(match[1])
    for line in reversed(lines[:index]):
        outer = _DEF.match(line)
        if outer and len(outer[1]) < indent:
            names.append(outer[2])
            indent = len(outer[1])
    return ".".join(reversed(names))


def _sizes(findings: list[str], text: str) -> dict[tuple[str, str], int]:
    """Map each size finding's rule and qualified function name to its measured value."""
    lines = text.splitlines()
    return {
        (match["rule"], _qualified_name(lines, int(match["line"]) - 1)): int(
            match["value"]
        )
        for match in filter(None, map(_SIZE.match, findings))
    }


def ruff_findings(
    cwd: str | Path, only: str | Path | None = None, base: str = "HEAD"
) -> list[str]:
    """Return one line per ruff finding in the changed Python files of the repo at ``cwd``, or in ``only``.

    A complexity or statement-count finding counts only where its function is new or grew since ``base``.
    Empty when the repo is not opted in, has no ruff config, ruff is missing or nothing changed.
    """
    repo, files = changed_files(cwd, (".py",), only, base)
    ruff = shutil.which("ruff")
    if not files or not ruff or not _has_ruff_config(repo):
        return []
    findings = _ruff(repo, ruff, *files)
    old = renamed_from(repo, base) if any(map(_SIZE.match, findings)) else {}

    @cache
    def base_sizes(path: str) -> dict[tuple[str, str], int]:
        shown = run_git(repo, "show", f"{base}:{old.get(path, path)}")
        if shown.returncode:
            return {}
        return _sizes(
            _ruff(repo, ruff, "--stdin-filename", path, "-", stdin=shown.stdout),
            shown.stdout,
        )

    def grew(line: str) -> bool:
        match = _SIZE.match(line)
        if not match:
            return True
        path = match["path"]
        text = (repo / path).read_text(encoding="utf-8")
        ((key, value),) = _sizes([line], text).items()
        return base_sizes(path).get(key, 0) < value

    return [line for line in findings if grew(line)]
