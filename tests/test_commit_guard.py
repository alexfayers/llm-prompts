"""Tests for the commit receipt guard."""

from __future__ import annotations

import contextlib
import json
import logging
import multiprocessing
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest
from cline_hooks.core.plugin import HookResult
from conftest import run_capturing_exit

from llm_prompts import cli
from llm_prompts.guards import commit_guard
from llm_prompts.guards.commit_guard import CommitGuard, PrimaryCheckoutGuard
from llm_prompts.guards.receipts import ReceiptStore, tree_fingerprint
from llm_prompts.main_sync import KEPT_STASH, saved_conflicts

LOGGER = logging.getLogger("test")
RunHook = Callable[..., HookResult | None]


@pytest.fixture
def guards_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the guards on."""
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a git repo whose test command is `just`."""
    path = tmp_path / "repo"
    path.mkdir()
    (path / "justfile").write_text("default:\n", encoding="utf-8")
    (path / "a.txt").write_text("one", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    monkeypatch.delenv("PI_CONTEXT_TEST_CMD", raising=False)
    return path


@pytest.fixture
def hook(repo: Path) -> RunHook:
    """Return a function that sends a hook event to the guard from the repo."""

    def run(hook_name: str, **kwargs: object) -> HookResult | None:
        return CommitGuard().on_hook(
            hook_name, logger=LOGGER, workspace_roots=[str(repo)], **kwargs
        )

    return run


def ran(
    hook: RunHook,
    command: str,
    success: bool = True,
    changes: Callable[[], object] = lambda: None,
    **extra: object,
) -> None:
    """Report a shell call starting, making the changes, then finishing."""
    hook("PreShell", command=command)
    changes()
    hook(
        "PostToolUse",
        tool_name="execute_command",
        parameters={"command": command},
        success=success,
        **extra,
    )


def _with_remote(repo: Path) -> list[str]:
    """Commit the repo on `main`, point `origin/HEAD` and `origin/main` at it, create `pr` there, give `origin/pr` one commit beyond it, and return the git command for the repo."""
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "init"], check=True)
    subprocess.run([*git, "branch", "-M", "main"], check=True)
    subprocess.run([*git, "branch", "pr"], check=True)
    subprocess.run([*git, "update-ref", "refs/remotes/origin/main", "HEAD"], check=True)
    work = subprocess.run(
        [*git, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "work"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run([*git, "update-ref", "refs/remotes/origin/pr", work], check=True)
    subprocess.run(
        [*git, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"],
        check=True,
    )
    return git


def _reviewed(repo: Path, *receipts: str) -> None:
    """Run `llm-prompts review-receipt` in the repo for each receipt, both by default."""
    with contextlib.chdir(repo):
        for receipt in receipts or ("scope", "clean"):
            with patch("sys.argv", ["llm-prompts", "review-receipt", receipt]):
                assert run_capturing_exit(cli.main) is None


@pytest.mark.real_io
@pytest.mark.usefixtures("guards_on")
class TestCommitGuard:
    def test_commit_needs_a_test_run_on_the_same_files(
        self, hook: RunHook, repo: Path
    ) -> None:
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "redirected to a file" in (blocked.block or "")

        ran(hook, "just")
        assert hook("PreShell", command="git commit -m x") is None
        subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
        assert hook("PreShell", command="git commit -m x") is None

        (repo / "a.txt").write_text("two", encoding="utf-8")
        assert hook("PreShell", command="git commit -m x") is not None

    def test_a_mode_change_after_the_test_run_needs_a_new_run(
        self, hook: RunHook, repo: Path
    ) -> None:
        ran(hook, "just")
        (repo / "a.txt").chmod(0o755)
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, "just")
        (repo / "a.txt").unlink()
        (repo / "a.txt").symlink_to("justfile")
        assert hook("PreShell", command="git commit -m x") is not None

    def test_a_submodule_moved_after_the_test_run_needs_a_new_run(
        self, hook: RunHook, repo: Path
    ) -> None:
        sub = repo / "sub"
        sub.mkdir()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(["git", "init", "-q", str(sub)], check=True)
        subprocess.run(
            [*git, "-C", str(sub), "commit", "-q", "--allow-empty", "-m", "one"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(repo), "add", "sub"], check=True, capture_output=True
        )
        ran(hook, "just")
        assert hook("PreShell", command="git commit -m x") is None

        subprocess.run(
            [*git, "-C", str(sub), "commit", "-q", "--allow-empty", "-m", "two"],
            check=True,
        )
        assert hook("PreShell", command="git commit -m x") is not None

    def test_only_a_passing_run_of_the_test_command_by_itself_counts(
        self, hook: RunHook, repo: Path
    ) -> None:
        ran(hook, "just", success=False)
        ran(hook, "just | cat")
        ran(hook, "just lint")
        hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "just", "action": "start"},
            success=True,
        )
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, f"cd {repo} && timeout 600 just", parent_tool_call_id="outer")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_just_run_with_a_uv_run_override_counts(
        self, hook: RunHook, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        ran(hook, "just --set uv_run 'uv run' lint")
        ran(hook, "just --set uv_run")
        ran(hook, "just --set uv_run true")
        ran(hook, "just --set uv_run 'uv run true'")
        ran(hook, "just --set uv_run 'uv run --help'")
        ran(hook, "just --set uv_run 'uv run -q;#'")
        ran(hook, "just --set other x")
        ran(hook, "just --set uv_run 'uv run' --set other x")
        assert hook("PreShell", command="git commit -m x") is not None

        monkeypatch.setenv("PI_CONTEXT_TEST_CMD", "just test")
        ran(hook, "just --set uv_run 'uv run' test")
        assert hook("PreShell", command="git commit -m x") is not None

        monkeypatch.delenv("PI_CONTEXT_TEST_CMD")
        ran(hook, "just --set uv_run 'uv run --frozen' > j.log 2>&1")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_locked_uv_run_of_the_test_command_counts(
        self, hook: RunHook, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PI_CONTEXT_TEST_CMD", "uv run pytest")
        ran(hook, "uv run --locked --help pytest")
        ran(hook, "uv run pytest --locked")
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, "uv run --locked --no-sync pytest")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_test_run_in_a_line_that_does_not_parse_says_it_was_not_counted(
        self, hook: RunHook, repo: Path
    ) -> None:
        noted = hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": f"cd {repo} && python3 - <<'EOF'\nx\nEOF\njust\n("},
            success=True,
        )
        assert noted is not None and noted.notes == [
            "The test run was not counted: the shell line did not parse (for example, an unclosed parenthesis). Run the test command alone."
        ]
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and blocked.block is not None
        assert "did not parse" in blocked.block

        ran(hook, "just")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_test_run_after_a_quoted_heredoc_counts(
        self, hook: RunHook, repo: Path
    ) -> None:
        ran(hook, f"cd {repo} && python3 - <<'EOF'\nx\nEOF\njust")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize("git", ["git commit -m x", "git push"])
    @pytest.mark.parametrize(
        ("before", "after"),
        [
            ("echo \"<<'EOF'\"", ""),
            ("true # <<'EOF'", ""),
            ("cat <<<'EOF'", ""),
            ("cat <<'EOF' \"a\n\"\nx\nEOF", 'echo "\n'),
            ("cat <<'E'OF\nx\nEOF", "E\n"),
            ("cat <<-'E'OF\nx\nEOF", "E\n"),
            ('cat <<\\E"OF"\nx\nEOF', "E\n"),
            ("git add a.txt && git commit -F - <<'E'OF\nx\nEOF", "E\n"),
        ],
    )
    def test_a_quoted_delimiter_outside_a_heredoc_hides_no_command(
        self, hook: RunHook, repo: Path, before: str, after: str, git: str
    ) -> None:
        line = f"{before}\n{git}\n{after}EOF"
        assert (
            commit_guard._parse(line) is None
            or hook("PreShell", command=line) is not None
        )
        assert commit_guard._parse(f"{line}\ncat <<'X'\ny\nX") is None

    @pytest.mark.parametrize("after", ["", "\ncat <<'X'\ny\nX"])
    def test_a_line_that_breaks_the_shell_tokenizer_does_not_parse(
        self, after: str
    ) -> None:
        assert commit_guard._parse(f'git push "$(cat <<-EOF\n)"{after}') is None

    @pytest.mark.parametrize(
        ("gate", "command"),
        [
            ("", "cat <<'EOF' > notes.md\nrun just\nEOF\n("),
            ("", "cat <<'EOF' > notes.md\n\tEOF\nrun just\nEOF\n("),
            ("uv run pytest", "uv run python - <<'EOF'\nx\nEOF\n("),
        ],
    )
    def test_an_unparsed_line_without_the_test_command_outside_a_heredoc_gets_no_note(
        self,
        hook: RunHook,
        monkeypatch: pytest.MonkeyPatch,
        gate: str,
        command: str,
    ) -> None:
        if gate:
            monkeypatch.setenv("PI_CONTEXT_TEST_CMD", gate)
        noted = hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": command},
            success=True,
        )
        assert noted is None
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and blocked.block is not None
        assert "did not parse" not in blocked.block

    @pytest.mark.parametrize("command", ["just > /tmp/j.log", "just > j.log 2>&1"])
    def test_a_redirected_run_counts_only_when_it_passes_alone(
        self, hook: RunHook, command: str
    ) -> None:
        ran(hook, command, success=False)
        ran(hook, f"{command}; echo rc=$?")
        ran(hook, f"{command}; echo rc=$?", tool_result="rc=1\n")
        ran(hook, f"{command}; echo rc=$? > out", tool_result="")
        ran(hook, f"{command}; echo rc=$?; echo rc=0", tool_result="rc=1\nrc=0\n")
        ran(hook, f"{command}; echo rc=$?", tool_result="rc=0\nrc=1\n")
        ran(hook, f"cat old.log && {command}; echo rc=$?", tool_result="rc=0\nrc=1\n")
        ran(hook, f"cat old.log && {command}; echo rc=$?", tool_result="rc=0\n")
        ran(hook, f"true || {command}; echo rc=$?", tool_result="rc=0\n")
        ran(hook, f"echo 'a;b' && {command}; echo rc=$?", tool_result="rc=0\n")
        ran(hook, f"! {command}; echo rc=$?", tool_result="rc=0\n")
        ran(hook, "just; echo exit=$?", tool_result="exit=0\n")
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, f"{command} && echo ok")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("before", "name"),
        [("cd . && ", "rc"), ("cd . && ", "exit"), ("cd . && true; ", "rc")],
    )
    def test_a_redirected_run_counts_when_its_echoed_exit_code_is_zero(
        self, hook: RunHook, before: str, name: str
    ) -> None:
        ran(
            hook,
            f"{before}just > j.log 2>&1; echo {name}=$?",
            tool_result=f"{name}=0\n\n[output truncated]\n",
        )
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_run_chained_before_a_command_that_may_change_files_does_not_count(
        self, hook: RunHook, repo: Path
    ) -> None:
        ran(hook, "just && rm a.txt")
        assert hook("PreShell", command="git commit -m x") is not None
        ran(hook, "just && echo x > a.txt")
        ran(hook, "just && echo x >> a.txt")
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, "just && echo done > /dev/null")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("command", "tool_result"),
        [("cd . && just", None), ("just > j.log 2>&1; echo rc=$?", "rc=0\n")],
    )
    def test_a_commit_waits_until_the_fixes_of_a_run_are_staged(
        self, hook: RunHook, repo: Path, command: str, tool_result: str | None
    ) -> None:
        (repo / "a.txt").write_text("edited", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
        (repo / "a.txt").write_text("edited again", encoding="utf-8")
        ran(hook, "just")
        assert hook("PreShell", command="git commit -m x") is None

        subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
        ran(
            hook,
            command,
            changes=lambda: (repo / "a.txt").write_text("fixed", encoding="utf-8"),
            tool_result=tool_result,
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "stage" in (blocked.block or "")
        ran(hook, "timeout 600 just")
        assert hook("PreShell", command="git commit -m x") is not None

        subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_commit_names_only_the_fixes_still_unstaged(
        self, hook: RunHook, repo: Path
    ) -> None:
        def fix_files() -> None:
            for name in ("a.txt", "b.txt", "c.txt"):
                (repo / name).write_text("fixed", encoding="utf-8")

        for name in ("b.txt", "c.txt"):
            (repo / name).write_text("one", encoding="utf-8")
        git = ["git", "-C", str(repo)]
        subprocess.run([*git, "add", "-A"], check=True)
        ran(hook, "just", changes=fix_files)
        subprocess.run([*git, "add", "a.txt"], check=True)
        subprocess.run([*git, "checkout", "--", "b.txt"], check=True)
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None
        assert "c.txt" in (blocked.block or "")
        assert "a.txt" not in (blocked.block or "")
        assert "b.txt" not in (blocked.block or "")

    @pytest.mark.parametrize(
        "command",
        [
            "git add a.txt && git commit -m x",
            "git add a.txt && git commit -m x && git -P log --oneline -2 | cat",
            'git add a.txt && git commit -m "$(cat <<EOF\nfix: x\nEOF\n)"',
            'git add a.txt && git commit -m "$(cat <<-EOF\n\tfix: x\n\tEOF\n)"',
            *(
                f'git add a.txt && git commit -m "$(cat <<{quoted}\nfix: x\nEOF\n)"'
                for quoted in ["'EOF'", "-'EOF'", '-"EOF"', "-\\EOF"]
            ),
            "git add a.txt && git commit -F - <<'EOF'\nfix: $(git reset a.txt)\nEOF",
            "git commit -am x",
            "git commit --all -m x",
        ],
    )
    def test_a_commit_counts_the_fixes_its_line_stages(
        self, hook: RunHook, repo: Path, command: str
    ) -> None:
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        ran(
            hook,
            "just",
            changes=lambda: (repo / "a.txt").write_text("fixed", encoding="utf-8"),
        )
        assert hook("PreShell", command=command) is None

    def test_a_commit_skips_files_a_run_only_touched(
        self, hook: RunHook, repo: Path
    ) -> None:
        def touch_justfile_and_fix_a() -> None:
            os.utime(repo / "justfile", (0, 0))
            (repo / "a.txt").write_text("fixed", encoding="utf-8")
            (repo / "run.sh").chmod(0o755)

        (repo / "run.sh").write_text("", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        ran(hook, "just", changes=touch_justfile_and_fix_a)
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "a.txt" in (blocked.block or "")
        assert "run.sh" in (blocked.block or "")
        assert "justfile" not in (blocked.block or "")

    def test_a_commit_names_a_fix_that_only_changed_the_mode(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "run.sh").write_text("", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        (repo / "run.sh").write_text("edited", encoding="utf-8")
        ran(hook, "just", changes=lambda: (repo / "run.sh").chmod(0o755))
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "run.sh" in (blocked.block or "")

    @pytest.mark.parametrize(
        "lines",
        [
            ["git add a.txt || git commit -m x"],
            ["false && git add a.txt; git commit -m x"],
            ["git add a.txt | git commit -m x"],
            ["git add a.txt & git commit -m x"],
            ["(git add a.txt) && git commit -m x"],
            ["git add a.txt && git reset a.txt && git commit -m x"],
            ["git commit -m x && git add a.txt"],
            *(
                [f"git add {options} a.txt && git commit -m x"]
                for options in ["-vp", "-nA", "--patc", "--dry", "--intent"]
            ),
            ["git add --refresh a.txt && git commit -m x"],
            ["GIT_INDEX_FILE=/tmp/idx git add a.txt && git commit -m x"],
            ["git add a.txt && git add -i && git commit -m x"],
            ["git add a.txt && git add -e && git commit -m x"],
            ["git add a.txt && git commit -m x b.txt"],
            ['git add a.txt && git commit -m "$(git reset a.txt)"'],
            ["git commit -F - <<'EOF'\nfix: x\nEOF"],
            [
                'git add a.txt && git commit -m "$(cat <<EOF\n$(git reset a.txt)\nEOF\n)"'
            ],
            ["git add a.txt && x=$(git reset a.txt) git commit -m x"],
            [
                "git add a.txt && git add justfile $(git reset -q a.txt) && git commit -m x"
            ],
            ["git add a.txt", "git commit -m x b.txt"],
            ["git add a.txt", "git commit -om x -- b.txt"],
            ["git add a.txt && git commit -m x && git push", "git commit -m x"],
        ],
    )
    def test_a_commit_waits_for_fixes_an_earlier_step_may_not_stage(
        self, hook: RunHook, repo: Path, lines: list[str]
    ) -> None:
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        ran(
            hook,
            "just",
            changes=lambda: (repo / "a.txt").write_text("fixed", encoding="utf-8"),
        )
        for line in lines[:-1]:
            if hook("PreShell", command=line) is None:
                subprocess.run(line, shell=True, cwd=repo, check=True)
        blocked = hook("PreShell", command=lines[-1])
        assert blocked is not None and "`a.txt`" in (blocked.block or "")

    def test_a_commit_sent_with_a_sibling_add_says_to_chain_them(
        self, hook: RunHook, repo: Path
    ) -> None:
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        ran(
            hook,
            "just",
            changes=lambda: (repo / "a.txt").write_text("fixed", encoding="utf-8"),
        )
        assert hook("PreShell", command="git add a.txt") is None
        toplevel = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        prefix = f"git -C {shlex.quote(toplevel)} add -- ':(literal)a.txt' &&"
        (repo / "sub").mkdir()
        for commit in (
            "git commit -m x",
            "git -C sub commit -m x",
            f"cd .. && git -C {repo.name} commit -m x",
        ):
            blocked = hook("PreShell", command=commit)
            assert blocked is not None
            assert f"`{prefix}`" in (blocked.block or "")
            cd, _, git = commit.rpartition("git ")
            assert hook("PreShell", command=f"{cd}{prefix} git {git}") is None
        blocked = hook("PreShell", command='git commit -m "$(printf x)"')
        assert blocked is not None
        assert "shell call of its own" in (blocked.block or "")
        assert prefix not in (blocked.block or "")

    def test_the_add_prefix_is_left_out_for_a_name_it_cannot_show(self) -> None:
        name = os.fsdecode(b"bad\xff.txt")
        assert commit_guard._add_prefix(Path("/r"), {name}) is None
        assert commit_guard._add_prefix(Path("/r"), {"a`b.txt"}) is None
        assert (
            commit_guard._add_prefix(Path("/r"), {"a b.txt"})
            == "git -C /r add -- ':(literal)a b.txt' &&"
        )

    def test_a_run_and_commit_after_cd_count_in_the_cd_directory(
        self, repo: Path, tmp_path: Path
    ) -> None:
        def elsewhere(hook_name: str, **kwargs: object) -> HookResult | None:
            return CommitGuard().on_hook(
                hook_name, logger=LOGGER, workspace_roots=[str(tmp_path)], **kwargs
            )

        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        ran(
            elsewhere,
            f"cd {repo} && just",
            changes=lambda: (repo / "a.txt").write_text("fixed", encoding="utf-8"),
        )
        assert (
            elsewhere(
                "PreShell", command=f"cd {repo} && git add a.txt && git commit -m x"
            )
            is None
        )

    def test_a_commit_waits_for_the_fixes_of_a_run_to_a_file_with_a_non_utf8_name(
        self, hook: RunHook, repo: Path
    ) -> None:
        name = os.fsdecode(b"caf\xe9.txt")
        try:
            (repo / name).write_text("one", encoding="utf-8")
        except (OSError, UnicodeEncodeError):
            pytest.skip("the file system cannot name a file with non-UTF-8 bytes")
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        ran(
            hook,
            "just",
            changes=lambda: (repo / name).write_text("fixed", encoding="utf-8"),
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "`caf\\xe9.txt`" in (blocked.block or "")

        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_line_without_a_test_run_leaves_the_gate_undetected(
        self, hook: RunHook, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def detect(toplevel: Path) -> None:
            raise AssertionError(toplevel)

        monkeypatch.setattr(commit_guard, "_test_gate", detect)
        assert (
            hook("PreShell", command="cd . && ls && cat x && wc -l y && rg z") is None
        )

    def test_a_run_whose_start_was_not_seen_does_not_count(self, hook: RunHook) -> None:
        hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "just"},
            success=True,
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "did not see it start" in (blocked.block or "")

    def test_a_redirected_or_chained_run_counts_when_its_result_decides_the_call(
        self, hook: RunHook
    ) -> None:
        ran(hook, "just; ls")
        ran(hook, "just || true")
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, "ls -la; just > /tmp/just.log 2>&1")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("files", "command"),
        [
            ({"package.json": '{"scripts": {"test": "vitest"}}'}, "npm test"),
            (
                {"package.json": '{"scripts": {"test": "x"}}', "yarn.lock": ""},
                "yarn test",
            ),
            (
                {"package.json": '{"scripts": {"test": "x"}}', "bun.lock": ""},
                "bun run test",
            ),
            (
                {"package.json": '{"scripts": {"test": "x"}}', "bun.lockb": ""},
                "bun run test",
            ),
            ({"Makefile": "build:\n\ttrue\ntest:\n\ttrue\n"}, "make test"),
            ({"Cargo.toml": ""}, "cargo test"),
            ({"go.mod": ""}, "go test ./..."),
            ({"pytest.ini": ""}, "pytest"),
            ({"pyproject.toml": "[tool.pytest.ini_options]\n"}, "pytest"),
        ],
    )
    def test_the_gate_is_detected_from_the_repo_files(
        self,
        hook: RunHook,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        files: dict[str, str],
        command: str,
    ) -> None:
        monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
        (repo / "justfile").unlink()
        for name, text in files.items():
            (repo / name).write_text(text, encoding="utf-8")
        assert hook("PreShell", command="git commit -m x") is not None

        ran(hook, f"{command} && echo done")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_gradle_wrapper_run_satisfies_the_gradlew_gate(
        self, hook: RunHook, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        which = shutil.which
        monkeypatch.setattr(
            shutil, "which", lambda name: which(name) if "/" in name else None
        )
        (repo / "justfile").unlink()
        (repo / "gradlew").write_text("", encoding="utf-8")
        (repo / "gradlew").chmod(0o755)
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "`./gradlew test`" in (blocked.block or "")

        ran(hook, "./gradlew test && echo done")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_gate_whose_path_program_is_not_executable_is_skipped(
        self, hook: RunHook, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        which = shutil.which
        monkeypatch.setattr(
            shutil, "which", lambda name: which(name) if "/" in name else None
        )
        (repo / "justfile").unlink()
        (repo / "gradlew").write_text("", encoding="utf-8")
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        "command", ["/usr/bin/just", "/usr/bin/timeout 600 just", ".venv/bin/just"]
    )
    def test_a_run_typed_with_a_path_still_satisfies_the_gate(
        self, hook: RunHook, command: str
    ) -> None:
        ran(hook, command)
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_gate_whose_tool_is_missing_gives_way_to_the_next(
        self, hook: RunHook, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            shutil, "which", lambda name: None if name == "just" else f"/bin/{name}"
        )
        (repo / "package.json").write_text(
            '{"scripts": {"test": "x"}}', encoding="utf-8"
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "`npm test`" in (blocked.block or "")

    def test_a_repo_whose_only_gate_tool_is_missing_has_no_gate(
        self, hook: RunHook, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(shutil, "which", lambda name: None)
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        "makefile", ["build:\n\ttrue\n", "test := x\n", "test = x\n", "test ::= x\n"]
    )
    def test_a_makefile_without_a_test_target_picks_no_make_gate(
        self,
        hook: RunHook,
        repo: Path,
        monkeypatch: pytest.MonkeyPatch,
        makefile: str,
    ) -> None:
        monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
        (repo / "justfile").unlink()
        (repo / "Makefile").write_text(makefile, encoding="utf-8")
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_passing_gate_counts_whatever_its_output_shows(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        (repo / "package.json").write_text(
            '{"scripts": {"test": "jest"}}', encoding="utf-8"
        )
        ran(
            hook,
            "npm test",
            result="[capped: 51291 chars, ref rc-1; result_fetch({ref})]",
        )
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_test_run_on_files_that_already_passed_is_skipped(
        self, hook: RunHook, repo: Path
    ) -> None:
        assert hook("PreShell", command="just") is None

        ran(hook, "just")
        skipped = hook("PreShell", command="timeout 600 just")
        assert skipped is not None and skipped.updated_input is not None
        assert skipped.updated_input["command"].startswith("echo ")
        assert skipped.fallback_notes

        (repo / "a.txt").write_text("two", encoding="utf-8")
        assert hook("PreShell", command="just") is None

    def test_only_a_test_run_by_itself_is_skipped(
        self, hook: RunHook, repo: Path
    ) -> None:
        ran(hook, "just")
        assert hook("PreShell", command="just lint") is None
        assert hook("PreShell", command="just && git commit -m x") is None

    @pytest.fixture
    def fake_uv(
        self, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> Path:
        """Put a `uv` on the PATH whose `--version` output is the content of the returned file, and add a uv.lock."""
        (repo / "uv.lock").write_text("lock", encoding="utf-8")
        tool = tmp_path / "bin" / "uv"
        tool.parent.mkdir()
        version = tool.with_name("uv.version")
        version.write_text("1", encoding="utf-8")
        tool.write_text(f'#!/bin/sh\ncat "{version}"\n', encoding="utf-8")
        tool.chmod(0o755)
        monkeypatch.setenv("PATH", f"{tool.parent}:{os.environ['PATH']}")
        return version

    def test_a_new_lockfile_tool_version_needs_a_new_run(
        self, hook: RunHook, fake_uv: Path
    ) -> None:
        ran(hook, "just")
        assert hook("PreShell", command="just") is not None

        fake_uv.write_text("2", encoding="utf-8")
        assert hook("PreShell", command="just") is None
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize("probe", ["exit 1", "sleep 30"])
    def test_a_failed_tool_probe_never_skips_a_run_nor_delays_a_commit(
        self,
        hook: RunHook,
        fake_uv: Path,
        monkeypatch: pytest.MonkeyPatch,
        probe: str,
    ) -> None:
        monkeypatch.setattr("llm_prompts.guards.receipts.PROBE_TIMEOUT_SECONDS", 0.5)
        ran(hook, "just")
        fake_uv.with_name("uv").write_text(f"#!/bin/sh\n{probe}\n", encoding="utf-8")
        assert hook("PreShell", command="just") is None
        ran(hook, "just")
        assert hook("PreShell", command="just") is None
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_run_in_another_directory_is_not_skipped(
        self, hook: RunHook, repo: Path
    ) -> None:
        sub = repo / "sub"
        sub.mkdir()

        def at(directory: Path, hook_name: str, **kwargs: object) -> HookResult | None:
            return CommitGuard().on_hook(
                hook_name, logger=LOGGER, workspace_roots=[str(directory)], **kwargs
            )

        at(sub, "PreShell", command="just")
        at(
            sub,
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "just"},
            success=True,
        )
        assert at(sub, "PreShell", command="just") is not None
        assert at(repo, "PreShell", command="just") is None
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_run_with_other_arguments_is_not_skipped(
        self, hook: RunHook, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PI_CONTEXT_TEST_CMD", "uv run pytest tests/unit")
        ran(hook, "uv run pytest tests/unit")
        assert hook("PreShell", command="uv run pytest tests/unit") is not None
        monkeypatch.setenv("PI_CONTEXT_TEST_CMD", "uv run pytest tests/integration")
        assert hook("PreShell", command="uv run pytest tests/integration") is None

    def test_push_also_needs_a_clean_tree(self, hook: RunHook, repo: Path) -> None:
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "init"], check=True)
        ran(hook, "just")
        assert hook("PreShell", command="git push") is None

        (repo / "new.txt").write_text("x", encoding="utf-8")
        ran(hook, "just")
        blocked = hook("PreShell", command="git push")
        assert blocked is not None and "commit" in (blocked.block or "")

    @pytest.mark.parametrize(
        "marker",
        [
            "rebase-merge",
            "rebase-apply",
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "BISECT_LOG",
        ],
    )
    def test_push_of_head_is_blocked_while_an_operation_is_in_progress(
        self, hook: RunHook, repo: Path, marker: str
    ) -> None:
        (repo / "justfile").unlink()
        (repo / ".git" / marker).mkdir()
        for command in ("git push --force-with-lease origin HEAD:pr", "git push"):
            blocked = hook("PreShell", command=command)
            assert blocked is not None and "in progress" in (blocked.block or "")
        for command in (
            "git push origin --delete old",
            "git push origin :old",
            "git push origin v1.0",
            "git push --tags",
            "git commit -m x",
            "git commit -m push",
        ):
            assert hook("PreShell", command=command) is None

    def test_an_operation_in_another_worktree_leaves_the_push_unblocked(
        self, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        other = repo.parent / "other"
        subprocess.run(
            [*git, "worktree", "add", "-q", str(other), "-b", "w"], check=True
        )
        (repo / ".git" / "rebase-merge").mkdir()

        def push() -> HookResult | None:
            return CommitGuard().on_hook(
                "PreShell",
                logger=LOGGER,
                workspace_roots=[str(other)],
                command="git push origin HEAD:new",
            )

        assert push() is None
        (repo / ".git" / "worktrees" / "other" / "rebase-merge").mkdir()
        assert push() is not None

    @pytest.mark.parametrize(
        ("checkout", "command"),
        [
            ("pr", "git push --force-with-lease origin HEAD:pr"),
            ("pr", "git push"),
            ("pr", "git -C {repo} push -u origin pr"),
            ("main", "git push origin HEAD:pr"),
            ("main", "git push origin +main:refs/heads/pr"),
            ("--detach", "git push origin HEAD:refs/heads/pr"),
        ],
    )
    def test_push_that_would_empty_a_remote_branch_is_blocked(
        self, hook: RunHook, repo: Path, checkout: str, command: str
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        subprocess.run([*git, "checkout", "-q", checkout], check=True)
        blocked = hook("PreShell", command=command.format(repo=repo))
        assert blocked is not None and "no commits beyond" in (blocked.block or "")
        assert hook("PreShell", command=command.format(repo=repo)) is None
        assert hook("PreShell", command=command.format(repo=repo)) is not None

    def test_push_with_no_remote_checks_the_branch_remote(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        subprocess.run([*git, "checkout", "-q", "pr"], check=True)
        subprocess.run(
            [*git, "update-ref", "refs/remotes/fork/pr", "refs/remotes/origin/pr"],
            check=True,
        )
        subprocess.run(
            [*git, "update-ref", "refs/remotes/origin/pr", "HEAD"], check=True
        )
        subprocess.run([*git, "config", "branch.pr.remote", "fork"], check=True)
        blocked = hook("PreShell", command="git push")
        assert blocked is not None and "fork/pr" in (blocked.block or "")

    def test_push_that_leaves_a_remote_branch_its_commits_is_allowed(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        subprocess.run([*git, "tag", "v1.0"], check=True)
        subprocess.run([*git, "checkout", "-q", "--detach"], check=True)
        subprocess.run(
            [*git, "update-ref", "refs/remotes/origin/staging", "HEAD"], check=True
        )
        for command in (
            "git push origin HEAD:staging",
            "git push origin v1.0",
            "git push --tags",
            "git push origin HEAD:refs/heads/new",
            "git push origin main",
            "git push origin --delete pr",
            "git push origin :pr",
        ):
            assert hook("PreShell", command=command) is None

        subprocess.run([*git, "checkout", "-q", "pr"], check=True)
        (repo / "a.txt").write_text("two", encoding="utf-8")
        subprocess.run([*git, "commit", "-qam", "work"], check=True)
        _reviewed(repo)
        assert hook("PreShell", command="git push") is None
        assert hook("PreShell", command="git push origin origin/main:pr") is not None

        subprocess.run(
            [*git, "symbolic-ref", "-d", "refs/remotes/origin/HEAD"], check=True
        )
        assert hook("PreShell", command="git push origin origin/main:pr") is None

    def test_a_pr_push_needs_both_review_receipts_for_its_diff(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        subprocess.run([*git, "checkout", "-q", "pr"], check=True)
        (repo / "a.txt").write_text("two", encoding="utf-8")
        subprocess.run([*git, "commit", "-qam", "work"], check=True)
        for command in ("git push", "gh pr create --fill"):
            blocked = hook("PreShell", command=command)
            assert f"run {command[:12]} in a later call" in str(
                blocked and blocked.block
            )
        _reviewed(repo, "clean")
        assert hook("PreShell", command="git push") is not None

        _reviewed(repo, "scope")
        assert hook("PreShell", command="git push") is None
        assert hook("PreShell", command="gh pr create --fill") is None
        assert hook("PreShell", command="git push origin main") is None

        (repo / "a.txt").write_text("three", encoding="utf-8")
        subprocess.run([*git, "commit", "-qam", "fix"], check=True)
        assert hook("PreShell", command="git push") is not None
        _reviewed(repo, "scope")
        assert hook("PreShell", command="git push") is not None
        _reviewed(repo, "clean")
        assert hook("PreShell", command="git push") is None

    def test_review_receipts_from_a_subdirectory_count_for_the_repo(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        subprocess.run([*git, "checkout", "-q", "pr"], check=True)
        (repo / "sub").mkdir()
        (repo / "sub" / "b.txt").write_text("two", encoding="utf-8")
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "work"], check=True)
        _reviewed(repo / "sub")
        assert hook("PreShell", command="git push") is None

    def test_a_filter_call_in_the_shell_line_writes_no_receipt(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        git = _with_remote(repo)
        subprocess.run([*git, "checkout", "-q", "pr"], check=True)
        (repo / "a.txt").write_text("two", encoding="utf-8")
        subprocess.run([*git, "commit", "-qam", "work"], check=True)
        filter_call = "python3 /skills/pr-review/filter_findings.py"
        ran(hook, f"{filter_call} --scope")
        ran(hook, f"{filter_call} <<'JSON'\n[]\nJSON", tool_result="[]")
        assert hook("PreShell", command="git push") is not None

    def test_the_push_check_leaves_the_index_unwritten(
        self, hook: RunHook, repo: Path
    ) -> None:
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "init"], check=True)
        os.utime(repo / "a.txt", (1, 1))
        index = repo / ".git" / "index"
        before = index.stat().st_mtime_ns

        hook("PreShell", command="git push")

        assert index.stat().st_mtime_ns == before

    def test_a_repo_without_a_test_command_is_left_alone(
        self, hook: RunHook, repo: Path
    ) -> None:
        (repo / "justfile").unlink()
        assert hook("PreShell", command="git commit -m x") is None

    def test_an_orphan_branch_whose_index_holds_no_justfile_is_left_alone(
        self, hook: RunHook, repo: Path
    ) -> None:
        git = _with_remote(repo)
        subprocess.run([*git, "checkout", "-q", "--orphan", "assets"], check=True)
        subprocess.run([*git, "rm", "-rq", "--cached", "."], check=True)
        (repo / "shot.png").write_text("png", encoding="utf-8")
        subprocess.run([*git, "add", "shot.png"], check=True)
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("gate", "removal"),
        [
            ("justfile", "git rm -rq . &&"),
            ("justfile", "cd . && git rm -q -- justfile &&"),
            ("tests/test_a.py", "git rm -rq tests && git add shot.png &&"),
        ],
    )
    def test_a_commit_after_a_git_rm_of_the_gate_files_in_the_same_call_is_left_alone(
        self, hook: RunHook, repo: Path, gate: str, removal: str
    ) -> None:
        if gate != "justfile":
            (repo / "justfile").unlink()
            for name in ["pyproject.toml", "uv.lock", gate]:
                (repo / name).parent.mkdir(exist_ok=True)
                (repo / name).write_text("", encoding="utf-8")
        _with_remote(repo)
        assert hook("PreShell", command=f"{removal} git commit -m x") is None

    @pytest.mark.parametrize(
        "command",
        [
            "git rm -nrq . && git commit -m x",
            "git rm -rq * && git commit -m x",
            "git rm -q justfile ; git commit -m x",
            "git rm -q justfile || git commit -m x",
            "! git rm -q justfile && git commit -m x",
            "git rm -q --cached justfile && git commit -m x",
            "git rm -q justfile && git restore -s HEAD -- justfile && git commit -m x",
            "git rm -q justfile && git push",
        ],
    )
    def test_a_git_rm_of_the_justfile_that_may_leave_it_still_needs_the_tests(
        self, hook: RunHook, repo: Path, command: str
    ) -> None:
        _with_remote(repo)
        (repo / "a.txt").write_text("two", encoding="utf-8")
        assert hook("PreShell", command=command) is not None

    def test_does_nothing_with_the_gate_off(
        self,
        hook: RunHook,
        monkeypatch: pytest.MonkeyPatch,
        isolated_config_dir: Path,
    ) -> None:
        monkeypatch.delenv("CLINE_HOOKS_FRONTEND")
        assert hook("PreShell", command="git commit -m x") is None
        ran(hook, "just")
        assert not (isolated_config_dir / "receipts.json").exists()

    def test_an_overlay_gate_wins_over_the_built_in_gate(
        self,
        hook: RunHook,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        gates = tmp_path / "overlay/shared/test-gates.json"
        gates.parent.mkdir(parents=True)
        gates.write_text(
            json.dumps({"gates": [{"all": ["a.txt"], "command": "make check"}]}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "llm_prompts.install._discover_overlay_paths",
            lambda quiet: [tmp_path / "overlay"],
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "make check" in (blocked.block or "")

    @pytest.mark.parametrize(
        "run",
        [
            "wrap build --jobs 4 --flag -- tool release > /tmp/out.log 2>&1",
            "cd . && timeout 600 tool test",
            "timeout -k 5 --signal=INT 600 wrap build --jobs 4 --flag -- tool release",
        ],
    )
    def test_a_run_matching_the_gate_pattern_counts(
        self,
        hook: RunHook,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        run: str,
    ) -> None:
        (repo / "justfile").unlink()
        (repo / "marker").write_text("", encoding="utf-8")
        (repo / "package.json").write_text(
            '{"scripts": {"test": "jest"}}', encoding="utf-8"
        )
        gates = tmp_path / "overlay/shared/test-gates.json"
        gates.parent.mkdir(parents=True)
        pattern = [
            r"wrap build( --flag| --jobs \d+)* -- tool (release|test)",
            "tool test",
        ]
        gates.write_text(
            json.dumps({"gates": [{"all": ["marker"], "pattern": pattern}]}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "llm_prompts.install._discover_overlay_paths",
            lambda quiet: [tmp_path / "overlay"],
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None
        assert all(regex in (blocked.block or "") for regex in pattern)

        ran(hook, "npm test")
        ran(hook, "wrap build -- tool release | cat")
        ran(hook, "wrap build -- tool release && touch a.txt")
        ran(hook, "wrap build --other -- tool release")
        ran(hook, "wrap build '--flag -- tool' release")
        assert hook("PreShell", command="git commit -m x") is not None
        ran(hook, run)
        assert hook("PreShell", command="git commit -m x") is None

    @pytest.mark.parametrize(
        ("pattern", "run"),
        [
            ("uv run pytest", "uv run --locked pytest"),
            ("uv run --frozen pytest( .*)?", "uv run --frozen pytest"),
        ],
    )
    def test_a_uv_run_matching_the_gate_pattern_with_or_without_its_options_counts(
        self,
        hook: RunHook,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        pattern: str,
        run: str,
    ) -> None:
        (repo / "justfile").unlink()
        (repo / "marker").write_text("", encoding="utf-8")
        gates = tmp_path / "overlay/shared/test-gates.json"
        gates.parent.mkdir(parents=True)
        gates.write_text(
            json.dumps({"gates": [{"all": ["marker"], "pattern": pattern}]}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "llm_prompts.install._discover_overlay_paths",
            lambda quiet: [tmp_path / "overlay"],
        )
        assert hook("PreShell", command="git commit -m x") is not None
        ran(hook, run)
        assert hook("PreShell", command="git commit -m x") is None

    def test_a_gate_with_a_bad_pattern_blocks_with_its_file(
        self, hook: RunHook, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gates = tmp_path / "overlay/shared/test-gates.json"
        gates.parent.mkdir(parents=True)
        gates.write_text(
            json.dumps({"gates": [{"all": ["a.txt"], "pattern": "tool ("}]}),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "llm_prompts.install._discover_overlay_paths",
            lambda quiet: [tmp_path / "overlay"],
        )
        ran(hook, "tool test")
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None
        assert str(gates) in (blocked.block or "")
        assert "`tool (`" in (blocked.block or "")

    def test_a_gate_without_a_command_or_pattern_is_skipped(
        self, hook: RunHook, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gates = tmp_path / "overlay/shared/test-gates.json"
        gates.parent.mkdir(parents=True)
        gates.write_text(json.dumps({"gates": [{"all": ["a.txt"]}]}), encoding="utf-8")
        monkeypatch.setattr(
            "llm_prompts.install._discover_overlay_paths",
            lambda quiet: [tmp_path / "overlay"],
        )
        blocked = hook("PreShell", command="git commit -m x")
        assert blocked is not None and "`just`" in (blocked.block or "")


def _record(args: tuple[Path, int]) -> None:
    path, index = args
    ReceiptStore(path).record(Path(f"/repo{index}"), str(index))


@pytest.mark.real_io
def test_receipts_from_parallel_sessions_are_all_kept(tmp_path: Path) -> None:
    path = tmp_path / "receipts.json"
    with multiprocessing.get_context("spawn").Pool(16) as pool:
        pool.map(_record, [(path, index) for index in range(64)])
    assert all(ReceiptStore(path).fresh(Path(f"/repo{i}"), str(i)) for i in range(64))


def _add_line(args: tuple[Path, int]) -> None:
    path, index = args
    ReceiptStore(path).update(
        Path("/repo"), "lines", lambda old: f"{old or ''}{index}\n"
    )


@pytest.mark.real_io
def test_updates_from_parallel_sessions_are_all_kept(tmp_path: Path) -> None:
    path = tmp_path / "receipts.json"
    with multiprocessing.get_context("spawn").Pool(16) as pool:
        pool.map(_add_line, [(path, index) for index in range(64)])
    lines = (ReceiptStore(path).stored(Path("/repo"), "lines") or "").split()
    assert sorted(map(int, lines)) == list(range(64))


@pytest.mark.real_io
def test_a_failed_file_listing_never_matches_a_receipt(tmp_path: Path) -> None:
    assert tree_fingerprint(tmp_path) != tree_fingerprint(tmp_path)


@pytest.mark.real_io
class TestPrimaryCheckoutGuard:
    @pytest.fixture
    def primary(self, repo: Path, monkeypatch: pytest.MonkeyPatch) -> RunHook:
        """Return a hook runner for the primary checkout guard, with no frontend set."""
        monkeypatch.delenv("CLINE_HOOKS_FRONTEND", raising=False)

        def run(command: str, root: Path = repo) -> HookResult | None:
            return PrimaryCheckoutGuard().on_hook(
                "PreShell", logger=LOGGER, workspace_roots=[str(root)], command=command
            )

        return run

    def test_blocks_changes_to_the_primary_checkout(self, primary: RunHook) -> None:
        blocked = primary("git commit -m x")
        assert blocked is not None and "worktree" in (blocked.block or "")

    def test_allows_reads_fast_forwards_and_worktree_commands(
        self, primary: RunHook
    ) -> None:
        for command in [
            "git status",
            "git merge --ff-only b",
            "git pull --ff-only",
            "git worktree add ../w",
            "git branch -d b",
            "git stash list",
            "just",
        ]:
            assert primary(command) is None, command

    def test_allows_reapplying_what_an_update_set_aside(
        self, primary: RunHook, repo: Path
    ) -> None:
        (repo / "a.txt").write_text("a\n")
        identity = ["-c", "user.name=t", "-c", "user.email=t@t"]
        for args in (
            ["add", "a.txt"],
            [*identity, "commit", "-qm", "base"],
            ["branch", "llm-prompts/conflict-0123"],
        ):
            subprocess.run(["git", "-C", str(repo), *args], check=True)
        (repo / "a.txt").write_text("edited\n")
        subprocess.run(
            ["git", "-C", str(repo), *identity, "stash", "push", "-qm", KEPT_STASH],
            check=True,
        )

        for line in saved_conflicts(repo):
            assert primary(line.partition("reapply them with: ")[2]) is None
        assert primary("git stash apply stash@{0}") is None
        for step in ("--continue", "--skip", "--abort"):
            assert primary(f"git rebase {step}") is None
        assert primary("git reset --hard llm-prompts/conflict-0123") is not None
        assert primary("git rebase main other") is not None

    def test_blocks_the_reapply_command_with_nothing_set_aside(
        self, primary: RunHook
    ) -> None:
        assert primary("git rebase main llm-prompts/conflict-0123") is not None
        assert primary("git rebase --continue") is not None

    def test_blocks_gh_pr_create_and_stash_pop(self, primary: RunHook) -> None:
        assert primary("gh pr create --draft") is not None
        assert primary("git stash pop") is not None

    def test_allows_help_calls(self, primary: RunHook) -> None:
        for command in ["gh pr create --help", "gh pr create -h", "git commit --help"]:
            assert primary(command) is None, command

    def test_blocks_a_help_flag_used_as_an_option_value(self, primary: RunHook) -> None:
        for command in [
            "gh pr create --title -h",
            "git commit -m -h",
            "gh pr create --body --help",
        ]:
            assert primary(command) is not None, command

    def test_blocks_a_forced_branch_move_but_not_a_branch_delete(
        self, primary: RunHook
    ) -> None:
        assert primary("git branch -f main HEAD~1") is not None
        assert primary("git branch --force main HEAD~1") is not None
        assert primary("git branch -fM old new") is not None
        assert primary("git branch -d done") is None

    def test_the_exact_same_command_again_proceeds_once(self, primary: RunHook) -> None:
        assert primary("git reset --hard") is not None
        assert primary("git commit -m y") is not None
        assert primary("git commit -m y") is None
        assert primary("git commit -m y") is not None

    def test_allows_everything_in_a_linked_worktree(
        self, primary: RunHook, repo: Path, tmp_path: Path
    ) -> None:
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(
            [*git, "commit", "-q", "--allow-empty", "-m", "init"], check=True
        )
        subprocess.run(
            [*git, "worktree", "add", "-q", "-b", "w", str(tmp_path / "w")], check=True
        )
        assert primary("git commit -m x", tmp_path / "w") is None
        assert primary(f"cd {tmp_path / 'w'} && git rebase main") is None

    def test_blocks_a_git_dash_c_call_into_the_primary_checkout(
        self,
        primary: RunHook,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run(
            [*git, "commit", "-q", "--allow-empty", "-m", "init"], check=True
        )
        subprocess.run(
            [*git, "worktree", "add", "-q", "-b", "w", str(tmp_path / "w")], check=True
        )
        assert primary(f"git -C {repo} commit -m x", tmp_path / "w") is not None
        assert primary(f"git -C{repo} commit -m x", tmp_path / "w") is not None
        assert (
            primary(f"git -C {repo.parent} -C {repo.name} commit -m x", tmp_path / "w")
            is not None
        )
        assert primary(f"git -C {repo} log -C", tmp_path / "w") is None
        monkeypatch.setenv("PRIMARY_REPO", str(repo))
        assert primary("git -C $PRIMARY_REPO commit -m y", tmp_path / "w") is not None
        monkeypatch.setenv("HOME", str(repo.parent))
        assert primary(f"git -C ~/{repo.name} commit -m z", tmp_path / "w") is not None
        assert (
            primary(f"git --work-tree={repo} commit -m w", tmp_path / "w") is not None
        )
        assert (
            primary(f"git --git-dir {repo}/.git commit -m v", tmp_path / "w")
            is not None
        )


@pytest.mark.real_io
def test_import_skips_the_shell_parser() -> None:
    check = (
        "import sys, llm_prompts.guards.commit_guard; "
        "print(sorted({'bashlex', 'jinja2'} & set(sys.modules)))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", check], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]"


@pytest.mark.real_io
def test_import_skips_the_sync_module() -> None:
    check = (
        "import sys, llm_prompts.guards.commit_guard; "
        "print('llm_prompts.main_sync' in sys.modules)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", check], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "False"
