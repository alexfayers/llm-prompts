"""Tests for the commit receipt guard's detection of test runs behind env prefixes and echoed exit codes."""

from __future__ import annotations

import pytest
from test_commit_guard import RunHook, guards_on, hook, ran, repo

__all__ = ["guards_on", "hook", "repo"]


@pytest.mark.real_io
@pytest.mark.usefixtures("guards_on")
class TestPrefixedTestRuns:
    @pytest.mark.parametrize(
        "command",
        [
            "env -u CLINE_HOOKS_SERVER -u NODE_OPTIONS just",
            "env A=1 just",
            "env -i PATH=/usr/bin just",
            "unset A && just",
            "unset A B; just",
            "CLINE_HOOKS_SERVER=0 just > j.log 2>&1; echo exit $?",
        ],
    )
    def test_a_run_counts_behind_an_env_prefix_or_unset(
        self, hook: RunHook, command: str
    ) -> None:
        ran(hook, command, tool_result="exit 0\n")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("command", "tool_result"),
        [
            ("env just --list", None),
            ("env -u A just | tail", None),
            ("env echo just", None),
            ("unset A && just lint", None),
            ("just > j.log 2>&1; echo exit $?", "exit 1\n"),
        ],
    )
    def test_a_prefixed_run_that_is_not_the_test_run_does_not_count(
        self, hook: RunHook, command: str, tool_result: str | None
    ) -> None:
        ran(hook, command, tool_result=tool_result)
        assert hook("PreShell", command="git commit -m x") is not None
