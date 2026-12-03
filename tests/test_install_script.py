"""Tests for install.sh, run with stub uv and llm-prompts commands."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.real_io

_SCRIPT = Path(__file__).parent.parent / "install.sh"

_UV = """#!/bin/sh
echo "uv $*" >> "$HOME/calls"
if [ "$*" = "tool dir --bin" ]; then
    echo "$HOME/tool-bin"
    exit
fi
rm -f "$HOME/broken"
if [ -e "$HOME/lands-on-path" ]; then
    cp "$HOME/llm-prompts-stub" "$HOME/bin/llm-prompts"
fi
"""

_LLM_PROMPTS = """#!/bin/sh
echo "llm-prompts $*" >> "$HOME/calls"
if [ "$1" = "--version" ] && [ -e "$HOME/broken" ]; then
    exit 1
fi
if [ "$*" = "setup --init" ] && [ -e "$HOME/config" ]; then
    exit 1
fi
"""

_RECOVER = """#!/bin/sh
echo "llm-prompts-recover" >> "$HOME/calls"
if [ -e "$HOME/saved" ]; then
    rm -f "$HOME/broken"
else
    exit 1
fi
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a home with stub uv and llm-prompts commands on its bin dir."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"uv": _UV, "llm-prompts": _LLM_PROMPTS}.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    return tmp_path


@pytest.fixture
def fresh(home: Path) -> Path:
    """Return a home where llm-prompts is not installed yet."""
    (home / "bin" / "llm-prompts").rename(home / "llm-prompts-stub")
    return home


def _add_recover(home: Path) -> None:
    script = home / "bin" / "llm-prompts-recover"
    script.write_text(_RECOVER)
    script.chmod(0o755)


def _run(home: Path) -> list[str]:
    _output(home)
    return (home / "calls").read_text().splitlines()


def _output(home: Path) -> str:
    return subprocess.run(
        ["sh", str(_SCRIPT)],
        check=True,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env={"HOME": str(home), "PATH": f"{home / 'bin'}:/usr/bin:/bin"},
    ).stdout


def _installs(calls: list[str]) -> list[str]:
    return [call for call in calls if call.startswith("uv tool install")]


def test_a_new_install_comes_from_github_and_creates_the_config(fresh: Path) -> None:
    (fresh / "lands-on-path").touch()

    calls = _run(fresh)

    assert _installs(calls) == [
        "uv tool install git+https://github.com/fayers-ai/prompts.git --reinstall --force"
    ]
    assert "llm-prompts setup --init" in calls
    assert "llm-prompts setup" not in calls


def test_a_broken_install_reinstalls_from_its_local_clone(home: Path) -> None:
    clone = home / ".llm-prompts" / "llm-prompts"
    clone.mkdir(parents=True)
    (clone / "pyproject.toml").touch()
    (home / "broken").touch()
    (home / "config").touch()

    calls = _run(home)

    assert _installs(calls) == [f"uv tool install {clone} --reinstall --force"]
    assert calls[-1] == "llm-prompts setup"


def test_a_broken_install_restores_its_saved_copy(home: Path) -> None:
    _add_recover(home)
    (home / "broken").touch()
    (home / "saved").touch()
    (home / "config").touch()

    calls = _run(home)

    assert "llm-prompts-recover" in calls
    assert _installs(calls) == []
    assert "llm-prompts setup" not in calls


def test_a_failed_restore_falls_back_to_a_reinstall(home: Path) -> None:
    _add_recover(home)
    (home / "broken").touch()

    calls = _run(home)

    assert "llm-prompts-recover" in calls
    assert len(_installs(calls)) == 1


def test_a_new_install_off_path_says_where_llm_prompts_is(fresh: Path) -> None:
    output = _output(fresh)

    assert f"{fresh / 'tool-bin'}" in output
    assert "not on your PATH" in output


def test_an_existing_config_reinstalls_the_configured_tools(home: Path) -> None:
    (home / "config").touch()

    calls = _run(home)

    assert calls[-2:] == ["llm-prompts setup --init", "llm-prompts setup"]
