"""Tests for the wording checks on commit, PR and issue text."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from cline_hooks.core.plugin import HookResult

from llm_prompts.guards.artifact_text import ArtifactText


@pytest.fixture(autouse=True)
def guards_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the guards on."""
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")


def _guard(command: str, root: Path | str = "/work") -> HookResult | None:
    return ArtifactText().on_hook(
        "PreShell",
        logger=logging.getLogger("test"),
        command=command,
        workspace_roots=[str(root)],
    )


def test_commit_message_with_a_banned_word_is_blocked() -> None:
    result = _guard("git commit -m 'fix: add a seam'")
    assert result is not None
    assert result.block
    assert "banned-word" in result.block
    assert "line 1" in result.block


def test_commit_message_without_a_banned_word_passes() -> None:
    assert _guard("git commit -m 'fix: add an interface'") is None


@pytest.mark.parametrize(
    ("command", "check"),
    [
        ("git commit -m 'fix: a seam'", "banned-word"),
        ("git commit -qm 'fix: a seam'", "banned-word"),
        ("git commit -m'fix: a seam'", "banned-word"),
        ("git commit --message='fix: a seam'", "banned-word"),
        ("git commit --message 'fix: a seam'", "banned-word"),
        ("git commit -m 'fix: a\n\nsecond seam'", "banned-word"),
        ("gh pr create --title 'a seam' --body ok", "banned-word"),
        ("gh pr create --title ok --body 'a seam'", "banned-word"),
        ("gh pr create -t ok -b 'a seam'", "banned-word"),
        ("gh pr edit 5 --body 'a; b'", "semicolon"),
        ("gh issue create --title ok --body 'a \u2014 b'", "non-ascii"),
        ("gh issue comment 5 --body 'a seam'", "banned-word"),
        ("git commit -m \"$(cat <<'EOF'\nfix: ok\n\na seam\nEOF\n)\"", "banned-word"),
        ("gh pr create --title ok --body-file - <<'EOF'\na seam\nEOF", "banned-word"),
    ],
)
def test_command_forms_are_blocked(command: str, check: str) -> None:
    result = _guard(command)
    assert result is not None
    assert result.block
    assert check in result.block


@pytest.mark.parametrize(
    ("command", "flag"),
    [
        ("git commit -F msg.txt", "-F"),
        ("git commit --file msg.txt", "--file"),
        ("gh pr create --body-file msg.txt", "--body-file"),
        ("gh pr edit 5 --body-file=msg.txt", "--body-file"),
        ("gh issue comment 5 -F msg.txt", "-F"),
    ],
)
def test_file_forms_are_blocked(command: str, flag: str, tmp_path: Path) -> None:
    (tmp_path / "msg.txt").write_text("ok\nthe corpus\n")
    result = _guard(command, tmp_path)
    assert result is not None
    assert result.block
    assert "line 2" in result.block


@pytest.mark.parametrize(
    "command",
    [
        "git commit -m 'let us probably actually go'",
        "git commit -m 'fix: `seam` is banned'",
        "git commit --amend --no-edit",
        "git log -m 'a seam'",
        "gh pr view 5 --body 'a seam'",
        "echo 'a seam'",
    ],
)
def test_other_text_passes(command: str) -> None:
    assert _guard(command) is None


def test_the_guard_is_off_outside_pi(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLINE_HOOKS_FRONTEND")
    assert _guard("git commit -m 'a seam'") is None
