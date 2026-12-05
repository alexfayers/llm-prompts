"""Tests for the guard that makes an agent read skill and rule files in full."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from llm_prompts.guards.full_read import FullReadGuard

LOGGER = logging.getLogger("test")


@pytest.fixture
def skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Turn the guards on and return a small skill file."""
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")
    path = tmp_path / "skills" / "demo" / "SKILL.md"
    path.parent.mkdir(parents=True)
    path.write_text("".join(f"line {n}\n" for n in range(1, 101)))
    return path


def read(
    path: Path, offset: int | None = None, limit: int | None = None, task: str = "t"
) -> bool:
    """Report whether the guard blocks a pi read of the file."""
    parameters: dict[str, object] = {"path": path.name}
    if limit is not None:
        start = offset or 1
        parameters |= {"start_line": start, "end_line": start + limit - 1}
    elif offset is not None:
        parameters["start_line"] = offset
    result = FullReadGuard().on_hook(
        "PreToolUse",
        logger=LOGGER,
        task_id=task,
        tool_name="read_file",
        parameters=parameters,
        workspace_roots=[str(path.parent)],
    )
    return result is not None and bool(result.block)


def shell(command: str, cwd: Path, task: str = "t") -> bool:
    """Report whether the guard blocks the shell line."""
    result = FullReadGuard().on_hook(
        "PreShell",
        logger=LOGGER,
        task_id=task,
        command=command,
        workspace_roots=[str(cwd)],
    )
    return result is not None and bool(result.block)


def test_a_skill_or_rule_file_must_be_read_in_full(skill: Path, tmp_path: Path) -> None:
    rule = tmp_path / ".pi" / "rules" / "shell.md"
    rule.parent.mkdir(parents=True)
    rule.write_text("a\nb\nc\n")
    doc = tmp_path / "docs" / "rules" / "no-console.md"
    doc.parent.mkdir(parents=True)
    doc.write_text("a\nb\nc\n")
    other = tmp_path / "notes.md"
    other.write_text("a\nb\nc\n")
    part = skill.parent / "references" / "part.md"
    part.parent.mkdir()
    part.write_text("a\nb\nc\n")

    assert read(skill, offset=10, limit=20)
    assert read(skill, offset=50)
    assert read(rule, limit=1)
    assert read(part, limit=1)
    assert not read(other, limit=1)
    assert not read(doc, limit=1)
    assert not read(skill, limit=100)
    assert not read(skill, offset=40, limit=5), (
        "a file already read in full may be re-read in part"
    )
    assert not read(skill.parent / "missing.md", limit=1, task="u")
    FullReadGuard().on_hook("PreCompact", logger=LOGGER, task_id="t")
    assert read(skill, offset=40, limit=5), "compaction drops what the session read"


def test_a_file_over_the_read_cap_may_be_read_in_contiguous_chunks(skill: Path) -> None:
    skill.write_text("".join(f"line {n}\n" for n in range(1, 3001)))

    assert read(skill, offset=2001)
    assert not read(skill)
    assert read(skill, offset=2500)
    assert not read(skill, offset=2001, limit=500)
    assert not read(skill, offset=2501)
    assert not read(skill, offset=100, limit=10)

    skill.write_text("".join(f"{n} {'x' * 99}\n" for n in range(1, 1001)))
    assert not read(skill, task="u")
    assert read(skill, offset=600, task="u")
    assert not read(
        skill, offset=len(skill.read_bytes()[: 50 * 1024].splitlines()), task="u"
    )


def test_shell_filtering_of_a_skill_file_is_blocked_until_it_is_read(
    skill: Path,
) -> None:
    cwd = skill.parent
    assert shell("grep -n foo SKILL.md", cwd)
    assert shell(f"cat {skill} | head -20", cwd)
    assert shell("sed -n 1,20p SKILL.md", cwd)
    assert shell("head -5 ../*/SKILL.md", cwd)
    assert not shell("grep -rn foo .", cwd)
    assert not shell("grep -rln SKILL.md .", cwd)
    assert not shell("grep -l foo SKILL.md", cwd)
    assert not shell("cat notes.txt", cwd)
    assert not read(skill)
    assert not shell("grep -n foo SKILL.md", cwd)

    part = cwd / "part.md"
    part.write_text("new\n")
    FullReadGuard().on_hook(
        "TrackToolUse",
        logger=LOGGER,
        task_id="t",
        tool_name="write_to_file",
        parameters={"path": "part.md"},
        workspace_roots=[str(cwd)],
    )
    assert not shell("grep -n new part.md", cwd), (
        "a file the agent wrote counts as read"
    )
