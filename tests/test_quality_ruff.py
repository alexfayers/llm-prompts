"""Tests for the ruff check of changed Python files."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llm_prompts.guards.quality_ruff import ruff_findings

pytestmark = pytest.mark.real_io


def _repo(path: Path, config: str) -> Path:
    path.mkdir()
    subprocess.run(["git", "-C", str(path), "init", "-q"], check=True)
    (path / "ruff.toml").write_text(config, encoding="utf-8")
    return path


def test_findings_use_the_repo_config_on_changed_files(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\n", encoding="utf-8"
    )
    repo = _repo(tmp_path / "r", '[lint]\nselect = ["F401"]\n')
    (repo / "a.py").write_text("import os\n", encoding="utf-8")
    (repo / "notes.txt").write_text("import os\n", encoding="utf-8")

    findings = ruff_findings(repo)

    assert len(findings) == 1
    assert "a.py" in findings[0]
    assert "F401" in findings[0]


def test_nothing_runs_when_quality_is_off(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    repo = _repo(tmp_path / "r", '[lint]\nselect = ["F401"]\n')
    (repo / "a.py").write_text("import os\n", encoding="utf-8")

    assert ruff_findings(repo) == []
