"""Tests for the justfile check recipes."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.real_io

JUSTFILE = Path(__file__).parent.parent / "justfile"


@pytest.mark.parametrize(
    ("git_exit", "passes"),
    [(0, False), (1, True), (128, False)],
    ids=["match", "no-match", "git-error"],
)
def test_ascii_code_passes_only_when_git_grep_finds_nothing(
    tmp_path: Path, git_exit: int, *, passes: bool
) -> None:
    just = shutil.which("just")
    if not just:
        pytest.skip("just is not on PATH")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_git = bin_dir / "git"
    fake_git.write_text(f"#!/bin/sh\nexit {git_exit}\n", encoding="utf-8")
    fake_git.chmod(0o755)

    ran = subprocess.run(
        [
            just,
            "--justfile",
            str(JUSTFILE),
            "--working-directory",
            str(tmp_path),
            "ascii-code",
        ],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert (ran.returncode == 0) is passes
