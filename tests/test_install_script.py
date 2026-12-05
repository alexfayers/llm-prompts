"""Tests for install.sh, run with stub uv and llm-prompts commands."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

from llm_prompts.install import AGENT_CLASSES
from llm_prompts.tools import repos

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


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _publish(remotes: Path, repo: str) -> str:
    """Make a bare remote with a v1.0.0 release and a later commit, and return the release's sha."""
    work = remotes / f"{repo}-work"
    work.mkdir(parents=True)
    _git(work, "init", "-q", "-b", "main")
    (work / "pyproject.toml").write_text("[project]\n")
    _git(work, "add", ".")
    _git(work, "commit", "-qm", "release")
    _git(work, "tag", "v1.0.0")
    release = _git(work, "rev-parse", "HEAD")
    _git(work, "commit", "-qm", "unreleased", "--allow-empty")
    _git(
        work, "clone", "-q", "--bare", str(work), str(remotes / "owner" / f"{repo}.git")
    )
    return release


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return a home with stub uv and llm-prompts commands, and a local remote per tool."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {"uv": _UV, "llm-prompts": _LLM_PROMPTS}.items():
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    releases = {
        entry["package"]: _publish(tmp_path / "remotes", entry["repo"])
        for entry in _registry()
    }
    (tmp_path / "releases.json").write_text(json.dumps(releases))
    return tmp_path


def _registry() -> list[dict[str, str]]:
    entries: list[dict[str, str]] = json.loads(
        (Path(repos.__file__).parent.parent / "repos.json").read_text(encoding="utf-8")
    )["repos"]
    return entries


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


def _output(home: Path, *, check: bool = True, base: str = "") -> str:
    result = subprocess.run(
        ["sh", str(_SCRIPT)],
        check=check,
        capture_output=True,
        text=True,
        stdin=subprocess.DEVNULL,
        env={
            "HOME": str(home),
            "PATH": f"{home / 'bin'}:/usr/bin:/bin",
            "LLM_PROMPTS_REPO_BASE": base or f"file://{home / 'remotes' / 'owner'}",
        },
    )
    return result.stdout + result.stderr


def _clone(home: Path, name: str) -> Path:
    return home / ".llm-prompts" / name


def _installs(calls: list[str]) -> list[str]:
    return [call for call in calls if call.startswith("uv tool install")]


def test_a_new_install_clones_each_tool_at_its_release_and_creates_the_config(
    fresh: Path,
) -> None:
    (fresh / "lands-on-path").touch()

    calls = _run(fresh)

    clone = _clone(fresh, "llm-prompts")
    assert _installs(calls) == [f"uv tool install {clone} --reinstall --force"]
    releases = json.loads((fresh / "releases.json").read_text())
    assert {
        name: _git(_clone(fresh, name), "rev-parse", "HEAD") for name in releases
    } == releases
    assert "llm-prompts setup --init" in calls
    assert "llm-prompts setup" not in calls


def test_the_script_clones_every_registry_tool() -> None:
    listed = re.search(r'^TOOLS="(.*)"$', _SCRIPT.read_text(), re.MULTILINE)

    assert listed is not None
    assert listed[1].split() == [f"{e['package']}:{e['repo']}" for e in _registry()]


def test_an_existing_clone_of_the_same_repo_is_reused_as_it_is(home: Path) -> None:
    clone = _clone(home, "cline-hooks")
    _git(
        home,
        "clone",
        "-q",
        f"file://{home / 'remotes' / 'owner' / 'hooks.git'}",
        str(clone),
    )
    head = _git(clone, "rev-parse", "HEAD")

    _run(home)

    assert _git(clone, "rev-parse", "HEAD") == head


