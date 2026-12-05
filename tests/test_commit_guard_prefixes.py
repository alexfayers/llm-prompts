"""Tests for the commit receipt guard's detection of test runs behind env prefixes and echoed exit codes, and its blocks of chained commands."""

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
            "CLINE_HOOKS_SERVER=0 just > j.log 2>&1; echo exit $?",
            "CLINE_HOOKS_SERVER=0 just > j.log 2>&1; echo exit $?; tail j.log; rm j.log",
            "rm j.log && CLINE_HOOKS_SERVER=0 just > j.log 2>&1; echo exit $?",
            "just &> j.log; echo exit $?; rm j.log",
        ],
    )
    def test_a_run_counts_behind_an_env_prefix(
        self, hook: RunHook, command: str
    ) -> None:
        ran(hook, command, tool_result="exit 0\n")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize("command", ["unset A && just", "unset A B; just"])
    def test_a_run_counts_after_unset(self, hook: RunHook, command: str) -> None:
        ran(hook, command)
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("command", "tool_result"),
        [
            ("env just --list", None),
            ("env -u A just | tail", None),
            ("env echo just", None),
            ("env -C /tmp just", None),
            ("unset A && just lint", None),
            ("just > j.log 2>&1; echo exit $?", "exit 1\n"),
            ("just && rm j.log > j.log; echo exit $?", "exit 0\n"),
            ("just > j.log 2>&1; echo exit $?; tail j.log", "exit 1\nexit 0\n"),
            ("echo rc=0; just > j.log 2>&1; echo rc=$?; tail j.log", "rc=0\nrc=1\n"),
            ("cat old.log; just > j.log 2>&1; echo rc=$?; rm j.log", "rc=0\nrc=1\n"),
            (
                'touch "$(echo rc=0 >&2)" && just > j.log 2>&1; echo rc=$?; true',
                "rc=0\nrc=1\n",
            ),
            ("touch a > b && just > j.log 2>&1; echo rc=$?; true", "rc=0\nrc=1\n"),
            ("just 2> e.log; echo rc=$?; true", "rc=0\n"),
            ("just > j.log; echo rc=$?; true", "rc=0\n"),
        ],
    )
    def test_a_prefixed_run_that_is_not_the_test_run_does_not_count(
        self, hook: RunHook, command: str, tool_result: str | None
    ) -> None:
        ran(hook, command, tool_result=tool_result)
        assert hook("PreShell", command="git commit -m x") is not None

    @pytest.mark.parametrize(
        ("echo", "printed"),
        [
            ('; echo "exit=$?"', "exit=0"),
            ("; echo 'rc='$?", "rc=0"),
            ('; echo "exit code: $?"', "exit code: 0"),
            ("; rc=$?; echo rc=$rc", "rc=0"),
            ('; status=$?; echo "status ${status}"', "status 0"),
            ("\necho rc=$?", "rc=0"),
        ],
    )
    def test_a_redirected_run_counts_with_any_echo_of_its_exit_status(
        self, hook: RunHook, echo: str, printed: str
    ) -> None:
        command = f"just > j.log 2>&1{echo}"
        ran(hook, command, tool_result=f"{printed.replace('0', '1')}\n")
        assert hook("PreShell", command="git commit -m x") is not None
        ran(hook, command, tool_result=f"{printed}\n")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize("echo", ["; rc=$?; echo rc=$other", '; echo "rc=$? $?"'])
    def test_an_echo_that_does_not_print_the_exit_status_once_does_not_count(
        self, hook: RunHook, echo: str
    ) -> None:
        ran(hook, f"just > j.log 2>&1{echo}", tool_result="rc=0\n")
        assert hook("PreShell", command="git commit -m x") is not None

    def test_a_block_of_a_chained_commit_says_no_step_ran(self, hook: RunHook) -> None:
        chained = hook("PreShell", command="sed -i s/a/b/ f && git commit -m x")
        alone = hook("PreShell", command="git commit -m x")
        assert chained is not None and chained.block is not None
        assert alone is not None and alone.block is not None
        assert "No part of this shell call ran" in chained.block
        assert "No part" not in alone.block
