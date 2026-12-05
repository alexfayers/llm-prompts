"""Tests for the eslint check of changed JavaScript and TypeScript files."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llm_prompts.guards.quality_eslint import eslint_findings

pytestmark = pytest.mark.real_io

STUB = """#!/bin/sh
for file in "$@"; do
  case "$file" in --*) continue;; esac
  echo "$PWD/$file:1:1: Unexpected var. [Error/no-var]"
done
echo
echo "1 problem"
"""


def _repo(path: Path) -> Path:
    path.mkdir()
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    (path / "eslint.config.js").write_text("export default [];\n", encoding="utf-8")
    eslint = path / "node_modules" / ".bin" / "eslint"
    eslint.parent.mkdir(parents=True)
    eslint.write_text(STUB, encoding="utf-8")
    eslint.chmod(0o755)
    return path


def test_findings_come_from_the_repo_eslint_on_changed_files(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r")
    (repo / "a.ts").write_text("var x = 1;\n", encoding="utf-8")
    (repo / "notes.py").write_text("var x = 1\n", encoding="utf-8")

    findings = eslint_findings(repo)

    assert any("a.ts" in line for line in findings)
    assert not any("notes.py" in line for line in findings)


def test_nothing_runs_when_quality_is_off(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    repo = _repo(tmp_path / "r")
    (repo / "a.ts").write_text("var x = 1;\n", encoding="utf-8")

    assert eslint_findings(repo) == []
