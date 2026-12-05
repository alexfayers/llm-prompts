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


@pytest.mark.parametrize("linked", [True, False], ids=["symlink", "own-dir"])
def test_pnpm_refuses_to_install_through_a_linked_node_modules(
    tmp_path: Path, *, linked: bool
) -> None:
    just = shutil.which("just")
    if not just:
        pytest.skip("just is not on PATH")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    installed = tmp_path / "installed"
    fake_pnpm = bin_dir / "pnpm"
    fake_pnpm.write_text(f"#!/bin/sh\ntouch {installed}\n", encoding="utf-8")
    fake_pnpm.chmod(0o755)
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    if linked:
        other = tmp_path / "other"
        other.mkdir()
        (checkout / "node_modules").symlink_to(other)

    ran = subprocess.run(
        [
            just,
            "--justfile",
            str(JUSTFILE),
            "--working-directory",
            str(checkout),
            "_pnpm",
        ],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert (ran.returncode == 0) is not linked
    assert installed.exists() is not linked
    assert ("node_modules is a symlink" in ran.stderr) is linked
