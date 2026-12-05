"""Tests for the commit guard on a case-insensitive filesystem, as macOS uses."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path

import pytest
from test_commit_guard import _with_remote

from llm_prompts.guards.commit_guard import CommitGuard


@pytest.mark.real_io
def test_a_commit_after_a_git_rm_of_the_justfile_is_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "justfile").write_text("default:\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    _with_remote(tmp_path)
    monkeypatch.delenv("PI_CONTEXT_TEST_CMD", raising=False)
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")
    monkeypatch.setattr(
        Path,
        "exists",
        lambda path: (
            path.parent.is_dir()
            and path.name.lower() in map(str.lower, os.listdir(path.parent))
        ),
    )

    result = CommitGuard().on_hook(
        "PreShell",
        logger=logging.getLogger("test"),
        workspace_roots=[str(tmp_path)],
        command="git rm -q justfile && git commit -m x",
    )

    assert result is None
