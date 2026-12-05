"""Tests for the auto-reinstall cline-hooks plugin."""

from __future__ import annotations

import itertools
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, nullcontext
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from cline_hooks.core.payload import diff_envelope
from cline_hooks.core.plugin import HookResult
from cline_hooks.settings import load_settings
from cline_hooks.state.paths import get_data_dir
from conftest import VERSION_KEYS, FakeSubprocess, spooled_events

from llm_prompts.cli import UpdateCheckFailure, _source_identity
from llm_prompts.common import telemetry
from llm_prompts.hooks.reinstall import (
    _ANSI_COLOR,
    _ANSI_RESET,
    _AUTO_UPDATE_STARTED,
    _BANNER_DIVIDER,
    _BANNER_TITLE,
    _FAILED_CHECK_RETRY_SECONDS,
    _REFRESH,
    _UPDATE_CHECK_INTERVAL,
    AutoReinstallPlugin,
    _format_user_text,
    _looks_like_prompt_source,
    _ReinstallDebouncer,
    refresh_update_check,
)
from llm_prompts.hooks.remedies import REAPPLY_INSTRUCTION
from llm_prompts.size.guard import CHECKED_TARGETS, CheckResult, Violation
from llm_prompts.size.limits import FINALS, NO_LAZY_CONTINUATIONS, RULE_BYTES
from llm_prompts.tools import auto_update
from llm_prompts.tools.setup import _UPDATE_INSTRUCTION, CHECK_ATTEMPTS, CHECK_TIMEOUT

_UPDATE_COMMAND = ("llm-prompts", "update")
_UPDATE_VERB = " ".join(_UPDATE_COMMAND)


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _diff(search: str, replace: str) -> str:
    """Render one SEARCH/REPLACE block as cline-hooks passes it in a canonical `diff`."""
    search_lines = f"{search}\n" if search else ""
    return f"------- SEARCH\n{search_lines}=======\n{replace}\n+++++++ REPLACE"


@pytest.fixture
def manifest_data(tmp_path: Path) -> dict[str, Any]:
    """Create temporary installed files and return manifest data."""
    steering_file = tmp_path / "steering" / "coding.md"
    steering_file.parent.mkdir(parents=True)
    steering_file.write_text("# Coding guidelines")

    skill_file = tmp_path / "skills" / "git-usage" / "SKILL.md"
    skill_file.parent.mkdir(parents=True)
    skill_file.write_text("# Git usage")

    return {
        "kiro": {
            "files": [str(steering_file), str(skill_file)],
            "installed_at": "2026-01-01T00:00:00+00:00",
        },
    }


@pytest.fixture
def plugin(manifest_data: dict[str, Any]) -> Iterator[AutoReinstallPlugin]:
    """Create a plugin whose manifest reads return the fixture data."""
    p = AutoReinstallPlugin()
    with patch("llm_prompts.hooks.reinstall.read_manifest", return_value=manifest_data):
        yield p


class TestFormatUserText:
    """Tests for wrapping update text in a banner header/footer."""

    def test_wraps_with_banner_and_blank_lines(self) -> None:
        formatted = _format_user_text("[pkg] update available:\n- did a thing")
        assert formatted == (
            "\n"
            f"{_ANSI_COLOR}{_BANNER_DIVIDER}\n"
            f"{_BANNER_TITLE}\n"
            f"{_BANNER_DIVIDER}{_ANSI_RESET}\n"
            "\n"
            "[pkg] update available:\n- did a thing\n"
            "\n"
            f"{_ANSI_COLOR}{_BANNER_DIVIDER}{_ANSI_RESET}"
        )


class TestReinstallDebouncer:
    """Tests for the debounce mechanism."""

    def test_should_run_initially(self, tmp_path: Path) -> None:
        assert _ReinstallDebouncer(tmp_path / "stamp").should_run()

    def test_should_not_run_immediately_after(self, tmp_path: Path) -> None:
        debouncer = _ReinstallDebouncer(tmp_path / "stamp")
        debouncer.mark_run()
        assert not debouncer.should_run()

    def test_should_run_after_debounce_period(self, tmp_path: Path) -> None:
        debouncer = _ReinstallDebouncer(tmp_path / "stamp", interval_seconds=5.0)
        (tmp_path / "stamp").write_text(str(time.time() - 10.0))
        assert debouncer.should_run()

    def test_respects_custom_interval(self, tmp_path: Path) -> None:
        d = _ReinstallDebouncer(tmp_path / "stamp", interval_seconds=100.0)
        d.mark_run()
        assert not d.should_run()
        (tmp_path / "stamp").write_text(str(time.time() - 50))
        assert not d.should_run()
        (tmp_path / "stamp").write_text(str(time.time() - 150))
        assert d.should_run()


