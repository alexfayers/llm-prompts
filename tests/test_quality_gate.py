"""Tests for the push block of the code-quality agent gate."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from llm_prompts.guards.quality_gate import quality_block
from llm_prompts.guards.quality_scope import SINCE_FILE
from llm_prompts.home import state_dir

pytestmark = pytest.mark.real_io


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@e.com",
            *args,
        ],
        check=True,
    )


def _repo_with_a_committed_finding(path: Path) -> Path:
    path.mkdir()
    _git(path, "init", "-q")
    (path / "ruff.toml").write_text('[lint]\nselect = ["F401"]\n', encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "base")
    _git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(path, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    (path / "a.py").write_text("import os\n", encoding="utf-8")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "add")
    return path


@pytest.mark.parametrize(("agent_gate", "blocked"), [("true", True), ("false", False)])
def test_a_push_is_blocked_only_while_the_agent_gate_finds_a_problem(
    isolated_config_dir: Path, tmp_path: Path, agent_gate: str, blocked: bool
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        f"[quality]\nenabled = true\nagent_gate = {agent_gate}\n", encoding="utf-8"
    )
    marker = state_dir(SINCE_FILE)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("0", encoding="utf-8")
    repo = _repo_with_a_committed_finding(tmp_path / "r")

    message = quality_block(repo)

    assert (message is not None and "a.py" in message) is blocked
