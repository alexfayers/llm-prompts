"""Tests for the AFK state files."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from llm_prompts.pi.afk import afk_active, process_start


@pytest.fixture
def afk_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "pi-context" / "afk"
    directory.mkdir(parents=True)
    return directory


@pytest.mark.skipif(process_start(os.getpid()) is None, reason="needs /proc")
def test_a_reused_pid_with_another_start_time_is_not_afk(
    tmp_path: Path, afk_dir: Path
) -> None:
    start = process_start(os.getpid()) or 0
    (afk_dir / "s.pid").write_text(f"{os.getpid()} {start + 1}")
    assert not afk_active(tmp_path)
    (afk_dir / "s.pid").write_text(f"{os.getpid()} {start}")
    assert afk_active(tmp_path)