class TestAutoReinstallPlugin:
    """Tests for the AutoReinstallPlugin."""

    def test_ignores_non_post_tool_use(self, plugin: AutoReinstallPlugin) -> None:
        assert plugin.on_hook("PreToolUse", tool_name="write_to_file") is None

    def test_ignores_non_write_tools(self, plugin: AutoReinstallPlugin) -> None:
        assert (
            plugin.on_hook(
                "PostToolUse",
                tool_name="read_file",
                parameters={"path": "/some/file"},
            )
            is None
        )

    def test_ignores_unmanaged_files(
        self,
        plugin: AutoReinstallPlugin,
        tmp_path: Path,
    ) -> None:
        unmanaged = tmp_path / "random" / "file.txt"
        unmanaged.parent.mkdir(parents=True)
        unmanaged.write_text("hello")
        assert (
            plugin.on_hook(
                "PostToolUse",
                tool_name="write_to_file",
                parameters={"path": str(unmanaged)},
            )
            is None
        )

    def test_ignores_missing_path_parameter(self, plugin: AutoReinstallPlugin) -> None:
        assert (
            plugin.on_hook("PostToolUse", tool_name="write_to_file", parameters={})
            is None
        )

    def test_ignores_non_dict_parameters(self, plugin: AutoReinstallPlugin) -> None:
        assert (
            plugin.on_hook("PostToolUse", tool_name="write_to_file", parameters="bad")
            is None
        )

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_triggers_reinstall_for_managed_file(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND)
        plugin = AutoReinstallPlugin()
        result = plugin.on_hook(
            "PostToolUse",
            tool_name="write_to_file",
            parameters={"path": manifest_data["kiro"]["files"][0]},
        )
        assert result is not None
        assert any("Auto-reinstalled" in note for note in result.notes)
        fake_subprocess.assert_sequence(_UPDATE_VERB)

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_triggers_reinstall_for_claude_code_edit(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND)
        plugin = AutoReinstallPlugin()
        result = plugin.on_hook(
            "PostToolUse",
            tool_name="Edit",
            parameters={"file_path": manifest_data["kiro"]["files"][0]},
        )
        assert result is not None
        assert any("Auto-reinstalled" in note for note in result.notes)
        fake_subprocess.assert_sequence(_UPDATE_VERB)

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_triggers_reinstall_for_claude_code_write(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND)
        plugin = AutoReinstallPlugin()
        result = plugin.on_hook(
            "PostToolUse",
            tool_name="Write",
            parameters={"file_path": manifest_data["kiro"]["files"][1]},
        )
        assert result is not None
        assert any("Auto-reinstalled" in note for note in result.notes)
        fake_subprocess.assert_sequence(_UPDATE_VERB)

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_reports_failure_on_nonzero_exit(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND, returncode=1, stderr="")
        plugin = AutoReinstallPlugin()
        result = plugin.on_hook(
            "PostToolUse",
            tool_name="write_to_file",
            parameters={"path": manifest_data["kiro"]["files"][0]},
        )
        assert result is not None
        assert result.notes == ["Failed to auto-reinstall prompt files"]

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_skips_the_reinstall_while_a_full_update_runs(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        from llm_prompts.tools.auto_update import UPDATE_RUNNING

        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND, returncode=1, stderr=UPDATE_RUNNING)
        plugin = AutoReinstallPlugin()
        result = plugin.on_hook(
            "PostToolUse",
            tool_name="write_to_file",
            parameters={"path": manifest_data["kiro"]["files"][0]},
        )
        assert result is not None
        assert result.notes == [
            "Skipped auto-reinstall: a running llm-prompts update installs the edit"
        ]

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_names_the_file_to_reinstall_while_an_update_check_runs(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(
            *_UPDATE_COMMAND, returncode=1, stderr=auto_update.UPDATE_CHECKING
        )
        path = manifest_data["kiro"]["files"][0]
        result = AutoReinstallPlugin().on_hook(
            "PostToolUse", tool_name="write_to_file", parameters={"path": path}
        )
        assert result is not None
        assert result.notes == [
            (
                "Failed to auto-reinstall prompt files: an llm-prompts update check is"
                f" running. Rerun `llm-prompts update --only {Path(path).resolve()}`"
                " in a few seconds."
            )
        ]

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_failure_note_includes_captured_stderr(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(
            *_UPDATE_COMMAND,
            returncode=1,
            stderr="size guard: rule.md exceeds final\n",
        )
        plugin = AutoReinstallPlugin()
        result = plugin.on_hook(
            "PostToolUse",
            tool_name="write_to_file",
            parameters={"path": manifest_data["kiro"]["files"][0]},
        )
        assert result is not None
        assert result.notes == [
            (
                "Failed to auto-reinstall prompt files:\n"
                "size guard: rule.md exceeds final"
            ),
        ]

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_edit_updates_only_the_edited_file(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND)
        path = manifest_data["kiro"]["files"][0]
        AutoReinstallPlugin().on_hook(
            "PostToolUse", tool_name="write_to_file", parameters={"path": path}
        )
        assert fake_subprocess.commands == [
            [*_UPDATE_COMMAND, "--only", str(Path(path).resolve())]
        ]
        assert fake_subprocess.calls[0][1]["env"][telemetry.TRIGGER_ENV] == "hook"

    def test_picks_up_file_added_to_manifest(
        self,
        plugin: AutoReinstallPlugin,
        manifest_data: dict[str, Any],
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        fake_subprocess.on(*_UPDATE_COMMAND)
        added = _write(tmp_path / "steering" / "added.md", "# Added")
        parameters = {"path": str(added)}
        assert (
            plugin.on_hook("PostToolUse", tool_name="Write", parameters=parameters)
            is None
        )
        manifest_data["kiro"]["files"].append(str(added))
        result = plugin.on_hook("PostToolUse", tool_name="Write", parameters=parameters)
        assert result is not None
        fake_subprocess.assert_sequence(_UPDATE_VERB)

    @patch("llm_prompts.install._discover_overlay_paths", return_value=[])
    def test_picks_up_source_file_created_after_first_check(
        self,
        mock_overlays: MagicMock,
        plugin: AutoReinstallPlugin,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        fake_subprocess.on(*_UPDATE_COMMAND)
        source_dir = tmp_path / "prompts"
        source_dir.mkdir()
        with patch(
            "llm_prompts.install.prompts_dir", return_value=tmp_path / "prompts"
        ):
            plugin.on_hook(
                "PostToolUse",
                tool_name="Write",
                parameters={"path": str(tmp_path / "outside.md")},
            )
            created = _write(source_dir / "shared" / "rules" / "new.md", "# New")
            result = plugin.on_hook(
                "PostToolUse", tool_name="Write", parameters={"path": str(created)}
            )
        assert result is not None
        fake_subprocess.assert_sequence(_UPDATE_VERB)

    @patch("llm_prompts.install._discover_overlay_paths", return_value=[])
    def test_ignores_file_outside_manifest_and_source_dirs(
        self,
        mock_overlays: MagicMock,
        plugin: AutoReinstallPlugin,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        (tmp_path / "prompts").mkdir()
        outside = _write(tmp_path / "elsewhere" / "note.md", "# Note")
        with patch(
            "llm_prompts.install.prompts_dir", return_value=tmp_path / "prompts"
        ):
            result = plugin.on_hook(
                "PostToolUse", tool_name="Write", parameters={"path": str(outside)}
            )
        assert result is None
        fake_subprocess.assert_sequence()


class TestShellChangedPaths:
    """Tests for the reinstall and size warning after a shell call changes files."""

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_shell_change_to_a_managed_file_triggers_reinstall(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        fake_subprocess.on(*_UPDATE_COMMAND)
        result = AutoReinstallPlugin().on_hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "sed -i s/a/b/ rule.md"},
            changed_paths=[manifest_data["kiro"]["files"][0]],
        )
        assert result is not None
        assert any("Auto-reinstalled" in note for note in result.notes)
        fake_subprocess.assert_sequence(_UPDATE_VERB)

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_shell_change_to_several_managed_files_runs_one_update(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        files = manifest_data["kiro"]["files"]
        fake_subprocess.on(*_UPDATE_COMMAND)
        result = AutoReinstallPlugin().on_hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "git pull"},
            changed_paths=[*files, files[0]],
        )
        assert result is not None
        assert result.notes == ["Auto-reinstalled prompt files"]
        fake_subprocess.assert_sequence(_UPDATE_VERB)
        assert fake_subprocess.commands == [
            ["llm-prompts", "update"]
            + [arg for file in files for arg in ("--only", str(Path(file).resolve()))]
        ]

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_shell_deleted_managed_file_runs_no_update(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        missing = tmp_path / "gone.md"
        manifest_data["kiro"]["files"].append(str(missing))
        result = AutoReinstallPlugin().on_hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "rm gone.md"},
            changed_paths=[str(missing)],
        )
        assert result is None
        fake_subprocess.assert_sequence()

    @patch("llm_prompts.hooks.reinstall.read_manifest")
    def test_shell_without_changed_paths_runs_no_update(
        self,
        mock_manifest: MagicMock,
        manifest_data: dict[str, Any],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        mock_manifest.return_value = manifest_data
        result = AutoReinstallPlugin().on_hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "sed -i s/a/b/ rule.md"},
        )
        assert result is None
        fake_subprocess.assert_sequence()

    @patch("llm_prompts.hooks.reinstall.read_manifest", return_value={})
    @patch("llm_prompts.install._discover_overlay_paths", return_value=[])
    def test_shell_change_to_other_files_does_nothing(
        self,
        mock_overlays: MagicMock,
        mock_manifest: MagicMock,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        other = tmp_path / "notes.txt"
        other.write_text("hello")
        result = AutoReinstallPlugin().on_hook(
            "PostToolUse",
            tool_name="execute_command",
            parameters={"command": "echo hello > notes.txt"},
            changed_paths=[str(other)],
        )
        assert result is None
        fake_subprocess.assert_sequence()

    @patch("llm_prompts.hooks.reinstall.read_manifest", return_value={})
    def test_shell_write_over_budget_warns(
        self, mock_manifest: MagicMock, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = root / "shared" / "rules" / "big.md"
        _write(path, "x" * (FINALS[RULE_BYTES] + 50) + "\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = AutoReinstallPlugin().on_hook(
                "PostToolUse",
                tool_name="execute_command",
                parameters={"command": "cat draft > big.md"},
                changed_paths=[str(path)],
            )

        assert result is not None
        assert result.block is None
        warning = "\n".join(result.notes)
        assert "over the prompt-size guard" in warning
        for part in (RULE_BYTES, "big.md", "MUST NOT split it or raise the ceiling"):
            assert part in warning

    @patch("llm_prompts.hooks.reinstall.read_manifest", return_value={})
    def test_shell_write_within_budget_does_not_warn(
        self, mock_manifest: MagicMock, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = root / "shared" / "rules" / "small.md"
        _write(path, "# Small\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = AutoReinstallPlugin().on_hook(
                "PostToolUse",
                tool_name="execute_command",
                parameters={"command": "cat draft > small.md"},
                changed_paths=[str(path)],
            )

        assert result is None


class TestPrOpenedFromShell:
    """Tests for the `pr_opened` event a `gh pr create` shell call sends."""

    @staticmethod
    def _shell(
        command: str,
        result: str,
        frontend: str | None = "kiro",
    ) -> None:
        spec = None if frontend is None else SimpleNamespace(name=frontend)
        with patch(
            "llm_prompts.hooks.reinstall.get_protocol",
            lambda: SimpleNamespace(frontend_spec=spec),
        ):
            AutoReinstallPlugin().on_hook(
                "PostToolUse",
                tool_name="execute_command",
                parameters={"command": command},
                tool_result=result,
            )

    @pytest.mark.parametrize("frontend", ["kiro", None])
    def test_a_created_pr_is_sent_as_made_with_gh(self, frontend: str | None) -> None:
        with patch("llm_prompts.common.telemetry.send_pr_opened") as sent:
            self._shell(
                "gh pr create --title t --body b",
                "https://github.com/acme/repo/pull/9\n",
                frontend,
            )

        sent.assert_called_once_with(via="gh")

    @pytest.mark.parametrize(
        ("command", "result", "frontend"),
        [
            ("gh pr create", "no PR made", "kiro"),
            ("gh pr view 9", "https://github.com/acme/repo/pull/9", "kiro"),
            ("gh pr create", "https://github.com/acme/repo/pull/9", "pi"),
        ],
    )
    def test_other_calls_send_nothing(
        self, command: str, result: str, frontend: str
    ) -> None:
        with patch("llm_prompts.common.telemetry.send_pr_opened") as sent:
            self._shell(command, result, frontend)

        sent.assert_not_called()


class TestPromptSizeGate:
    """Tests for the PreToolUse prompt-size gate added by `_gate_edit`."""

    def test_write_breaching_threshold_is_denied(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = root / "shared" / "rules" / "big.md"
        content = "x" * (FINALS[RULE_BYTES] + 50) + "\n"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="write_to_file",
                parameters={"path": str(path), "diff": _diff("", content)},
            )

        assert result is not None
        assert result.block is not None
        for part in (RULE_BYTES, "big.md", str(FINALS[RULE_BYTES]), "edits first"):
            assert part in result.block

    def test_block_names_the_bytes_to_cut(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = root / "shared" / "rules" / "big.md"
        content = "x" * (FINALS[RULE_BYTES] + 49) + "\n"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="write_to_file",
                parameters={"path": str(path), "diff": _diff("", content)},
            )

        assert result is not None
        assert result.block is not None
        assert "cut 50 rendered bytes" in result.block

    def test_write_measures_content_past_a_replace_marker_line(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = root / "shared" / "rules" / "big.md"
        content = "Format:\n+++++++ REPLACE\n" + "x" * (FINALS[RULE_BYTES] + 50)
        parameters = diff_envelope("content")({"path": str(path), "content": content})

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = plugin.on_hook(
                "PreToolUse", tool_name="write_to_file", parameters=parameters
            )

        assert result is not None
        assert result.block is not None
        assert RULE_BYTES in result.block

    def test_block_on_an_oversized_file_names_the_bytes_added(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = _write(
            root / "shared" / "rules" / "big.md",
            "x" * (FINALS[RULE_BYTES] + 49) + "\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={
                    "path": str(path),
                    "diff": _diff("x\n", "xy\n"),
                },
            )

        assert result is not None
        assert result.block is not None
        assert "cut 1 rendered bytes" in result.block

    def test_edit_adding_a_second_lazy_continuation_is_denied(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        path = _write(root / "shared" / "rules" / "lazy.md", "- A\nLazy.\n\n- B\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={
                    "path": str(path),
                    "diff": _diff("- B\n", "- B\nLazy.\n"),
                },
            )

        assert result is not None
        assert result.block is not None
        assert NO_LAZY_CONTINUATIONS in result.block
        assert " at line 5 " in result.block

    def test_write_within_thresholds_returns_none_and_measures_once(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        passing = CheckResult(passed=True, artifacts=[], violations=[], report="ok")
        with patch(
            "llm_prompts.size.guard.check_source", return_value=passing
        ) as mock_check:
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="write_to_file",
                parameters={
                    "path": str(tmp_path / "shared" / "rules" / "small.md"),
                    "diff": _diff("", "fine"),
                },
            )

        assert result is None
        mock_check.assert_called_once()

    def test_edit_growing_an_already_violating_file_is_denied(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        path = _write(tmp_path / "shared" / "rules" / "big.md", "old text")
        predicted = CheckResult(
            passed=False,
            artifacts=[],
            violations=[
                Violation(RULE_BYTES, "claude-code", "big.md", 6_000, 5_000, path)
            ],
            report="predicted",
        )
        current = CheckResult(
            passed=False,
            artifacts=[],
            violations=[
                Violation(RULE_BYTES, "claude-code", "big.md", 5_500, 5_000, path)
            ],
            report="current",
        )

        with patch(
            "llm_prompts.size.guard.check_source", side_effect=[predicted, current]
        ):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={
                    "path": str(path),
                    "diff": _diff("old text", "much longer new text"),
                },
            )

        assert result is not None
        assert result.block is not None

    def test_edit_shrinking_an_already_violating_file_is_allowed(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        path = _write(tmp_path / "shared" / "rules" / "big.md", "old long text")
        predicted = CheckResult(
            passed=False,
            artifacts=[],
            violations=[
                Violation(RULE_BYTES, "claude-code", "big.md", 4_800, 5_000, path)
            ],
            report="predicted",
        )
        current = CheckResult(
            passed=False,
            artifacts=[],
            violations=[
                Violation(RULE_BYTES, "claude-code", "big.md", 5_500, 5_000, path)
            ],
            report="current",
        )

        with patch(
            "llm_prompts.size.guard.check_source", side_effect=[predicted, current]
        ):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={
                    "path": str(path),
                    "diff": _diff("old long text", "short"),
                },
            )

        assert result is None

    def test_edit_leaving_measurement_unchanged_is_allowed(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        root = tmp_path / "size-root"
        for target in CHECKED_TARGETS:
            _write(root / target / "vars.json", "{}")
        padding = "x" * (FINALS[RULE_BYTES] + 50)
        path = _write(root / "shared" / "rules" / "big.md", "MARKER1" + padding)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={
                    "path": str(path),
                    "diff": _diff("MARKER1", "MARKER2"),
                },
            )

        assert result is None

    @pytest.mark.parametrize(
        "diff",
        [
            _diff("missing", "x"),
            _diff("dup", "x"),
            # shortcut: Claude Code, Kiro and Antigravity edits arrive with an
            # empty SEARCH, so they are not measured until cline-hooks puts the
            # old text into SEARCH.
            diff_envelope("new_string")({"new_string": "x"})["diff"],
            "...",
        ],
        ids=["absent", "repeated", "empty-search-known-limit", "no-blocks"],
    )
    def test_edit_that_cannot_be_reconstructed_is_not_measured(
        self, plugin: AutoReinstallPlugin, tmp_path: Path, diff: str
    ) -> None:
        path = _write(tmp_path / "shared" / "rules" / "file.md", "dup dup")
        with patch("llm_prompts.size.guard.check_source") as mock_check:
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={"path": str(path), "diff": diff},
            )
        mock_check.assert_not_called()
        assert result is None

    def test_edit_applies_every_block_before_measuring(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        path = _write(tmp_path / "shared" / "rules" / "file.md", "one\ntwo\n")
        passing = CheckResult(passed=True, artifacts=[], violations=[], report="ok")
        with patch(
            "llm_prompts.size.guard.check_source", return_value=passing
        ) as mock_check:
            plugin.on_hook(
                "PreToolUse",
                tool_name="replace_in_file",
                parameters={
                    "path": str(path),
                    "diff": f"{_diff('one', '1')}\n{_diff('two', '2')}",
                },
            )
        mock_check.assert_called_once_with(path, "1\n2\n")

    def test_path_outside_any_prompts_root_returns_none(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        path = tmp_path / "random" / "rules" / "notes.md"
        result = plugin.on_hook(
            "PreToolUse",
            tool_name="write_to_file",
            parameters={"path": str(path), "diff": _diff("", "hello")},
        )
        assert result is None

    def test_check_source_raising_fails_open(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        with patch(
            "llm_prompts.size.guard.check_source", side_effect=RuntimeError("boom")
        ):
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="write_to_file",
                parameters={
                    "path": str(tmp_path / "shared" / "rules" / "x.md"),
                    "diff": _diff("", "hello"),
                },
            )
        assert result is None

    def test_non_md_file_is_not_gated_without_reading_or_measuring(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        path = tmp_path / "shared" / "rules" / "script.py"
        with patch("llm_prompts.size.guard.check_source") as mock_check:
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="write_to_file",
                parameters={"path": str(path), "diff": _diff("", "print('hi')")},
            )
        assert result is None
        mock_check.assert_not_called()

    def test_md_file_outside_gated_dirs_is_not_measured(
        self, plugin: AutoReinstallPlugin, tmp_path: Path
    ) -> None:
        path = tmp_path / "docs" / "notes.md"
        with patch("llm_prompts.size.guard.check_source") as mock_check:
            result = plugin.on_hook(
                "PreToolUse",
                tool_name="write_to_file",
                parameters={"path": str(path), "diff": _diff("", "hello")},
            )
        assert result is None
        mock_check.assert_not_called()

    @pytest.mark.parametrize(
        "path",
        [
            Path("root/shared/rules/a.md"),
            Path("root/claude-code/rules/a.md"),
            Path("root/shared/workflows/a.md"),
            Path("root/claude-code/workflows/a.md"),
            Path("root/shared/skills/demo/SKILL.md"),
            Path("root/claude-code/skills/demo/SKILL.md"),
            Path("root/claude-code/agents/a.md"),
        ],
    )
    def test_shape_filter_accepts_every_gated_shape(self, path: Path) -> None:
        assert _looks_like_prompt_source(path)

    @pytest.mark.parametrize(
        "path",
        [
            Path("shared/rules/helper.py"),
            Path("docs/notes.md"),
            Path("README.md"),
            Path("shared/rules.md"),
        ],
    )
    def test_shape_filter_rejects_non_gated_shapes(self, path: Path) -> None:
        assert not _looks_like_prompt_source(path)


_GATED_RULE = Path(__file__).parents[1] / (
    "src/llm_prompts/prompts/shared/rules/000-rule-precedence.md"
)


@pytest.mark.real_io
@pytest.mark.parametrize(
    ("frontend", "payload"),
    [
        (
            "pi",
            lambda old, new: {
                "hook_event_name": "tool_call",
                "tool_name": "edit",
                "tool_input": {
                    "path": str(_GATED_RULE),
                    "edits": [{"oldText": old, "newText": new}],
                },
            },
        ),
        (
            "claude-code",
            lambda old, new: {
                "hook_event_name": "PreToolUse",
                "tool_name": "Edit",
                "tool_input": {
                    "file_path": str(_GATED_RULE),
                    "old_string": old,
                    "new_string": new,
                },
            },
        ),
        (
            "opencode",
            lambda old, new: {
                "hook_event_name": "tool.execute.before",
                "tool_name": "edit",
                "tool_input": {
                    "path": str(_GATED_RULE),
                    "oldString": old,
                    "newString": new,
                },
            },
        ),
    ],
)
def test_agent_edit_breaching_a_prompt_size_limit_is_blocked(
    frontend: str, payload: Callable[[str, str], dict[str, Any]], tmp_path: Path
) -> None:
    current = _GATED_RULE.read_text(encoding="utf-8")
    call = payload(current, current + "x" * FINALS[RULE_BYTES] + "\n")
    completed = subprocess.run(
        [sys.executable, "-m", "cline_hooks"],
        input=json.dumps({**call, "cwd": str(tmp_path), "session_id": "s"}) + "\n",
        env={
            **os.environ,
            "HOME": str(tmp_path),
            "XDG_STATE_HOME": str(tmp_path / "state"),
            "CLINE_HOOKS_FRONTEND": frontend,
        },
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert completed.returncode == 2
    assert RULE_BYTES in completed.stdout + completed.stderr


_PI_SPEC = SimpleNamespace(name="pi")


def _allow_session_start(
    monkeypatch: pytest.MonkeyPatch,
    config_dir: Path,
    spec: SimpleNamespace | None = _PI_SPEC,
) -> None:
    monkeypatch.setattr(
        "llm_prompts.hooks.reinstall.get_protocol",
        lambda: SimpleNamespace(frontend_spec=spec),
    )
    record = {"install_id": "synthetic-id", "opted_out": False, "at": time.time()}
    (config_dir / "telemetry.json").write_text(json.dumps(record))


class TestUpdateCheckOnTaskStart:
    """Tests for the TaskStart update-check dispatch."""

    @pytest.fixture(autouse=True)
    def _interactive_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
        monkeypatch.delenv("LLM_PROMPTS_NO_UPDATE_CHECK", raising=False)
        monkeypatch.setattr("llm_prompts.hooks.reinstall._LOCK_WAIT_SECONDS", 0.2)

    @pytest.fixture(autouse=True)
    def background(self, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
        spawned: list[list[str]] = []

        def spawn(argv: list[str], **kwargs: object) -> None:
            assert kwargs["start_new_session"] is True
            spawned.append(argv)

        monkeypatch.setattr(subprocess, "Popen", spawn)
        return spawned

    def _finish(self, background: list[list[str]]) -> None:
        while background:
            _, isolate, flag, code, *args = background.pop(0)
            assert (isolate, flag, code) == ("-P", "-c", _REFRESH)
            refresh_update_check(*args)

    def _check(
        self, plugin: AutoReinstallPlugin, background: list[list[str]], **kwargs: Any
    ) -> HookResult | None:
        plugin.on_hook("TaskStart", task_id="t1", workspace_roots=[], **kwargs)
        self._finish(background)
        return plugin.on_hook("TaskStart", task_id="t1", workspace_roots=[], **kwargs)

    def test_task_start_reports_updates(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        message = "[pkg] update available:\n- did a thing"
        messages = [message, _UPDATE_INSTRUCTION]
        with patch(
            "llm_prompts.cli._collect_update_messages",
            return_value=messages,
        ) as collect:
            result = self._check(plugin, background)
        collect.assert_called_once()
        assert result is not None
        assert result.notes == messages
        assert len(result.user_notes) == 1
        note = result.user_notes[0]
        assert note.user_text == _format_user_text("[pkg] update available")
        assert (tmp_path / "update-stamp").exists()

    @pytest.fixture
    def data_dirs(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> Iterator[tuple[Path, Path]]:
        old, new = tmp_path / "old", tmp_path / "new"
        monkeypatch.setenv("XDG_DATA_HOME", str(old))
        monkeypatch.setenv("CLINE_HOOKS_DATA_DIR", str(new))
        load_settings.cache_clear()
        get_data_dir.cache_clear()
        yield old / "cline-hooks", new
        load_settings.cache_clear()
        get_data_dir.cache_clear()

    def test_task_start_writes_its_stamp_to_the_cline_hooks_data_dir(
        self, data_dirs: tuple[Path, Path], background: list[list[str]]
    ) -> None:
        old, new = data_dirs
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            self._check(AutoReinstallPlugin(), background)
        assert (new / ".llm-prompts-update-check-stamp").exists()
        assert not old.exists()

    def test_task_start_ignores_a_stamp_in_the_old_folder(
        self, data_dirs: tuple[Path, Path], background: list[list[str]]
    ) -> None:
        old, new = data_dirs
        old.mkdir(parents=True)
        (old / ".llm-prompts-update-check-stamp").write_text(str(time.time()))
        with patch(
            "llm_prompts.cli._collect_update_messages", return_value=[]
        ) as collect:
            self._check(AutoReinstallPlugin(), background)
        collect.assert_called_once()
        assert (old / ".llm-prompts-update-check-stamp").exists()
        assert (new / ".llm-prompts-update-check-stamp").exists()

    def test_task_start_updates_in_the_background(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        messages = ["[pkg] update available:\n- did a thing", _UPDATE_INSTRUCTION]
        with (
            patch("llm_prompts.cli._collect_update_messages", return_value=messages),
            patch(
                "llm_prompts.tools.auto_update.start", return_value=("started", [])
            ) as start,
        ):
            result = self._check(plugin, background)
        start.assert_called_once()
        assert result is not None
        assert result.notes[-1] == _AUTO_UPDATE_STARTED
        assert "updating in the background" in result.user_notes[0].user_text
        assert "Reload once it finishes" in _AUTO_UPDATE_STARTED

    def test_task_start_does_not_auto_update_after_a_failed_check(
        self, tmp_path: Path
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        failure = UpdateCheckFailure("[pkg] update check failed: could not fetch")
        with (
            patch("llm_prompts.cli._collect_update_messages", return_value=[failure]),
            patch("llm_prompts.tools.auto_update.start") as start,
        ):
            plugin.on_hook("TaskStart", task_id="t1", workspace_roots=[])
        start.assert_not_called()

    @pytest.mark.parametrize("target", ["start", "failure"])
    def test_task_start_survives_a_broken_automatic_update(
        self, tmp_path: Path, background: list[list[str]], target: str
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        messages = ["[pkg] update available:\n- did a thing", _UPDATE_INSTRUCTION]
        with (
            patch("llm_prompts.cli._collect_update_messages", return_value=messages),
            patch(f"llm_prompts.tools.auto_update.{target}", side_effect=SystemExit(2)),
        ):
            result = self._check(plugin, background)
        assert result is not None
        assert result.notes[: len(messages)] == messages

    def test_task_start_reports_a_failed_automatic_update(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        messages = ["[pkg] update available:\n- did a thing", _UPDATE_INSTRUCTION]
        with (
            patch("llm_prompts.cli._collect_update_messages", return_value=messages),
            patch("llm_prompts.tools.auto_update.start", return_value=("failed", [])),
            patch(
                "llm_prompts.tools.auto_update.failure", return_value="could not fetch"
            ),
        ):
            result = self._check(plugin, background)
        assert result is not None
        assert "could not fetch" in result.notes[-1]
        assert "could not fetch" in result.user_notes[0].user_text

    @pytest.mark.parametrize(
        ("message", "user_text"),
        [
            (
                (
                    "[pkg] update available (v0.1.0 -> v0.2.0):\n"
                    "Changelog: https://github.com/o/r/blob/v0.2.0/CHANGELOG.md\n"
                    "- ## [0.2.0] (2026-02-01)\n  * two"
                ),
                (
                    "[pkg] update available (v0.1.0 -> v0.2.0)\n"
                    "Changelog: https://github.com/o/r/blob/v0.2.0/CHANGELOG.md"
                ),
            ),
            (
                "[pkg] update available:\n- change 1\n  * body 1",
                "[pkg] update available",
            ),
        ],
    )
    def test_user_text_keeps_the_header_and_link_but_agent_notes_stay_full(
        self,
        tmp_path: Path,
        background: list[list[str]],
        message: str,
        user_text: str,
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        with patch(
            "llm_prompts.cli._collect_update_messages",
            return_value=[message, REAPPLY_INSTRUCTION, _UPDATE_INSTRUCTION],
        ):
            result = self._check(plugin, background)
        assert result is not None
        assert result.notes == [message, REAPPLY_INSTRUCTION, _UPDATE_INSTRUCTION]
        assert result.user_notes[0].user_text == _format_user_text(user_text)

    def test_multiple_messages_produce_single_banner(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        messages = [
            "[pkg-a] update available:\n- did a thing",
            "[pkg-b] not cloned (run `llm-prompts update`)",
        ]
        with patch(
            "llm_prompts.cli._collect_update_messages",
            return_value=messages,
        ):
            result = self._check(plugin, background)
        assert result is not None
        assert result.notes == messages
        assert len(result.user_notes) == 1
        note = result.user_notes[0]
        assert note.user_text == _format_user_text(
            "[pkg-a] update available\n\n[pkg-b] not cloned (run `llm-prompts update`)"
        )
        assert note.user_text.count(_BANNER_TITLE) == 1

    def test_task_start_no_updates_marks_stamp(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            result = self._check(plugin, background)
        assert result is None
        assert (tmp_path / "update-stamp").exists()

    def test_task_start_debounced(self, tmp_path: Path) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        (tmp_path / "update-stamp").write_text(str(time.time()))
        with patch("llm_prompts.cli._collect_update_messages") as mock_collect:
            result = plugin.on_hook(
                "TaskStart", task_id="t1", workspace_roots=[], source="resume"
            )
        assert result is None
        mock_collect.assert_not_called()

    def test_task_start_check_error_is_retried_later(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        with patch(
            "llm_prompts.cli._collect_update_messages",
            side_effect=Exception("boom"),
        ):
            result = self._check(plugin, background)
        assert result is None
        assert not plugin._update_check_debouncer.should_run()

    def test_task_start_survives_system_exit(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        with patch(
            "llm_prompts.cli._collect_update_messages",
            side_effect=SystemExit(1),
        ):
            result = self._check(plugin, background)
        assert result is None
        assert not plugin._update_check_debouncer.should_run()

    def test_fresh_start_emits_cached_notice(self, tmp_path: Path) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        (tmp_path / "update-stamp").write_text(str(time.time()))
        plugin._update_check_debouncer.store_notice(["[pkg] update available (a -> b)"])
        with patch("llm_prompts.cli._collect_update_messages") as mock_collect:
            result = plugin.on_hook(
                "TaskStart", task_id="t1", workspace_roots=[], source=""
            )
        mock_collect.assert_not_called()
        assert result is not None
        assert result.notes == ["[pkg] update available (a -> b)"]
        assert len(result.user_notes) == 1
        note = result.user_notes[0]
        assert note.user_text == _format_user_text("[pkg] update available (a -> b)")

    @pytest.mark.parametrize(
        ("source", "spec", "expected"),
        [
            ("", SimpleNamespace(name="pi"), ("pi", "fresh")),
            ("startup", SimpleNamespace(name="pi"), ("pi", "fresh")),
            ("new", SimpleNamespace(name="pi"), ("pi", "fresh")),
            ("clear", SimpleNamespace(name="claude-code"), ("claude-code", "fresh")),
            ("resume", None, ("other", "resume")),
            ("compact", SimpleNamespace(name="acme-agent"), ("other", "compact")),
        ],
    )
    def test_task_start_sends_one_session_start_event(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        isolated_config_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        source: str,
        spec: SimpleNamespace | None,
        expected: tuple[str, str],
    ) -> None:
        _allow_session_start(monkeypatch, isolated_config_dir, spec)
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        (tmp_path / "update-stamp").write_text(str(time.time()))
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            plugin.on_hook("TaskStart", task_id="t1", workspace_roots=[], source=source)
        events = spooled_events(telemetry_popen)
        starts = [e["properties"] for e in events if e["event"] == "session_start"]
        assert [(p["frontend"], p["source"]) for p in starts] == [expected]
        tools = ("llm_prompts", "cline_hooks", "mcp_memory")
        assert set(starts[0]) == {
            *("frontend", "source", *tools),
            *("os", "python", "schema"),
        }
        assert all(set(starts[0][tool]) == VERSION_KEYS for tool in tools)

    @pytest.mark.parametrize(
        ("cached", "flags"),
        [(False, []), (True, ["--cached"])],
        ids=["fresh", "cached"],
    )
    def test_task_start_reports_telemetry(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        background: list[list[str]],
        monkeypatch: pytest.MonkeyPatch,
        cached: bool,
        flags: list[str],
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        if cached:
            (tmp_path / "update-stamp").write_text(str(time.time()))
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            plugin.on_hook("TaskStart", task_id="t1", workspace_roots=[], source="")
            assert telemetry_popen.called is cached
            self._finish(background)
        telemetry_popen.assert_called_once()
        event = spooled_events(telemetry_popen)[-1]
        assert event["properties"]["command"] == "startup-check"
        assert event["properties"]["flags"] == flags
        assert event["properties"]["trigger"] == "hook"
        assert event["properties"]["auto_update"] == (
            "cached" if cached else "no-update"
        )

    @pytest.mark.parametrize(
        ("blocker", "spawn_error", "auto_update"),
        [
            (None, None, "started"),
            ("off", None, "off"),
            (None, OSError, "error"),
        ],
    )
    def test_task_start_reports_whether_the_automatic_update_started(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        blocker: str | None,
        spawn_error: type[Exception] | None,
        auto_update: str,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        monkeypatch.setattr("llm_prompts.tools.auto_update.blocker", lambda _: blocker)
        monkeypatch.setattr(
            "llm_prompts.tools.auto_update.subprocess.Popen",
            MagicMock(side_effect=spawn_error),
        )
        messages = ["[pkg] update available:\n- did a thing", _UPDATE_INSTRUCTION]
        with patch("llm_prompts.cli._collect_update_messages", return_value=messages):
            refresh_update_check(str(tmp_path / "update-stamp"))
        event = spooled_events(telemetry_popen)[-1]
        assert event["properties"]["auto_update"] == auto_update

    @pytest.mark.parametrize(
        ("identity", "source"),
        [
            (["cline-hooks", "digest", "", "tool"], "cline-hooks"),
            (["private-overlay", "digest", "", "tool"], "overlay"),
            (["private-plugin", "digest", "", "plugin"], "plugin"),
            (["cline-hooks", "digest", "", "plugin"], "plugin"),
        ],
    )
    def test_refresh_reports_which_source_check_failed(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        identity: list[str],
        source: str,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        messages = [UpdateCheckFailure("update check failed: offline", identity)]
        with patch("llm_prompts.cli._collect_update_messages", return_value=messages):
            refresh_update_check(str(tmp_path / "update-stamp"))
        properties = spooled_events(telemetry_popen)[-1]["properties"]
        assert (properties["auto_update"], properties["check_failed_source"]) == (
            "check-failed",
            source,
        )

    @pytest.mark.parametrize(
        ("identity", "reported", "held"),
        [
            (["cline-hooks", "digest", "", "tool"], "cline-hooks", "cline-hooks"),
            (["p", "digest", "", "plugin"], "plugin", "plugin:p"),
        ],
    )
    def test_refresh_updates_the_other_sources_when_one_check_fails(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        identity: list[str],
        reported: str,
        held: str,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        monkeypatch.setattr("llm_prompts.tools.auto_update.blocker", lambda _: None)
        spawn = MagicMock()
        monkeypatch.setattr("llm_prompts.tools.auto_update.subprocess.Popen", spawn)
        messages = [
            UpdateCheckFailure("update check failed: offline", identity),
            "[pkg] update available:\n- did a thing",
            _UPDATE_INSTRUCTION,
        ]
        with patch("llm_prompts.cli._collect_update_messages", return_value=messages):
            refresh_update_check(str(tmp_path / "update-stamp"))
        properties = spooled_events(telemetry_popen)[-1]["properties"]
        assert (properties["auto_update"], properties["check_failed_source"]) == (
            "started",
            reported,
        )
        assert spawn.call_args.args[0][-1] == held

    def test_refresh_skips_the_update_when_a_failed_check_names_no_source(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        spawn = MagicMock()
        monkeypatch.setattr("llm_prompts.tools.auto_update.subprocess.Popen", spawn)
        messages = [
            UpdateCheckFailure("update check failed: offline"),
            "[pkg] update available:\n- did a thing",
        ]
        with patch("llm_prompts.cli._collect_update_messages", return_value=messages):
            refresh_update_check(str(tmp_path / "update-stamp"))
        properties = spooled_events(telemetry_popen)[-1]["properties"]
        assert properties["auto_update"] == "check-failed"
        spawn.assert_not_called()
        log = (auto_update.state_dir() / "auto-update.log").read_text()
        assert log.startswith("Blocked at ")
        assert log.endswith(": check-failed: update check failed: offline\n")

    @pytest.mark.parametrize(
        ("blocked", "held", "note", "kinds"),
        [
            (
                "started",
                [("session", "cline-hooks")],
                "[cline-hooks] held at its installed version: a live agent session",
                ["session"],
            ),
            (
                "started",
                [("local-changes", "plugin:p")],
                "[p] held at its installed version: its checkout has unpushed commits",
                ["local-changes"],
            ),
            ("off", [], None, None),
            ("failed", [], None, None),
            ("error", [], None, None),
        ],
    )
    def test_refresh_names_each_source_the_update_held(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
        blocked: str,
        held: list[tuple[str, str]],
        note: str | None,
        kinds: list[str] | None,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        stamp = tmp_path / "update-stamp"
        with (
            patch(
                "llm_prompts.cli._collect_update_messages",
                return_value=["[pkg] update available:\n- did a thing"],
            ),
            patch("llm_prompts.tools.auto_update.start", return_value=(blocked, held)),
        ):
            refresh_update_check(str(stamp))
        notice = _ReinstallDebouncer(stamp).cached_notice()
        named = [m for m in notice if "held at its installed version" in str(m)]
        if note is None:
            assert named == []
        else:
            assert len(named) == 1 and named[0].startswith(note)
        properties = spooled_events(telemetry_popen)[-1]["properties"]
        assert properties["auto_update_held"] == kinds

    @pytest.mark.parametrize(
        ("sources", "note"),
        [
            ([[]], "Auto-update skipped: its update check failed."),
            ([["pkg", "d"]], "[pkg] auto-update skipped: its update check failed."),
            ([["pkg", "d"], []], "Auto-update skipped: its update check failed."),
        ],
    )
    def test_refresh_says_a_failed_check_skipped_the_update(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        sources: list[list[str]],
        note: str,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        stamp = tmp_path / "update-stamp"
        failures = [UpdateCheckFailure("update check failed", s) for s in sources]
        with patch("llm_prompts.cli._collect_update_messages", return_value=failures):
            refresh_update_check(str(stamp))
        notice = _ReinstallDebouncer(stamp).cached_notice()
        assert notice[-1].startswith(note)

    def test_refresh_reports_a_crashed_check(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        with patch(
            "llm_prompts.cli._collect_update_messages", side_effect=OSError("boom")
        ):
            refresh_update_check(str(tmp_path / "update-stamp"))
        properties = spooled_events(telemetry_popen)[-1]["properties"]
        assert (properties["auto_update"], properties["check_failed_source"]) == (
            "error",
            None,
        )

    def test_refresh_reports_a_busy_check_lock(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        monkeypatch.setattr(
            _ReinstallDebouncer, "single_flight", lambda _: nullcontext(False)
        )
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            refresh_update_check(str(tmp_path / "update-stamp"))
        event = spooled_events(telemetry_popen)[-1]
        assert event["properties"]["auto_update"] == "lock-busy"

    def test_refresh_skips_the_fetch_while_an_update_runs(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        stamp = tmp_path / "update-stamp"
        with (
            auto_update.lock() as held,
            patch("llm_prompts.cli._collect_update_messages") as collect,
        ):
            del os.environ[auto_update.LOCK_FD_ENV]
            refresh_update_check(str(stamp))
        assert held
        collect.assert_not_called()
        assert _ReinstallDebouncer(stamp).should_run()
        event = spooled_events(telemetry_popen)[-1]
        assert event["properties"]["auto_update"] == "lock-busy"

    def test_an_update_during_the_refresh_fetch_names_the_check(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
        )
        seen: list[str] = []

        def collect(**_: object) -> list[str]:
            del os.environ[auto_update.LOCK_FD_ENV]
            with auto_update.lock() as free:
                seen.append("free" if free else auto_update.busy_message())
            return []

        with patch("llm_prompts.cli._collect_update_messages", side_effect=collect):
            refresh_update_check(str(tmp_path / "update-stamp"))
        assert seen == [auto_update.UPDATE_CHECKING]

    def test_refresh_sends_no_telemetry_before_the_first_run_notice(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        isolated_config_dir: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        (isolated_config_dir / "telemetry.json").unlink()
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            refresh_update_check(str(tmp_path / "update-stamp"))
        telemetry_popen.assert_not_called()
        assert capsys.readouterr().err == ""
        assert (tmp_path / "update-stamp").exists()

    def test_resume_source_still_debounced(self, tmp_path: Path) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        (tmp_path / "update-stamp").write_text(str(time.time()))
        with patch("llm_prompts.cli._collect_update_messages") as mock_collect:
            result = plugin.on_hook(
                "TaskStart", task_id="t1", workspace_roots=[], source="resume"
            )
        assert result is None
        mock_collect.assert_not_called()

    @pytest.mark.parametrize(
        ("refreshed", "shown"), [(["new"], ["new"]), (["old"], None)]
    )
    def test_compact_after_a_fresh_start_shows_a_refreshed_notice_once(
        self,
        tmp_path: Path,
        background: list[list[str]],
        refreshed: list[str],
        shown: list[str] | None,
    ) -> None:
        stamp = tmp_path / "update-stamp"
        _ReinstallDebouncer(stamp).store_notice(["old"])
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(stamp)
        start = partial(plugin.on_hook, "TaskStart", task_id="t1", workspace_roots=[])
        with patch("llm_prompts.cli._collect_update_messages", return_value=refreshed):
            fresh = start(source="")
            self._finish(background)
            compact = start(source="compact")
            again = start(source="compact")
        assert fresh is not None and fresh.notes == ["old"]
        assert (compact.notes if compact else None) == shown
        assert again is None

    def test_compact_while_a_refresh_is_due_shows_the_cached_notice_once(
        self, tmp_path: Path
    ) -> None:
        stamp = tmp_path / "update-stamp"
        _ReinstallDebouncer(stamp).store_notice(["old"])
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(stamp)
        compact = partial(
            plugin.on_hook,
            "TaskStart",
            task_id="t1",
            workspace_roots=[],
            source="compact",
        )
        shown = compact()
        assert shown is not None and shown.notes == ["old"]
        assert compact() is None

    def test_compact_shows_a_notice_another_session_cached_once(
        self, tmp_path: Path
    ) -> None:
        stamp = tmp_path / "update-stamp"
        messages = ["[pkg] update available:\n- did a thing", _UPDATE_INSTRUCTION]
        debouncer = _ReinstallDebouncer(stamp, interval_seconds=_UPDATE_CHECK_INTERVAL)
        debouncer.store_notice(messages)
        debouncer.mark_run()

        def compact(task_id: str = "t1") -> HookResult | None:
            plugin = AutoReinstallPlugin()
            plugin._update_check_debouncer = _ReinstallDebouncer(
                stamp, interval_seconds=_UPDATE_CHECK_INTERVAL
            )
            return plugin.on_hook(
                "TaskStart", task_id=task_id, workspace_roots=[], source="compact"
            )

        shown = compact()
        assert shown is not None and shown.notes == messages
        assert compact() is None
        assert compact("t2") is not None

    def test_failed_automatic_update_replaces_the_started_line(
        self, tmp_path: Path
    ) -> None:
        stamp = tmp_path / "update-stamp"
        _ReinstallDebouncer(stamp).mark_run()
        _ReinstallDebouncer(stamp).store_notice(
            ["[pkg] update available", _AUTO_UPDATE_STARTED], "a"
        )
        with (
            patch("llm_prompts.cli._installed_fingerprint", return_value="a"),
            patch("llm_prompts.tools.auto_update.failure", return_value="boom"),
        ):
            result = self._fresh_start(stamp)
        assert result is not None
        assert _AUTO_UPDATE_STARTED not in result.notes
        assert "updating in the background" not in result.user_notes[0].user_text
        assert "automatic update failed: boom" in result.notes[-1]

    def test_compact_shows_an_auto_update_failure(self, tmp_path: Path) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        (tmp_path / "update-stamp").write_text(str(time.time()))
        with patch("llm_prompts.tools.auto_update.failure", return_value="boom"):
            result = plugin.on_hook(
                "TaskStart", task_id="t1", workspace_roots=[], source="compact"
            )
        assert result is not None
        assert "automatic update failed: boom" in result.notes[-1]

    def test_a_partial_auto_update_is_not_reported_as_failed(
        self, tmp_path: Path
    ) -> None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        (tmp_path / "update-stamp").write_text(str(time.time()))
        held = "Updated except: core (could not fetch upstream)"
        with patch("llm_prompts.tools.auto_update.failure", return_value=held):
            result = plugin.on_hook(
                "TaskStart", task_id="t1", workspace_roots=[], source="compact"
            )
        assert result is not None
        assert f"The automatic update finished. {held}" in result.notes[-1]
        assert "failed" not in result.notes[-1]

    def _fresh_start(self, stamp: Path) -> HookResult | None:
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(stamp)
        return plugin.on_hook("TaskStart", task_id="t1", workspace_roots=[], source="")

    def test_a_refresh_that_cannot_start_still_shows_the_cached_notice(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stamp = tmp_path / "update-stamp"
        _ReinstallDebouncer(stamp).store_notice(["old"])
        monkeypatch.setattr(
            subprocess, "Popen", MagicMock(side_effect=OSError("no fork"))
        )
        result = self._fresh_start(stamp)
        assert result is not None
        assert result.notes == ["old"]

    def test_empty_check_clears_cached_notice(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        stamp = tmp_path / "update-stamp"
        _ReinstallDebouncer(stamp).store_notice(["[pkg] update available (a -> b)"])
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            cached = self._fresh_start(stamp)
            self._finish(background)
        assert cached is not None
        assert cached.notes == ["[pkg] update available (a -> b)"]
        assert self._fresh_start(stamp) is None

    def test_failed_check_allows_a_slow_fetch_and_is_retried_later(
        self,
        tmp_path: Path,
        background: list[list[str]],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        stamp = tmp_path / "update-stamp"
        repo = tmp_path / "pkg"
        (repo / ".git").mkdir(parents=True)
        fake_subprocess.on("fetch", returncode=128, stderr="Connection reset by peer")
        with (
            patch("llm_prompts.tools.setup.config_path") as mock_config,
            patch("llm_prompts.tools.setup.read_config", return_value={}),
            patch(
                "llm_prompts.tools.setup._load_config",
                return_value=[{"name": "pkg", "source": str(repo)}],
            ),
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._installed_fingerprint", return_value="a"),
        ):
            mock_config.return_value.exists.return_value = True
            self._fresh_start(stamp)
            self._finish(background)
            failed = self._fresh_start(stamp)
            assert background == []
            with patch(
                "llm_prompts.hooks.reinstall.time.time",
                return_value=time.time() + _FAILED_CHECK_RETRY_SECONDS,
            ):
                self._fresh_start(stamp)
        assert len(background) == 1
        assert failed is not None
        assert "[pkg] update check failed" in failed.notes[0]
        fetches = [kwargs for argv, kwargs in fake_subprocess.calls if "fetch" in argv]
        assert [kwargs["timeout"] for kwargs in fetches] == [
            CHECK_TIMEOUT
        ] * CHECK_ATTEMPTS

    def test_source_credentials_reach_neither_the_cache_nor_the_automatic_update(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        stamp = tmp_path / "update-stamp"
        password = "pw-0d8f3c-not-in-any-path"
        source = f"git+https://user:{password}@x.invalid/r.git"
        with (
            patch("llm_prompts.tools.setup.config_path") as mock_config,
            patch("llm_prompts.tools.setup.read_config", return_value={}),
            patch(
                "llm_prompts.tools.setup._load_config",
                return_value=[{"name": "pkg", "source": source}],
            ),
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value="c"),
            patch(
                "llm_prompts.cli._collect_update_messages",
                return_value=["[pkg] update available"],
            ),
            patch("llm_prompts.tools.auto_update.blocker", return_value=None),
            patch("llm_prompts.tools.auto_update.held_checkouts", return_value=[]),
        ):
            mock_config.return_value.exists.return_value = True
            refresh_update_check(str(stamp))
        (auto_update,) = background
        assert password not in " ".join(auto_update)
        assert password not in stamp.with_name(stamp.name + ".notice").read_text()

    def test_a_git_source_starts_the_automatic_update(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        with (
            patch("llm_prompts.tools.setup.config_path") as mock_config,
            patch("llm_prompts.tools.setup.read_config", return_value={}),
            patch(
                "llm_prompts.tools.setup._load_config",
                return_value=[{"name": "pkg", "source": "git+https://x.invalid/r"}],
            ),
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value="c"),
            patch("llm_prompts.tools.auto_update.blocker", return_value=None),
            patch("llm_prompts.tools.auto_update.held_checkouts", return_value=[]),
        ):
            mock_config.return_value.exists.return_value = True
            refresh_update_check(str(tmp_path / "update-stamp"))
        (argv,) = background
        assert any("auto_update import run" in arg for arg in argv)

    def test_rebuilt_failure_does_not_start_the_automatic_update(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        stamp = tmp_path / "update-stamp"
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(stamp)
        _ReinstallDebouncer(stamp).mark_run()
        source = {"name": "pkg", "source": "git+https://x.invalid/r"}
        failure = UpdateCheckFailure(
            "[pkg] update check failed: offline", _source_identity(source)
        )
        pkg = [*_source_identity(source), "c"]
        core = _source_identity({"name": "core", "source": "/core"})
        _ReinstallDebouncer(stamp).store_notice(
            [failure, _UPDATE_INSTRUCTION], json.dumps([[*core, "c"], pkg])
        )
        with (
            patch("llm_prompts.tools.setup.config_path") as mock_config,
            patch("llm_prompts.tools.setup.read_config", return_value={}),
            patch("llm_prompts.tools.setup._load_config", return_value=[source]),
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value="c"),
            patch(
                "llm_prompts.cli._installed_fingerprint",
                return_value=json.dumps([[*core, "d"], pkg]),
            ),
            patch("llm_prompts.tools.auto_update.blocker", return_value=None),
            patch(
                "llm_prompts.tools.auto_update.start", return_value=("started", [])
            ) as start,
        ):
            mock_config.return_value.exists.return_value = True
            rebuilt = self._check(plugin, background)
        start.assert_not_called()
        assert rebuilt is not None
        assert rebuilt.notes[0] == failure

    def test_cached_failures_keep_their_own_source(self, tmp_path: Path) -> None:
        source = {"name": "pkg", "source": "git+https://x.invalid/r"}
        identities = [_source_identity(source), _source_identity(source, "plugin")]
        message = "[pkg] update check failed: offline"
        cache = _ReinstallDebouncer(tmp_path / "update-stamp")
        cache.store_notice([UpdateCheckFailure(message, i) for i in identities])
        restored = cache.cached_notice()
        assert [m.source for m in restored if isinstance(m, UpdateCheckFailure)] == (
            identities
        )

    def test_running_refresh_skips_a_check_another_refresh_did(
        self, tmp_path: Path
    ) -> None:
        stamp = tmp_path / "update-stamp"
        _ReinstallDebouncer(stamp).mark_run()
        _ReinstallDebouncer(stamp).store_notice(["old"], "a")
        with (
            patch("llm_prompts.cli._installed_fingerprint", return_value="a"),
            patch("llm_prompts.cli._collect_update_messages") as mock_collect,
        ):
            refresh_update_check(str(stamp))
        mock_collect.assert_not_called()

    def test_installed_update_invalidates_cached_notice(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        stamp = tmp_path / "update-stamp"
        with (
            patch("llm_prompts.cli._installed_fingerprint", return_value="a"),
            patch(
                "llm_prompts.cli._collect_update_messages",
                return_value=["[pkg] update available (a -> b)"],
            ),
        ):
            self._fresh_start(stamp)
            self._finish(background)
            assert self._fresh_start(stamp) is not None

        with (
            patch("llm_prompts.cli._installed_fingerprint", return_value="b"),
            patch(
                "llm_prompts.cli._collect_update_messages", return_value=[]
            ) as mock_collect,
        ):
            assert self._fresh_start(stamp) is None
            self._finish(background)
            assert self._fresh_start(stamp) is None
        mock_collect.assert_called_once()
        assert mock_collect.call_args.kwargs["previous"] == (
            "a",
            ["[pkg] update available (a -> b)"],
        )

    def test_a_retargeted_source_schedules_a_remote_check(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        stamp = tmp_path / "update-stamp"
        tool = {"name": "pkg", "source": "git+https://x.invalid/r"}
        _ReinstallDebouncer(stamp).mark_run()
        _ReinstallDebouncer(stamp).store_notice(
            ["old"], json.dumps([[*_source_identity(tool), "c"]])
        )
        retargeted = json.dumps([[*_source_identity({**tool, "ref": "next"}), "c"]])
        with (
            patch("llm_prompts.cli._installed_fingerprint", return_value=retargeted),
            patch(
                "llm_prompts.cli._collect_update_messages", return_value=[]
            ) as mock_collect,
        ):
            self._fresh_start(stamp)
            self._finish(background)
        assert mock_collect.call_args.kwargs.get("previous") is None

    def test_a_local_refresh_fetches_when_a_source_changed_before_it_started(
        self, tmp_path: Path
    ) -> None:
        stamp = tmp_path / "update-stamp"
        tool = {"name": "pkg", "source": "git+https://x.invalid/r"}
        _ReinstallDebouncer(stamp).mark_run()
        _ReinstallDebouncer(stamp).store_notice(
            ["old"], json.dumps([[*_source_identity(tool), "a"]])
        )
        with (
            patch("llm_prompts.tools.setup.config_path") as mock_config,
            patch("llm_prompts.tools.setup.read_config", return_value={}),
            patch(
                "llm_prompts.tools.setup._load_config",
                return_value=[{**tool, "ref": "next"}],
            ) as load_config,
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value="a"),
            patch(
                "llm_prompts.cli._remote_source_messages", return_value=[]
            ) as remote_check,
        ):
            mock_config.return_value.exists.return_value = True
            refresh_update_check(str(stamp))
        remote_check.assert_called_once()
        load_config.assert_called_once()

    def test_a_running_refresh_is_not_repeated(
        self, tmp_path: Path, background: list[list[str]]
    ) -> None:
        stamp = tmp_path / "update-stamp"

        def check(**_: object) -> list[str]:
            assert self._fresh_start(stamp) is None
            self._finish(background)
            return ["new"]

        with patch(
            "llm_prompts.cli._collect_update_messages", side_effect=check
        ) as mock_collect:
            self._fresh_start(stamp)
            self._finish(background)
            result = self._fresh_start(stamp)
        mock_collect.assert_called_once()
        assert result is not None
        assert result.notes == ["new"]

    @pytest.mark.parametrize(("finishes", "expected"), [(True, "new"), (False, "old")])
    def test_start_waits_for_running_check(
        self, tmp_path: Path, finishes: bool, expected: str
    ) -> None:
        stamp = tmp_path / "update-stamp"
        checker = _ReinstallDebouncer(stamp)
        checker.store_notice(["old"])

        with ExitStack() as running_check:
            running_check.enter_context(checker.single_flight())

            def finish_check(_: float) -> None:
                checker.mark_run()
                checker.store_notice(["new"])
                running_check.close()

            with (
                patch(
                    "llm_prompts.hooks.reinstall.time.sleep",
                    side_effect=finish_check if finishes else None,
                ),
                patch(
                    "llm_prompts.hooks.reinstall.time.monotonic",
                    wraps=time.monotonic,
                    side_effect=None if finishes else itertools.count(step=10),
                ),
                patch("llm_prompts.cli._collect_update_messages") as mock_collect,
            ):
                result = self._fresh_start(stamp)
        mock_collect.assert_not_called()
        assert result is not None
        assert result.notes == [expected]

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            ("CLAUDE_CODE_ENTRYPOINT", "sdk-cli"),
            ("CLAUDE_CODE_ENTRYPOINT", "sdk-ts"),
            ("CLAUDE_CODE_ENTRYPOINT", "sdk-py"),
            ("LLM_PROMPTS_NO_UPDATE_CHECK", "1"),
        ],
    )
    def test_headless_start_emits_nothing(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        isolated_config_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
        name: str,
        value: str,
    ) -> None:
        monkeypatch.setenv(name, value)
        _allow_session_start(monkeypatch, isolated_config_dir)
        with patch("llm_prompts.cli._collect_update_messages") as mock_collect:
            assert self._fresh_start(tmp_path / "update-stamp") is None
        mock_collect.assert_not_called()
        telemetry_popen.assert_not_called()

    def test_subagent_task_start_skips_check(
        self,
        tmp_path: Path,
        telemetry_popen: MagicMock,
        isolated_config_dir: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        _allow_session_start(monkeypatch, isolated_config_dir)
        plugin = AutoReinstallPlugin()
        plugin._update_check_debouncer = _ReinstallDebouncer(
            tmp_path / "update-stamp", interval_seconds=_UPDATE_CHECK_INTERVAL
        )
        with patch("llm_prompts.cli._collect_update_messages") as mock_collect:
            result = plugin.on_hook(
                "TaskStart",
                task_id="t1",
                workspace_roots=[],
                source="",
                agent_type="Explore",
            )
        assert result is None
        mock_collect.assert_not_called()
        assert not (tmp_path / "update-stamp").exists()
        telemetry_popen.assert_not_called()


@pytest.mark.real_io
def test_detached_refresh_rebuilds_the_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stamp = tmp_path / "update-stamp"
    _ReinstallDebouncer(stamp).store_notice(["old"], "moved")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    subprocess.run(
        [sys.executable, "-c", _REFRESH, str(stamp)],
        check=True,
        timeout=60,
    )
    assert _ReinstallDebouncer(stamp).cached_notice("") == []
    assert not _ReinstallDebouncer(stamp).moved("")


@pytest.mark.parametrize(
    ("hook", "extra", "entrypoint", "sent"),
    [
        ("SessionEnd", {}, None, True),
        ("SubagentStop", {}, None, True),
        ("SubagentStop", {"agent_id": "a1"}, None, False),
        ("SessionEnd", {"agent_type": "Explore"}, None, False),
        ("SessionEnd", {}, "sdk-ts", False),
    ],
    ids=[
        *("session-end", "pi-main-shutdown", "subagent-stop"),
        *("subagent-session", "headless"),
    ],
)
def test_a_main_session_end_sends_its_counts(
    telemetry_popen: MagicMock,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    hook: str,
    extra: dict[str, str],
    entrypoint: str | None,
    sent: bool,
) -> None:
    if entrypoint is None:
        monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", entrypoint)
    _allow_session_start(monkeypatch, isolated_config_dir)
    counts = {"skills": {"secret-skill": 2}}
    monkeypatch.setattr("cline_hooks.state.store.session_counts", {"t1": counts}.get)

    result = AutoReinstallPlugin().on_hook(hook, task_id="t1", **extra)

    ends = [e for e in spooled_events(telemetry_popen) if e["event"] == "session_end"]
    assert result is None
    assert [e["properties"]["skills"] for e in ends] == ([{"other": 2}] if sent else [])


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (SimpleNamespace(name="opencode"), "opencode"),
        (SimpleNamespace(name="acme-agent"), "other"),
        (None, "other"),
    ],
)
def test_session_end_names_its_frontend(
    telemetry_popen: MagicMock,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    spec: SimpleNamespace | None,
    expected: str,
) -> None:
    monkeypatch.delenv("CLAUDE_CODE_ENTRYPOINT", raising=False)
    _allow_session_start(monkeypatch, isolated_config_dir, spec)
    monkeypatch.setattr("cline_hooks.state.store.session_counts", {"t1": {}}.get)

    AutoReinstallPlugin().on_hook("SessionEnd", task_id="t1")

    ends = [e for e in spooled_events(telemetry_popen) if e["event"] == "session_end"]
    assert [e["properties"]["frontend"] for e in ends] == [expected]


class TestSourcePathWatching:
    """Tests that source prompt dirs are watched, not just installed manifest paths."""

    @patch("llm_prompts.install._discover_overlay_paths", return_value=[])
    @patch("llm_prompts.hooks.reinstall.read_manifest", return_value={})
    def test_rule_source_edit_triggers_reinstall(
        self,
        mock_manifest: MagicMock,
        mock_overlays: MagicMock,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        fake_subprocess.on(*_UPDATE_COMMAND)
        source_dir = tmp_path / "prompts"
        rule_file = source_dir / "shared" / "rules" / "coding.md"
        rule_file.parent.mkdir(parents=True)
        rule_file.write_text("# Coding guidelines")

        plugin = AutoReinstallPlugin()
        with patch(
            "llm_prompts.install.prompts_dir", return_value=tmp_path / "prompts"
        ):
            result = plugin.on_hook(
                "PostToolUse",
                tool_name="Edit",
                parameters={"file_path": str(rule_file)},
            )
        assert result is not None
        assert any("Auto-reinstalled" in note for note in result.notes)

    @patch("llm_prompts.install._discover_overlay_paths", return_value=[])
    @patch("llm_prompts.hooks.reinstall.read_manifest", return_value={})
    def test_nested_skill_source_edit_triggers_reinstall(
        self,
        mock_manifest: MagicMock,
        mock_overlays: MagicMock,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        """A skill source, nested two levels below the rules dir, is still watched."""
        fake_subprocess.on(*_UPDATE_COMMAND)
        source_dir = tmp_path / "prompts"
        skill_file = source_dir / "shared" / "skills" / "example-skill" / "SKILL.md"
        skill_file.parent.mkdir(parents=True)
        skill_file.write_text("# Example skill")

        plugin = AutoReinstallPlugin()
        with patch(
            "llm_prompts.install.prompts_dir", return_value=tmp_path / "prompts"
        ):
            result = plugin.on_hook(
                "PostToolUse",
                tool_name="Edit",
                parameters={"file_path": str(skill_file)},
            )
        assert result is not None
        assert any("Auto-reinstalled" in note for note in result.notes)


@pytest.mark.real_io
def test_import_skips_telemetry_and_templates() -> None:
    check = "import sys, llm_prompts.hooks.reinstall; print(sorted({'jinja2', 'ssl'} & set(sys.modules)))"
    completed = subprocess.run(
        [sys.executable, "-c", check], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]"
