"""Tests for where an install puts pi's files."""

from __future__ import annotations

import os
import pwd
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from llm_prompts.install import _pi_agent_dir

ACCOUNT_PI_DIR = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".pi" / "agent"
PRINT_PI_DIR = "from llm_prompts.install import _pi_agent_dir; print(_pi_agent_dir())"


def _pi_dir_with_home_env(home: Path) -> Path:
    env = {**os.environ, "HOME": str(home), "PI_CODING_AGENT_DIR": str(ACCOUNT_PI_DIR)}
    run = [sys.executable, "-c", PRINT_PI_DIR]
    return Path(
        subprocess.run(
            run, env=env, capture_output=True, text=True, check=True
        ).stdout.strip()
    )


def _pi_dir_with_patched_home(home: Path) -> Path:
    with (
        patch.dict(os.environ, {"PI_CODING_AGENT_DIR": str(ACCOUNT_PI_DIR)}),
        patch("llm_prompts.install.Path.home", return_value=home),
    ):
        return _pi_agent_dir()


@pytest.mark.real_io
@pytest.mark.parametrize(
    "pi_dir_for", [_pi_dir_with_home_env, _pi_dir_with_patched_home]
)
def test_a_redirected_home_overrides_the_default_pi_coding_agent_dir(
    pi_dir_for: Callable[[Path], Path], tmp_path: Path
) -> None:
    assert pi_dir_for(tmp_path) == tmp_path / ".pi" / "agent"
