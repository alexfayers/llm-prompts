"""The built wheel ships the prompts tree that installation reads at runtime."""

from __future__ import annotations

import subprocess
import zipfile
from pathlib import Path

import pytest

import llm_prompts

PACKAGE_DIR = Path(llm_prompts.__file__).parent


@pytest.mark.real_io
def test_the_wheel_ships_every_prompt_file(tmp_path: Path) -> None:
    subprocess.run(
        [
            "uv",
            "build",
            "--wheel",
            "--out-dir",
            str(tmp_path),
            str(PACKAGE_DIR.parents[1]),
        ],
        check=True,
        capture_output=True,
    )
    with zipfile.ZipFile(next(tmp_path.glob("*.whl"))) as wheel:
        shipped = set(wheel.namelist())
    tracked = subprocess.run(
        ["git", "ls-files", "prompts"],
        cwd=PACKAGE_DIR,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    expected = {f"llm_prompts/{path}" for path in tracked}
    assert expected
    assert expected <= shipped