def test_a_clone_with_another_origin_is_reused_with_a_warning(home: Path) -> None:
    clone = _clone(home, "llm-prompts")
    _git(
        home,
        "clone",
        "-q",
        f"file://{home / 'remotes' / 'owner' / 'prompts.git'}",
        str(clone),
    )
    _git(
        clone,
        "remote",
        "set-url",
        "origin",
        "https://github.com/old-owner/old-prompts.git",
    )

    output = _output(home)

    assert f"{clone} has origin https://github.com/old-owner/old-prompts.git" in output
    assert _installs((home / "calls").read_text().splitlines()) == [
        f"uv tool install {clone} --reinstall --force"
    ]


def test_a_folder_that_is_not_a_clone_of_llm_prompts_stops_the_install(
    home: Path,
) -> None:
    clone = _clone(home, "llm-prompts")
    clone.mkdir(parents=True)
    (clone / "notes.txt").write_text("mine")

    output = _output(home, check=False)

    assert f"{clone} is not a clone of" in output
    assert (clone / "notes.txt").read_text() == "mine"
    assert (
        not (home / "calls").exists()
        or _installs((home / "calls").read_text().splitlines()) == []
    )


def test_a_folder_that_is_not_a_clone_of_another_tool_is_skipped(home: Path) -> None:
    clone = _clone(home, "mcp-memory")
    clone.mkdir(parents=True)
    (clone / "notes.txt").write_text("mine")

    output = _output(home)

    assert f"Warning: {clone} is not a clone of" in output
    assert (
        f"Move {clone} away, or point the mcp-memory source in the config at a clone"
        in output
    )
    assert (clone / "notes.txt").read_text() == "mine"
    assert _installs((home / "calls").read_text().splitlines()) == [
        f"uv tool install {_clone(home, 'llm-prompts')} --reinstall --force"
    ]


def test_a_folder_inside_a_home_repo_is_not_a_clone(home: Path) -> None:
    _git(home, "init", "-q")
    _git(
        home,
        "remote",
        "add",
        "origin",
        f"file://{home / 'remotes' / 'owner' / 'memory.git'}",
    )
    clone = _clone(home, "mcp-memory")
    clone.mkdir(parents=True)
    (clone / "notes.txt").write_text("mine")

    output = _output(home)

    assert f"Warning: {clone} is not a clone of" in output


def test_a_clone_from_another_host_is_reused_with_a_warning(home: Path) -> None:
    clone = _clone(home, "llm-prompts")
    _git(
        home,
        "clone",
        "-q",
        f"file://{home / 'remotes' / 'owner' / 'prompts.git'}",
        str(clone),
    )
    _git(clone, "remote", "set-url", "origin", "https://example.com/owner/prompts.git")

    output = _output(home)

    assert f"{clone} has origin https://example.com/owner/prompts.git" in output


def test_a_repo_base_with_a_trailing_slash_clones_from_the_repo(fresh: Path) -> None:
    base = f"file://{fresh / 'remotes' / 'owner'}"

    _output(fresh, base=f"{base}/")

    assert _git(_clone(fresh, "llm-prompts"), "remote", "get-url", "origin") == (
        f"{base}/prompts.git"
    )


def test_a_broken_install_restores_offline_before_cloning(home: Path) -> None:
    _add_recover(home)
    (home / "broken").touch()
    (home / "saved").touch()
    (home / "config").touch()

    calls_output = _output(home, base=f"file://{home / 'unreachable'}")

    calls = (home / "calls").read_text().splitlines()
    assert "llm-prompts-recover" in calls
    assert _installs(calls) == []
    assert "Restored llm-prompts." in calls_output
    assert not _clone(home, "mcp-memory").exists()


def test_a_broken_install_reinstalls_from_its_local_clone(home: Path) -> None:
    clone = _clone(home, "llm-prompts")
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


def test_the_script_does_not_hardcode_the_agent_names() -> None:
    text = _SCRIPT.read_text() + (_SCRIPT.parent / "README.md").read_text()
    install_lines = [
        line for line in text.splitlines() if "llm-prompts install" in line
    ]

    assert not [
        name
        for name in AGENT_CLASSES
        if any(
            re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", line)
            for line in install_lines
        )
    ]
