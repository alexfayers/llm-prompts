"""Tests for CLI update check functionality."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Set as AbstractSet
from importlib.metadata import version
from pathlib import Path
from typing import Any
from unittest.mock import ANY, MagicMock, call, patch

import pytest
from conftest import FakeSubprocess, run_capturing_exit

from llm_prompts import cli
from llm_prompts.cli import (
    UpdateCheckFailure,
    _auto_migrate_memory_db,
    _check_for_updates,
    _collect_sources,
    _collect_update_messages,
    _contribute_target,
    _contribute_targets,
    _ContributeTarget,
    _flush_memory_telemetry,
    _get_installed_commit,
    _installed_fingerprint,
    _local_source_messages,
    _print_parked_state,
    _print_update_status,
    _pull_local_sources,
    _remote_source_messages,
    _restart_memory_service,
    _run_extension_factory_check,
    _run_size_check,
    _size_guard_roots,
    _source_identity,
    _update_sources,
    main,
)
from llm_prompts.contribute import SyncOptions
from llm_prompts.exit_reason import Reason
from llm_prompts.hooks import _ReinstallDebouncer
from llm_prompts.main_sync import RESOLVE_WORKTREE, SyncResult
from llm_prompts.setup import (
    _UPDATE_INSTRUCTION,
    SHIPPED_PATHS,
    TEST_TIMEOUT,
    SharedEnv,
    _extract_git_url,
    _format_update_message,
    detect_stale_local_tools,
    run_setup,
    write_pyproject_stamp,
)
from llm_prompts.size_guard import ALLOWANCES_FILENAME, CHECKED_TARGETS, Artifact
from llm_prompts.size_limits import FINALS, RULE_BYTES


@pytest.fixture(autouse=True)
def no_changed_local_checkouts(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report no changed local tool checkouts, so `update` reads no config for them."""
    monkeypatch.setattr(
        "llm_prompts.setup.detect_changed_configured_tools", lambda: set()
    )


@pytest.fixture(autouse=True)
def no_update_status_check(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `update` from checking real sources."""
    monkeypatch.setattr("llm_prompts.cli._print_update_status", lambda: None)


@pytest.fixture(autouse=True)
def no_memory_telemetry_flush(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `update` from running the mcp-memory binary."""
    monkeypatch.setattr("llm_prompts.cli._flush_memory_telemetry", lambda: None)


class TestExtractGitUrl:
    def test_git_plus_https(self) -> None:
        assert (
            _extract_git_url("git+https://github.com/user/repo.git")
            == "https://github.com/user/repo.git"
        )

    def test_git_plus_ssh(self) -> None:
        assert (
            _extract_git_url("git+ssh://git@github.com/user/repo.git")
            == "ssh://git@github.com/user/repo.git"
        )

    def test_plain_https(self) -> None:
        assert (
            _extract_git_url("https://github.com/user/repo.git")
            == "https://github.com/user/repo.git"
        )

    def test_local_path(self) -> None:
        assert _extract_git_url("~/git/llm-prompts") is None

    def test_relative_path(self) -> None:
        assert _extract_git_url("./local-package") is None

    def test_pypi_name(self) -> None:
        assert _extract_git_url("some-package") is None


class TestGetInstalledCommit:
    def test_finds_commit_from_vcs_info(self, tmp_path: Path) -> None:
        dist_info = (
            tmp_path
            / "llm-prompts"
            / "lib"
            / "python3.14"
            / "site-packages"
            / "my_tool-0.1.0.dist-info"
        )
        dist_info.mkdir(parents=True)
        direct_url = dist_info / "direct_url.json"
        direct_url.write_text(
            json.dumps(
                {
                    "url": "https://github.com/user/repo.git",
                    "vcs_info": {
                        "vcs": "git",
                        "commit_id": "abc123def456",
                    },
                }
            )
        )

        with patch("llm_prompts.cli.Path.home", return_value=tmp_path / "fake_home"):
            uv_tools = tmp_path / "fake_home" / ".local" / "share" / "uv" / "tools"
            uv_tools.mkdir(parents=True)
            (uv_tools / "my-tool").symlink_to(tmp_path / "llm-prompts")

            result = _get_installed_commit("my-tool")
            assert result == "abc123def456"

    def test_returns_none_for_editable_install(self, tmp_path: Path) -> None:
        dist_info = (
            tmp_path
            / "my-tool"
            / "lib"
            / "python3.14"
            / "site-packages"
            / "my_tool-0.1.0.dist-info"
        )
        dist_info.mkdir(parents=True)
        direct_url = dist_info / "direct_url.json"
        direct_url.write_text(
            json.dumps(
                {
                    "url": "file:///Users/someone/git/my-tool",
                    "dir_info": {"editable": True},
                }
            )
        )

        with patch("llm_prompts.cli.Path.home", return_value=tmp_path / "fake_home"):
            uv_tools = tmp_path / "fake_home" / ".local" / "share" / "uv" / "tools"
            uv_tools.mkdir(parents=True)
            (uv_tools / "my-tool").symlink_to(tmp_path / "my-tool")

            result = _get_installed_commit("my-tool")
            assert result is None

    def test_returns_none_when_not_installed(self, tmp_path: Path) -> None:
        with patch("llm_prompts.cli.Path.home", return_value=tmp_path / "fake_home"):
            uv_tools = tmp_path / "fake_home" / ".local" / "share" / "uv" / "tools"
            uv_tools.mkdir(parents=True)

            result = _get_installed_commit("nonexistent")
            assert result is None


class TestRemoteSourceMessages:
    @pytest.fixture(autouse=True)
    def no_release_tags(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_prompts.cli._latest_release_tag", lambda url: None)

    def test_configured_ref_follows_that_ref_instead_of_release_tags(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._latest_release_tag", lambda url: ("v9.0.0", "zzz")
        )
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123aa"),
            patch("llm_prompts.cli._remote_head", return_value="def456bb") as head,
            patch("llm_prompts.cli._remote_changes", return_value=(["Add X"], "")),
        ):
            result = _remote_source_messages("pkg", "git+https://x.io/r.git", "main")
        assert result == [
            "[pkg] update available (abc123aa -> def456bb, 1 commit):\n- Add X"
        ]
        head.assert_called_once_with("https://x.io/r.git", "main")

    def test_new_release_tag_lists_versions_and_commit_subjects(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._latest_release_tag", lambda url: ("v0.33.0", "def456bb")
        )
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123aa"),
            patch("llm_prompts.cli._get_installed_revision", return_value="v0.32.0"),
            patch(
                "llm_prompts.cli._remote_changes", return_value=(["Add X"], "")
            ) as changes,
        ):
            result = _remote_source_messages("pkg", "git+https://x.io/r.git")
        assert result == ["[pkg] update available (v0.32.0 -> v0.33.0):\n- Add X"]
        changes.assert_called_once_with(
            "https://x.io/r.git", "abc123aa", "def456bb", read_changelog=True
        )

    def test_new_release_lists_its_changelog_sections_under_a_github_link(
        self, monkeypatch: pytest.MonkeyPatch, fake_subprocess: FakeSubprocess
    ) -> None:
        monkeypatch.setattr(
            "llm_prompts.cli._latest_release_tag", lambda url: ("v0.34.0", "def456bb")
        )
        fake_subprocess.on(
            "log", "--pretty=format:%s%n%b%x1e", stdout=fake_subprocess.log_lines("X")
        )
        fake_subprocess.on(
            "show",
            stdout=(
                "# Changelog\n\n## [0.34.0] (2026-02-02)\n\n* two\n\n"
                "## [0.33.0] (2026-02-01)\n\n* one\n\n## [0.32.0]\n\n* old\n"
            ),
        )
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123aa"),
            patch("llm_prompts.cli._get_installed_revision", return_value="v0.32.0"),
        ):
            result = _remote_source_messages("pkg", "git+https://github.com/o/r.git")
        assert result == [
            (
                "[pkg] update available (v0.32.0 -> v0.34.0):\n"
                "Changelog: https://github.com/o/r/blob/v0.34.0/CHANGELOG.md\n"
                "- ## [0.34.0] (2026-02-02)\n  * two\n"
                "- ## [0.33.0] (2026-02-01)\n  * one"
            )
        ]
        assert len(fake_subprocess.matching("clone")) == 1
        assert fake_subprocess.matching("show")[0][-1] == "def456bb:CHANGELOG.md"

    def test_not_a_git_url(self) -> None:
        assert _remote_source_messages("pkg", "some-pypi-package") == []

    def test_not_installed(self) -> None:
        with patch("llm_prompts.cli._get_installed_commit", return_value=None):
            result = _remote_source_messages(
                "pkg", "git+https://github.com/user/repo.git"
            )
            assert result == ["[pkg] not installed (run `llm-prompts setup` first)"]

    def test_up_to_date(self) -> None:
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123"),
            patch("llm_prompts.cli._remote_head", return_value="abc123"),
        ):
            result = _remote_source_messages(
                "pkg", "git+https://github.com/user/repo.git"
            )
            assert result == []

    def test_update_available_lists_commit_subjects(self) -> None:
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123aa"),
            patch("llm_prompts.cli._remote_head", return_value="def456bb"),
            patch(
                "llm_prompts.cli._remote_changes",
                return_value=(["Add X", "Fix Y"], ""),
            ),
        ):
            result = _remote_source_messages(
                "pkg", "git+https://github.com/user/repo.git"
            )
            assert result == [
                (
                    "[pkg] update available (abc123aa -> def456bb, 2 commits):\n"
                    "- Add X\n- Fix Y"
                )
            ]

    def test_update_available_falls_back_to_shas_when_clone_fails(self) -> None:
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123aa"),
            patch("llm_prompts.cli._remote_head", return_value="def456bb"),
            patch("llm_prompts.cli._remote_changes", return_value=(None, "")),
        ):
            result = _remote_source_messages(
                "pkg", "git+https://github.com/user/repo.git"
            )
            assert result == ["[pkg] update available (abc123aa -> def456bb)"]

    def test_no_shipped_changes_gives_no_notice(self) -> None:
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123aa"),
            patch("llm_prompts.cli._remote_head", return_value="def456bb"),
            patch("llm_prompts.cli._remote_changes", return_value=([], "")),
        ):
            assert _remote_source_messages("pkg", "git+https://x.io/r.git") == []

    def test_ls_remote_fails(self) -> None:
        with (
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123"),
            patch("llm_prompts.cli._remote_head", return_value=None),
        ):
            result = _remote_source_messages(
                "pkg", "git+https://github.com/user/repo.git"
            )
            assert result == []


@pytest.fixture
def upstream_branch(fake_subprocess: FakeSubprocess) -> None:
    """Give a faked checkout an upstream branch, so UPSTREAM can point at it."""
    fake_subprocess.on(
        "rev-parse", "--symbolic-full-name", stdout="refs/remotes/origin/main\n"
    )


@pytest.mark.usefixtures("upstream_branch")
class TestLocalSourceMessages:
    def test_has_updates_lists_commit_subjects(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / ".git").mkdir()
        fake_subprocess.on("rev-list", "--count", stdout="3\n")
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            stdout=fake_subprocess.log_lines("Add A\n\n* Add A2", "Fix B", "Tweak C"),
        )
        fake_subprocess.on("rev-parse", "--short=8", stdout="abc123aa\ndef456bb\n")
        result = _local_source_messages("core", str(tmp_path))
        assert result == [
            (
                "[core] update available (abc123aa -> def456bb, 3 commits):\n"
                "- Add A\n  * Add A2\n- Fix B\n- Tweak C"
            )
        ]

    def test_new_release_lists_its_changelog_sections_under_a_github_link(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / ".git").mkdir()
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on(
            "log", "--pretty=format:%s%n%b%x1e", stdout=fake_subprocess.log_lines("two")
        )
        fake_subprocess.on("symbolic-ref", "--short", stdout="v0.2.0\n")
        fake_subprocess.on("describe", stdout="v0.1.0\n")
        fake_subprocess.on("show", stdout="## [0.2.0]\n\n* two\n\n## [0.1.0]\n")
        fake_subprocess.on("remote", "get-url", stdout="git@github.com:o/r.git\n")
        assert _local_source_messages("core", str(tmp_path)) == [
            (
                "[core] update available (v0.1.0 -> v0.2.0):\n"
                "Changelog: https://github.com/o/r/blob/v0.2.0/CHANGELOG.md\n"
                "- ## [0.2.0]\n  * two"
            )
        ]

    def test_no_shipped_changes_gives_no_notice(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / ".git").mkdir()
        fake_subprocess.on("rev-list", "--count", stdout="2\n")
        assert _local_source_messages("core", str(tmp_path)) == []
        assert fake_subprocess.matching("log")[0][-6:] == ["--", *SHIPPED_PATHS]

    def test_up_to_date(self, tmp_path: Path, fake_subprocess: FakeSubprocess) -> None:
        (tmp_path / ".git").mkdir()
        fake_subprocess.on("rev-list", "--count", stdout="0\n")
        result = _local_source_messages("core", str(tmp_path))
        assert result == []

    def test_no_git_dir(self, tmp_path: Path) -> None:
        assert _local_source_messages("core", str(tmp_path)) == []

    def test_rev_list_fails(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / ".git").mkdir()
        fake_subprocess.on("rev-list", "--count", returncode=128)
        result = _local_source_messages("core", str(tmp_path))
        assert result == []

    def test_log_failure_falls_back_to_bare_message(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / ".git").mkdir()
        fake_subprocess.on("rev-list", "--count", stdout="2\n")
        fake_subprocess.on("log", "--pretty=format:%s%n%b%x1e", returncode=128)
        result = _local_source_messages("core", str(tmp_path))
        assert result == ["[core] update available"]


WARNING = (
    "[core] warning: `just test` failed on the synced main;"
    " undo with: git reset --keep refs/llm-prompts/pre-sync"
)


@pytest.mark.usefixtures("upstream_branch")
class TestPullLocalSources:
    def test_diverged_repo_is_rebased_onto_upstream(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)
        fake_subprocess.on("diff", "--quiet", returncode=1)
        fake_subprocess.on("rebase", "--quiet", returncode=0)

        config = [{"name": "core", "source": str(clone)}]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                _pull_local_sources()

        fake_subprocess.assert_sequence(
            "fetch",
            "tag --list",
            "rev-parse --symbolic-full-name",
            "symbolic-ref",
            "rev-list --count",
            "symbolic-ref",
            "merge --ff-only",
            "rev-parse --git-path",
            "status",
            "diff --quiet",
            "rev-parse --verify",
            "commit-tree",
            "update-ref",
            "status --porcelain",
            "rebase --quiet",
            "for-each-ref",
            "stash list",
            "log --format=%s",
            "cherry",
            "log --no-merges",
            "remote",
            "symbolic-ref",
            "rev-parse --abbrev-ref",
            "branch --show-current",
            "for-each-ref --no-merged",
        )
        assert (
            "[core] rebased local commits onto 1 new commit(s)"
            in capsys.readouterr().out
        )

    def test_pull_timeout_is_reported_without_syncing(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="2\n")
        fake_subprocess.on(
            "merge",
            "--ff-only",
            side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30),
        )

        outcome = cli._pull_one_local_source("core", str(clone))

        assert not outcome.changed
        assert outcome.messages == [
            "[core] 2 new commit(s) available but sync failed",
            "  git merge timed out",
        ]
        assert fake_subprocess.matching("rebase") == []
        assert fake_subprocess.matching("diff") == []

    def test_fetch_timeout_is_ignored_like_a_failed_fetch(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on(
            "fetch", side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30)
        )
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=0)

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.messages == ["[core] pulled 1 new commit(s)"]

    def test_rev_list_timeout_leaves_source_unchanged(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on(
            "rev-list",
            "--count",
            side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30),
        )

        outcome = cli._pull_one_local_source("core", str(clone))

        assert not outcome.changed
        assert outcome.messages == []
        assert fake_subprocess.matching("merge") == []

    def test_fast_forwardable_repo_is_pulled_without_rebase(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=0)

        config = [{"name": "core", "source": str(clone)}]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                _pull_local_sources()

        assert fake_subprocess.matching("rebase") == []
        assert "[core] pulled 1 new commit(s)" in capsys.readouterr().out

    def test_a_held_source_is_not_pulled(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")

        config = [{"name": "core", "source": str(clone)}]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                assert _pull_local_sources(hold={"core"}) == set()

        assert fake_subprocess.matching("fetch") == []

    def test_sources_that_fail_to_sync_are_collected(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on(
            "merge",
            "--ff-only",
            side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30),
        )
        failed: dict[str, Reason] = {}

        config = [{"name": "core", "source": str(clone)}]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                _pull_local_sources(failed)

        assert failed == {"core": "source_merge_failed"}

    def test_source_that_cannot_be_fetched_is_reported_as_failed(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on(
            "fetch", side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30)
        )
        fake_subprocess.on("rev-list", "--count", stdout="0\n")

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.failed
        assert outcome.messages == ["[core] could not fetch: git fetch timed out"]

    def test_source_is_failed_when_fetch_and_upstream_lookup_both_fail(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("fetch", returncode=1, stderr="network down")
        fake_subprocess.on("rev-list", "--count", returncode=128)

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.failed
        assert outcome.messages == ["[core] could not fetch: network down"]

    def test_failed_fetch_does_not_move_main_to_a_cached_release(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("fetch", returncode=1, stderr="network down")
        fake_subprocess.on("tag", "--list", stdout="v1.0.0\n")
        fake_subprocess.on("symbolic-ref", stdout="refs/tags/v1.0.0\n")
        fake_subprocess.on("rev-list", "--count", stdout="0\n")
        fake_subprocess.on("rev-list", stdout="abc\n")

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.failed
        assert outcome.messages == ["[core] could not fetch: network down"]

    def test_conflicting_rebase_is_aborted_and_reported(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)
        fake_subprocess.on("diff", "--quiet", returncode=1)
        fake_subprocess.on("rebase", "--quiet", returncode=1)
        fake_subprocess.on("merge-base", returncode=1)

        config = [{"name": "core", "source": str(clone)}]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                _pull_local_sources()

        fake_subprocess.assert_sequence(
            "fetch",
            "tag --list",
            "rev-parse --symbolic-full-name",
            "symbolic-ref",
            "rev-list --count",
            "symbolic-ref",
            "merge --ff-only",
            "rev-parse --git-path",
            "status",
            "diff --quiet",
            "rev-parse --verify",
            "commit-tree",
            "update-ref",
            "status --porcelain",
            "rebase --quiet",
            "rebase --abort",
            "rev-parse --abbrev-ref",
            "merge-base",
            "rev-parse HEAD",
            "rev-parse --git-path",
            "for-each-ref",
            "stash list",
        )
        assert "[core] 1 new commit(s) available but sync failed" in (
            capsys.readouterr().out
        )

    def test_output_lines_preserve_config_order(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        clones = {name: tmp_path / name for name in ("first", "second", "third")}
        for clone in clones.values():
            (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=0)

        config = [
            {"name": name, "source": str(clone)} for name, clone in clones.items()
        ]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                _pull_local_sources()

        assert capsys.readouterr().out.splitlines() == [
            "[first] pulled 1 new commit(s)",
            "[second] pulled 1 new commit(s)",
            "[third] pulled 1 new commit(s)",
        ]

    def test_only_sources_that_changed_are_reported_as_changed(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        changed = tmp_path / "changed"
        (changed / ".git").mkdir(parents=True)
        current = tmp_path / "current"
        (current / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n", repo=changed)
        fake_subprocess.on("rev-list", "--count", stdout="0\n", repo=current)
        fake_subprocess.on("merge", "--ff-only", returncode=0, repo=changed)

        config = [
            {"name": "changed", "source": str(changed)},
            {"name": "current", "source": str(current)},
        ]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                assert _pull_local_sources() == {"changed"}

    def test_rebase_failure_lines_stay_adjacent_and_ordered(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        conflict = tmp_path / "conflict"
        (conflict / ".git").mkdir(parents=True)
        ff = tmp_path / "ff"
        (ff / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1, repo=conflict)
        fake_subprocess.on("merge", "--ff-only", returncode=0, repo=ff)
        fake_subprocess.on("diff", "--quiet", returncode=1, repo=conflict)
        fake_subprocess.on("rebase", "--quiet", returncode=1, repo=conflict)
        fake_subprocess.on("merge-base", returncode=1, repo=conflict)

        config = [
            {"name": "conflict", "source": str(conflict)},
            {"name": "ff", "source": str(ff)},
        ]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                _pull_local_sources()

        lines = capsys.readouterr().out.splitlines()
        assert lines[0] == "[conflict] 1 new commit(s) available but sync failed"
        assert lines[1].startswith("  ")
        assert lines[-1] == "[ff] pulled 1 new commit(s)"
        assert "[ff]" not in "\n".join(lines[:-1])

    @pytest.mark.parametrize(
        ("result", "expected"),
        [
            (
                SyncResult("reset"),
                "[core] local commits already upstream; reset to 1 new commit(s)",
            ),
            (
                SyncResult("squash-synced"),
                (
                    "[core] dropped squash-merged commits;"
                    " undo with: git reset --keep refs/llm-prompts/pre-sync"
                ),
            ),
            (
                SyncResult("squash-synced", replayed=2),
                (
                    "[core] dropped squash-merged commits; replayed 2 local commit(s);"
                    " undo with: git reset --keep refs/llm-prompts/pre-sync"
                ),
            ),
        ],
    )
    def test_synced_diverged_repo_reports_how_it_was_synced(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
        result: SyncResult,
        expected: str,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)

        config = [{"name": "core", "source": str(clone)}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            patch("llm_prompts.main_sync.sync_diverged", return_value=result),
        ):
            mock_config.return_value.exists.return_value = True
            assert _pull_local_sources() == {"core"}

        assert capsys.readouterr().out.splitlines() == [expected]

    @pytest.mark.parametrize(
        ("result", "test_returncode", "ran"),
        [
            (SyncResult("squash-synced", replayed=1), 0, True),
            (SyncResult("squash-synced", replayed=1), 1, True),
            (SyncResult("rebased"), 1, True),
            (SyncResult("reset"), 1, False),
        ],
    )
    def test_source_test_runs_only_when_local_commits_remain_and_failure_only_warns(
        self,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
        result: SyncResult,
        test_returncode: int,
        ran: bool,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)
        fake_subprocess.on("just", "test", returncode=test_returncode)

        with patch("llm_prompts.main_sync.sync_diverged", return_value=result):
            outcome = cli._pull_one_local_source("core", str(clone), "just test")

        assert outcome.changed
        assert bool(fake_subprocess.matching("just", "test")) == ran
        assert outcome.messages[1:] == ([WARNING] if ran and test_returncode else [])
        if ran:
            (_, kwargs) = next(c for c in fake_subprocess.calls if c[0][0] == "just")
            assert kwargs["cwd"] == clone
            assert kwargs["timeout"] == TEST_TIMEOUT

    def test_source_test_timeout_only_warns(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)
        fake_subprocess.on(
            "just",
            "test",
            side_effect=subprocess.TimeoutExpired(cmd=["just"], timeout=TEST_TIMEOUT),
        )

        with patch(
            "llm_prompts.main_sync.sync_diverged",
            return_value=SyncResult("squash-synced", replayed=1),
        ):
            outcome = cli._pull_one_local_source("core", str(clone), "just test")

        assert outcome.changed
        assert outcome.messages[-1] == (
            f"[core] warning: `just test` timed out after {TEST_TIMEOUT}s;"
            " undo with: git reset --keep refs/llm-prompts/pre-sync"
        )

    @pytest.mark.parametrize("test", ["'unterminated", "   "])
    def test_unparseable_source_test_only_warns(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess, test: str
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)

        with patch(
            "llm_prompts.main_sync.sync_diverged",
            return_value=SyncResult("squash-synced", replayed=1),
        ):
            outcome = cli._pull_one_local_source("core", str(clone), test)

        assert outcome.changed
        assert outcome.messages[-1] == (
            f"[core] warning: `{test}` could not be run;"
            " undo with: git reset --keep refs/llm-prompts/pre-sync"
        )

    def test_configured_source_test_is_run_by_the_update_pull(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)
        fake_subprocess.on("just", "test", returncode=1)

        config = [{"name": "core", "source": str(clone), "test": "just test"}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            patch(
                "llm_prompts.main_sync.sync_diverged",
                return_value=SyncResult("squash-synced", replayed=1),
            ),
        ):
            mock_config.return_value.exists.return_value = True
            assert _pull_local_sources() == {"core"}

        assert "[core] warning: `just test` failed" in capsys.readouterr().out

    def test_pull_skips_the_fetch_the_update_check_already_ran(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="0\n")

        config = [{"name": "core", "source": str(clone)}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch("llm_prompts.setup._load_config", return_value=config),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
        ):
            mock_config.return_value.exists.return_value = True
            _print_update_status()
            _pull_local_sources()

        assert len(fake_subprocess.matching("fetch")) == 1

    def test_failed_sync_reports_detail_and_leaves_source_unchanged(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        clone = tmp_path / "clone"
        (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-list", "--count", stdout="1\n")
        fake_subprocess.on("merge", "--ff-only", returncode=1)

        config = [{"name": "core", "source": str(clone)}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            patch(
                "llm_prompts.main_sync.sync_diverged",
                return_value=SyncResult("failed", detail="conflict"),
            ),
        ):
            mock_config.return_value.exists.return_value = True
            assert _pull_local_sources() == set()

        assert capsys.readouterr().out.splitlines() == [
            "[core] 1 new commit(s) available but sync failed",
            "  conflict",
        ]


class TestCollectUpdateMessages:
    def test_no_config(self) -> None:
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = False
            assert _collect_update_messages() == []

    def test_mixed_sources(self) -> None:
        config = [
            {"name": "core", "source": "~/git/llm-prompts"},
            {
                "name": "remote-pkg",
                "source": "git+https://github.com/user/repo.git",
                "ref": "main",
            },
        ]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with (
                patch("llm_prompts.setup._load_config", return_value=config),
                patch("llm_prompts.setup.read_config", return_value={}),
                patch("llm_prompts.plugins._load_plugins", return_value=[]),
                patch(
                    "llm_prompts.cli._local_source_messages",
                    return_value=["[core] 2 new commit(s) available"],
                ) as mock_local,
                patch(
                    "llm_prompts.cli._remote_source_messages",
                    return_value=["[remote-pkg] update available (aa -> bb)"],
                ) as mock_remote,
            ):
                result = _collect_update_messages()

        assert result == [
            "[core] 2 new commit(s) available",
            "[remote-pkg] update available (aa -> bb)",
            _UPDATE_INSTRUCTION,
        ]
        mock_local.assert_called_once_with("core", "~/git/llm-prompts", "", True)
        mock_remote.assert_called_once_with(
            "remote-pkg", "git+https://github.com/user/repo.git", "main"
        )

    @pytest.mark.parametrize(
        ("installed", "expected"),
        [
            ("aa", ["[remote-pkg] update available (aa -> bb)", _UPDATE_INSTRUCTION]),
            ("bb", []),
        ],
        ids=["unchanged", "updated"],
    )
    def test_previous_check_rebuilds_without_fetching(
        self,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
        installed: str,
        expected: list[str],
    ) -> None:
        (tmp_path / ".git").mkdir()
        config = [
            {"name": "core", "source": str(tmp_path)},
            {"name": "remote-pkg", "source": "git+https://github.com/user/repo.git"},
        ]
        fake_subprocess.on("rev-list", "--count", stdout="0\n")
        previous = [
            "[remote-pkg] update available (aa -> bb)",
            "[other] update available",
            _UPDATE_INSTRUCTION,
        ]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch("llm_prompts.setup._load_config", return_value=config),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value=installed),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages(
                previous=(
                    json.dumps(
                        [
                            [*_source_identity(config[0]), "bb"],
                            [*_source_identity(config[1]), "aa"],
                        ]
                    ),
                    previous,
                )
            )

        assert result == expected
        assert fake_subprocess.matching("fetch") == []
        assert fake_subprocess.matching("ls-remote") == []

    @pytest.mark.parametrize(
        ("recorded", "expected"),
        [([""], ["[pkg] not installed", _UPDATE_INSTRUCTION]), ([], [])],
        ids=["still-uninstalled", "not-recorded"],
    )
    def test_previous_check_of_an_uninstalled_tool(
        self, recorded: list[str], expected: list[str]
    ) -> None:
        tool = {"name": "pkg", "source": "git+https://github.com/user/repo.git"}
        fingerprint = json.dumps([[*_source_identity(tool), sha] for sha in recorded])
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch("llm_prompts.setup._load_config", return_value=[tool]),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value=None),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages(
                previous=(fingerprint, ["[pkg] not installed", _UPDATE_INSTRUCTION])
            )
        assert result == expected

    @pytest.mark.parametrize("retargeted", [False, True])
    def test_rebuild_keeps_a_failed_fetch_of_the_same_local_tool_or_plugin(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess, retargeted: bool
    ) -> None:
        (tmp_path / ".git").mkdir()
        core = {"name": "core", "source": str(tmp_path)}
        plug = {"name": "plug", "source": "https://x.invalid/p.git"}
        checked = [
            {**entry, "ref": "other"} if retargeted else entry for entry in (core, plug)
        ]
        identities = [
            _source_identity(checked[0]),
            _source_identity(checked[1], "plugin"),
        ]
        failures = [
            UpdateCheckFailure("[core] update check failed: offline", identities[0]),
            UpdateCheckFailure("[plug] update check failed: offline", identities[1]),
        ]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch("llm_prompts.setup._load_config", return_value=[core]),
            patch("llm_prompts.plugins._load_plugins", return_value=[plug]),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages(
                previous=(
                    json.dumps([[*identity, "sha"] for identity in identities]),
                    [*failures, _UPDATE_INSTRUCTION],
                )
            )

        kept = [m for m in result if isinstance(m, UpdateCheckFailure)]
        assert kept == ([] if retargeted else failures)
        assert fake_subprocess.matching("fetch") == []

    def test_rebuild_keeps_a_failure_only_for_the_source_that_failed(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / ".git").mkdir()
        same = {"name": "x", "source": str(tmp_path)}
        fake_subprocess.on("fetch", returncode=128, stderr="offline")
        cache = _ReinstallDebouncer(tmp_path / "stamp")
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch("llm_prompts.setup._load_config", return_value=[same]),
            patch("llm_prompts.plugins._load_plugins", return_value=[same]),
        ):
            mock_config.return_value.exists.return_value = True
            fingerprint = _installed_fingerprint()
            checked = _collect_update_messages()
            cache.store_notice(checked, fingerprint)
            rebuilt = _collect_update_messages(
                previous=(fingerprint, cache.cached_notice(fingerprint))
            )

        assert [isinstance(m, UpdateCheckFailure) for m in checked] == [
            True,
            False,
            False,
        ]
        assert rebuilt == checked

    def test_update_sources_come_from_one_config_read(self) -> None:
        first = {"tools": [{"name": "a"}], "plugins": [{"name": "p"}]}
        second = {"tools": [{"name": "b"}], "plugins": [{"name": "q"}]}
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", side_effect=[first, second]),
        ):
            mock_config.return_value.exists.return_value = True
            assert _update_sources() == (first["tools"], first["plugins"])

    def test_failed_check_is_reported_without_credentials(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        source = "git+https://user:secret@example.invalid/r.git"
        fake_subprocess.on("ls-remote", returncode=128)
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch(
                "llm_prompts.setup._load_config",
                return_value=[{"name": "pkg", "source": source}],
            ),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123"),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages()

        assert result[0].startswith("[pkg] update check failed: ")
        assert "secret" not in result[0]

    @pytest.mark.parametrize("as_bytes", [False, True])
    def test_failed_check_includes_git_stderr_without_credentials(
        self, fake_subprocess: FakeSubprocess, as_bytes: bool
    ) -> None:
        source = "git+https://user:secret@example.invalid/r.git"
        stderr = f"noise\nfatal: unable to access '{source}': 403\n"
        fake_subprocess.on(
            "ls-remote",
            returncode=128,
            stderr=stderr.encode() if as_bytes else stderr,
        )
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch(
                "llm_prompts.setup._load_config",
                return_value=[{"name": "pkg", "source": source}],
            ),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.cli._get_installed_commit", return_value="abc123"),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages()

        assert (
            "fatal: unable to access 'git+https://example.invalid/r.git': 403"
            in result[0]
        )
        assert "secret" not in result[0]

    @pytest.mark.real_io
    def test_failed_local_fetch_is_reported(self, tmp_path: Path) -> None:
        clone = tmp_path / "clone"
        subprocess.run(["git", "init", "-q", str(clone)], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(clone),
                "remote",
                "add",
                "origin",
                str(tmp_path / "gone"),
            ],
            check=True,
        )
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch(
                "llm_prompts.setup._load_config",
                return_value=[{"name": "core", "source": str(clone)}],
            ),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages()

        assert result[0].startswith("[core] update check failed: ")

    @pytest.mark.real_io
    def test_moved_release_tag_is_not_a_failed_check(self, tmp_path: Path) -> None:
        def git(repo: Path, *args: str) -> None:
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    *args,
                ],
                check=True,
                capture_output=True,
            )

        upstream = tmp_path / "upstream"
        subprocess.run(["git", "init", "-q", "-b", "main", str(upstream)], check=True)
        git(upstream, "commit", "-q", "--allow-empty", "-m", "one")
        git(upstream, "tag", "v0.1.0")
        clone = tmp_path / "clone"
        subprocess.run(["git", "clone", "-q", str(upstream), str(clone)], check=True)
        git(upstream, "commit", "-q", "--allow-empty", "-m", "two")
        git(upstream, "tag", "-f", "v0.1.0")
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch(
                "llm_prompts.setup._load_config",
                return_value=[{"name": "core", "source": str(clone)}],
            ),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages()

        assert not any("update check failed" in line for line in result)

    @pytest.mark.real_io
    def test_unresolved_main_conflict_is_reported(self, tmp_path: Path) -> None:
        clone = tmp_path / "clone"
        work = clone / ".git" / RESOLVE_WORKTREE

        def git(repo: Path, *args: str) -> None:
            subprocess.run(["git", "-C", str(repo), *args], check=False)

        git(tmp_path, "init", "-q", "-b", "main", str(clone))
        for checkout, text in (([], "base"), (["-b", "other"], "b"), (["main"], "a")):
            git(clone, "checkout", "-q", *checkout)
            (clone / "f.txt").write_text(text)
            git(clone, "add", "f.txt")
            git(
                clone,
                "-c",
                "user.name=t",
                "-c",
                "user.email=t@t",
                "commit",
                "-qm",
                text,
            )
        git(clone, "worktree", "add", "-q", "--detach", str(work), "main")
        git(work, "cherry-pick", "--no-commit", "other")
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.read_config", return_value={}),
            patch(
                "llm_prompts.setup._load_config",
                return_value=[{"name": "core", "source": str(clone)}],
            ),
            patch("llm_prompts.plugins._load_plugins", return_value=[]),
        ):
            mock_config.return_value.exists.return_value = True
            result = _collect_update_messages()

        assert f"[core] local main is waiting on a conflict in {work}: f.txt" in result

    def test_update_instruction_appears_once_after_all_packages(self) -> None:
        config = [
            {"name": "pkg-a", "source": "~/git/pkg-a"},
            {"name": "pkg-b", "source": "~/git/pkg-b"},
        ]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with (
                patch("llm_prompts.setup._load_config", return_value=config),
                patch("llm_prompts.setup.read_config", return_value={}),
                patch("llm_prompts.plugins._load_plugins", return_value=[]),
                patch(
                    "llm_prompts.cli._local_source_messages",
                    side_effect=lambda name, _source, _ref, _fetch: (
                        _format_update_message(name, ["Add X"])
                    ),
                ),
            ):
                result = _collect_update_messages()

        assert result == [
            "[pkg-a] update available:\n- Add X",
            "[pkg-b] update available:\n- Add X",
            _UPDATE_INSTRUCTION,
        ]

    def test_plugin_messages_appended_after_tools(self) -> None:
        config = [{"name": "core", "source": "~/git/llm-prompts"}]
        plugin = {"name": "p", "source": "https://github.com/u/r.git"}
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with (
                patch("llm_prompts.setup._load_config", return_value=config),
                patch("llm_prompts.setup.read_config", return_value={}),
                patch(
                    "llm_prompts.cli._local_source_messages",
                    return_value=["[core] 1 new commit(s) available"],
                ),
                patch("llm_prompts.plugins._load_plugins", return_value=[plugin]),
                patch(
                    "llm_prompts.plugins.plugin_source_messages",
                    return_value=["[p] update available (aa -> bb)"],
                ) as mock_plugin,
            ):
                result = _collect_update_messages()

        assert result == [
            "[core] 1 new commit(s) available",
            "[p] update available (aa -> bb)",
            _UPDATE_INSTRUCTION,
        ]
        mock_plugin.assert_called_once_with(plugin, True)


class TestUpdateCommandPullsPlugins:
    def test_update_invokes_pull_plugin_sources(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources"),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False) as mock_setup,
            patch("llm_prompts.install.main", return_value=frozenset()) as mock_install,
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources") as mock_pull,
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            mock_config.return_value.exists.return_value = False
            main()

        mock_pull.assert_called_once_with(set())
        mock_setup.assert_not_called()
        mock_install.assert_called_once_with(["kiro"], size_baseline={}, verbose=False)

    def test_update_holds_a_source_that_fails_to_sync_and_updates_the_rest(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        core, other = tmp_path / "core", tmp_path / "other"
        for clone in (core, other):
            (clone / ".git").mkdir(parents=True)
        fake_subprocess.on("fetch", returncode=1, stderr="network down", repo=core)
        fake_subprocess.on("rev-list", "--count", stdout="0\n")
        config = [
            {"name": "core", "source": str(core)},
            {"name": "other", "source": str(other)},
        ]

        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False) as mock_setup,
            patch("llm_prompts.install.main", return_value=None) as mock_install,
            patch("llm_prompts.plugins.pull_plugin_sources") as mock_pull,
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            mock_config.return_value.exists.return_value = True
            mock_pull.return_value = {"p": "source_merge_failed"}
            assert run_capturing_exit(main) == cli.PARTIAL_UPDATE_EXIT

        mock_pull.assert_called_once()
        mock_setup.assert_called_once_with(
            force_reinstall=None,
            hold={"core"},
            held={"core": "source_fetch_failed", "plugin:p": "source_merge_failed"},
        )
        mock_install.assert_called_once()
        assert (
            "Updated except: core (could not fetch upstream), "
            "plugin:p (could not merge upstream)"
        ) in capsys.readouterr().out

    def test_update_reports_the_held_sources_when_setup_then_fails(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        core = tmp_path / "core"
        (core / ".git").mkdir(parents=True)
        fake_subprocess.on("fetch", returncode=1, stderr="network down", repo=core)
        fake_subprocess.on("rev-list", "--count", stdout="0\n")

        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch(
                "llm_prompts.setup._load_config",
                return_value=[{"name": "core", "source": str(core)}],
            ),
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", side_effect=RuntimeError("boom")),
            patch("llm_prompts.plugins.pull_plugin_sources", return_value={}),
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            mock_config.return_value.exists.return_value = True
            with pytest.raises(RuntimeError):
                main()

        assert "Updated except: core (could not fetch upstream)" in (
            capsys.readouterr().out
        )

    def test_update_verbose_flag_reaches_the_install(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update", "--verbose"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources"),
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()) as mock_install,
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            main()

        mock_install.assert_called_once_with(["kiro"], size_baseline={}, verbose=True)

    def test_update_reports_the_update_check_before_pulling_sources(self) -> None:
        order = MagicMock()
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._print_update_status") as mock_status,
            patch(
                "llm_prompts.cli._pull_local_sources", return_value=set()
            ) as mock_pull,
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            order.attach_mock(mock_status, "status")
            order.attach_mock(mock_pull, "pull")
            mock_config.return_value.exists.return_value = False
            main()

        assert order.mock_calls == [call.status(), call.pull({}, set(), {})]

    def test_update_skips_agents_no_longer_supported(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"cline": {"files": []}, "kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources"),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()) as mock_install,
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            mock_config.return_value.exists.return_value = False
            main()

        mock_install.assert_called_once_with(["kiro"], size_baseline={}, verbose=False)

    def test_update_runs_setup_with_stale_tools(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources"),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch(
                "llm_prompts.setup.detect_stale_local_tools",
                return_value={"cline-hooks"},
            ),
            patch("llm_prompts.setup.run_setup", return_value=False) as mock_setup,
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
        ):
            mock_config.return_value.exists.return_value = True
            main()

        mock_setup.assert_called_once_with(
            force_reinstall={"cline-hooks"}, hold=set(), held={}
        )

    def test_update_runs_setup_whenever_the_config_exists(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources"),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False) as mock_setup,
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
        ):
            mock_config.return_value.exists.return_value = True
            main()

        mock_setup.assert_called_once_with(force_reinstall=None, hold=set(), held={})

    def test_update_passes_held_tools_and_plugins_on_separately(self) -> None:
        argv = ["llm-prompts", "update", "--hold=core", "--hold=plugin:core"]
        with (
            patch("sys.argv", argv),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources") as mock_pull,
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False) as mock_setup,
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources") as mock_plugins,
        ):
            mock_config.return_value.exists.return_value = True
            main()

        mock_pull.assert_called_once_with({}, {"core"}, {})
        mock_plugins.assert_called_once_with({"core"})
        mock_setup.assert_called_once_with(force_reinstall=None, hold={"core"}, held={})


class TestUpdateReexecsAfterUpgradingItself:
    def test_upgrade_restarts_update_and_the_restart_resumes_from_the_passed_state(
        self,
    ) -> None:
        baseline = {Path("/synthetic/rule.md"): "digest"}

        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value={"core"}),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=True),
            patch("llm_prompts.install.main", return_value=False) as mock_install,
            patch("llm_prompts.cli._reconfigure_agents"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.size_guard.snapshot_sources", return_value=baseline),
            patch("os.execvp", side_effect=SystemExit) as mock_exec,
            patch.dict("os.environ"),
        ):
            mock_config.return_value.exists.return_value = True
            with pytest.raises(SystemExit):
                main()
            main()

        mock_exec.assert_called_once_with("llm-prompts", ["llm-prompts", "update"])
        mock_install.assert_called_once_with(
            ["kiro"], size_baseline=baseline, verbose=False
        )


class TestAutoMigrateMemoryDb:
    def test_runs_migrate_db_under_utils(self, fake_subprocess: FakeSubprocess) -> None:
        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _auto_migrate_memory_db()

        assert fake_subprocess.commands == [
            ["/usr/local/bin/mcp-memory", "utils", "migrate-db"]
        ]

    def test_falls_back_to_the_top_level_command_when_the_binary_has_no_utils_group(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on_match(lambda argv: "utils" in argv, returncode=2)

        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _auto_migrate_memory_db()

        assert fake_subprocess.commands[-1] == [
            "/usr/local/bin/mcp-memory",
            "migrate-db",
        ]

    def test_an_old_binarys_usage_error_is_not_printed(
        self, fake_subprocess: FakeSubprocess, capsys: pytest.CaptureFixture[str]
    ) -> None:
        def run_like_a_terminal(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str] | None:
            if "utils" not in argv:
                return None
            if not kwargs.get("capture_output"):
                print("usage: mcp-memory: invalid choice 'utils'", file=sys.stderr)
            return subprocess.CompletedProcess(
                argv, 2, "", "usage: mcp-memory: invalid choice 'utils'"
            )

        fake_subprocess.on("/usr/local/bin/mcp-memory", side_effect=run_like_a_terminal)

        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _auto_migrate_memory_db()

        assert capsys.readouterr().err == ""

    def test_a_real_migrate_error_is_printed(
        self, fake_subprocess: FakeSubprocess, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake_subprocess.on(
            "/usr/local/bin/mcp-memory", returncode=1, stderr="database is locked"
        )

        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _auto_migrate_memory_db()

        assert "database is locked" in capsys.readouterr().err


class TestFlushMemoryTelemetry:
    def test_runs_telemetry_flush_via_the_mcp_memory_binary(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _flush_memory_telemetry()

        assert fake_subprocess.calls == [
            (
                ["/usr/local/bin/mcp-memory", "utils", "telemetry-flush"],
                {"check": False, "capture_output": True, "text": True, "timeout": ANY},
            )
        ]

    def test_does_nothing_when_the_binary_is_not_installed(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        with patch("shutil.which", return_value=None):
            _flush_memory_telemetry()

        assert fake_subprocess.calls == []

    @pytest.mark.parametrize(
        "failure",
        [subprocess.TimeoutExpired("mcp-memory", 1), FileNotFoundError("mcp-memory")],
    )
    def test_a_failed_flush_does_not_stop_the_update(
        self,
        fake_subprocess: FakeSubprocess,
        capsys: pytest.CaptureFixture[str],
        failure: BaseException,
    ) -> None:
        fake_subprocess.on("/usr/local/bin/mcp-memory", side_effect=failure)

        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _flush_memory_telemetry()

        assert "telemetry" in capsys.readouterr().err

    def test_a_nonzero_flush_exit_warns_without_stopping_the_update(
        self,
        fake_subprocess: FakeSubprocess,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake_subprocess.on(
            "/usr/local/bin/mcp-memory", returncode=1, stderr="server unreachable"
        )

        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _flush_memory_telemetry()

        error = capsys.readouterr().err
        assert "telemetry" in error
        assert "server unreachable" in error

    def test_skips_silently_when_the_binary_has_no_utils_group(
        self,
        fake_subprocess: FakeSubprocess,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake_subprocess.on("/usr/local/bin/mcp-memory", returncode=2)

        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _flush_memory_telemetry()

        assert capsys.readouterr().err == ""

    def test_update_flushes_before_restarting_the_memory_service(
        self,
    ) -> None:
        order: list[str] = []
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch(
                "llm_prompts.cli._flush_memory_telemetry",
                side_effect=lambda: order.append("flush"),
            ),
            patch(
                "llm_prompts.cli._restart_memory_service",
                side_effect=lambda: order.append("restart"),
            ),
            patch("llm_prompts.cli._auto_migrate_memory_db"),
            patch("llm_prompts.cli._reconfigure_agents"),
            patch(
                "llm_prompts.setup.detect_changed_configured_tools",
                return_value={"mcp-memory"},
            ),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            mock_config.return_value.exists.return_value = True
            main()

        assert order == ["flush", "restart"]

    def test_update_skips_the_flush_when_memory_is_unchanged(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._flush_memory_telemetry") as flush,
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.cli._auto_migrate_memory_db"),
            patch("llm_prompts.cli._reconfigure_agents"),
            patch(
                "llm_prompts.setup.detect_changed_configured_tools",
                return_value=set(),
            ),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.size_guard.snapshot_sources", return_value={}),
        ):
            mock_config.return_value.exists.return_value = True
            main()

        flush.assert_not_called()


class TestRestartMemoryService:
    def test_restarts_via_the_mcp_memory_binary(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _restart_memory_service()

        assert fake_subprocess.calls == [
            (["/usr/local/bin/mcp-memory", "restart"], {"check": False})
        ]

    def test_prints_nothing_itself(
        self, fake_subprocess: FakeSubprocess, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch("shutil.which", return_value="/usr/local/bin/mcp-memory"):
            _restart_memory_service()

        assert capsys.readouterr().out == ""

    def test_restarts_via_the_user_wide_binary_not_the_venv_one(
        self,
        fake_subprocess: FakeSubprocess,
        venv_and_user_bins: tuple[Path, Path],
    ) -> None:
        _, user_bin = venv_and_user_bins

        _restart_memory_service()

        assert fake_subprocess.commands == [[str(user_bin / "mcp-memory"), "restart"]]

    def test_does_nothing_when_the_binary_is_not_installed(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        with patch("shutil.which", return_value=None):
            _restart_memory_service()

        assert fake_subprocess.calls == []


class TestUpdateRestartsMemoryOnlyWhenItChanged:
    def _run_update(self, changed: set[str]) -> tuple[MagicMock, MagicMock]:
        """Run `llm-prompts update` with the given set of changed sources.

        Returns:
            The patched db-migration and service-restart mocks.
        """
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=changed),
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._auto_migrate_memory_db") as mock_migrate,
            patch("llm_prompts.cli._restart_memory_service") as mock_restart,
            patch("llm_prompts.plugins.pull_plugin_sources"),
        ):
            main()
        return mock_migrate, mock_restart

    def test_unrelated_source_change_leaves_the_service_running(self) -> None:
        _, restart = self._run_update({"cline-hooks"})
        restart.assert_not_called()

    def test_memory_source_change_restarts_the_service(self) -> None:
        _, restart = self._run_update({"cline-hooks", "mcp-memory"})
        restart.assert_called_once_with()

    def test_reinstalled_remote_memory_restarts_the_service(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch(
                "llm_prompts.cli._get_installed_dist",
                side_effect=[
                    (Path("env"), "hookscommit"),
                    (Path("env"), "oldcommit"),
                    (Path("env"), "hookscommit"),
                    (Path("env"), "newcommit"),
                ],
            ),
            patch("llm_prompts.cli._auto_migrate_memory_db"),
            patch("llm_prompts.cli._restart_memory_service") as mock_restart,
            patch("llm_prompts.plugins.pull_plugin_sources"),
        ):
            mock_config.return_value.exists.return_value = True
            main()

        mock_restart.assert_called_once_with()


class TestUpdateReconfiguresOnlyAfterASuccessfulPull:
    def _run_update(
        self,
        changed: set[str],
        removed_envs: AbstractSet[str] = frozenset(),
        local_changes: AbstractSet[str] = frozenset(),
    ) -> dict[str, MagicMock]:
        """Run `llm-prompts update` with the given changed sources, removed tool envs and changed local checkouts.

        Returns:
            The patched post-install configuration mocks, keyed by name.
        """
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={
                    "claude-code": {"files": []},
                    "codex": {"files": []},
                    "opencode": {"files": []},
                    "pi": {"files": []},
                },
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=changed),
            patch(
                "llm_prompts.setup.detect_changed_configured_tools",
                return_value=set(local_changes),
            ),
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=frozenset()),
            patch("llm_prompts.cli._get_installed_dist", return_value=None),
            patch(
                "llm_prompts.cli._standalone_tool_envs",
                side_effect=[set(removed_envs), set()],
            ),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.install.try_install_hooks_claude_code") as hooks,
            patch("llm_prompts.install.try_install_memory_claude_code") as memory,
            patch("llm_prompts.install.try_allow_update_claude_code") as allow,
            patch(
                "llm_prompts.install.try_enable_task_tools_claude_code"
            ) as task_tools,
            patch("llm_prompts.install.try_install_memory_codex") as codex,
            patch("llm_prompts.install.try_install_memory_pi") as pi_memory,
            patch("llm_prompts.install.try_install_memory_opencode") as opencode_memory,
            patch("llm_prompts.install.try_install_hooks_opencode") as opencode_hooks,
            patch("llm_prompts.cli._auto_migrate_memory_db") as migrate,
        ):
            main()
        return {
            "task_tools": task_tools,
            "opencode_hooks": opencode_hooks,
            "hooks": hooks,
            "memory": memory,
            "allow": allow,
            "codex": codex,
            "pi_memory": pi_memory,
            "opencode_memory": opencode_memory,
            "migrate": migrate,
        }

    def test_nothing_pulled_leaves_every_agent_config_untouched(self) -> None:
        mocks = self._run_update(set())
        for name, mock in mocks.items():
            if name != "task_tools":
                mock.assert_not_called()

    def test_every_update_enables_the_claude_code_task_tools(self) -> None:
        mocks = self._run_update(set())
        mocks["task_tools"].assert_called_once_with()

    def test_a_pulled_source_reconfigures_the_agents(self) -> None:
        mocks = self._run_update({"cline-hooks"})
        mocks["hooks"].assert_called_once_with()
        mocks["opencode_hooks"].assert_called_once_with()
        mocks["allow"].assert_called_once_with()

    def test_memory_config_and_db_wait_for_a_memory_change(self) -> None:
        mocks = self._run_update({"cline-hooks"})
        mocks["memory"].assert_not_called()
        mocks["codex"].assert_not_called()
        mocks["pi_memory"].assert_not_called()
        mocks["opencode_memory"].assert_not_called()
        mocks["migrate"].assert_not_called()

    def test_a_memory_change_reconfigures_memory_and_migrates_the_db(self) -> None:
        mocks = self._run_update({"mcp-memory"})
        mocks["memory"].assert_called_once_with()
        mocks["codex"].assert_called_once_with()
        mocks["pi_memory"].assert_called_once_with()
        mocks["opencode_memory"].assert_called_once_with()
        mocks["migrate"].assert_called_once_with()

    def test_a_local_memory_checkout_change_reconfigures_memory_and_migrates_the_db(
        self,
    ) -> None:
        mocks = self._run_update(set(), local_changes={"mcp-memory"})
        mocks["memory"].assert_called_once_with()
        mocks["codex"].assert_called_once_with()
        mocks["pi_memory"].assert_called_once_with()
        mocks["migrate"].assert_called_once_with()

    def test_setup_removing_the_hooks_env_reconfigures_hooks(self) -> None:
        mocks = self._run_update(set(), removed_envs={"cline-hooks"})
        mocks["hooks"].assert_called_once_with()
        mocks["memory"].assert_not_called()

    def test_setup_removing_the_memory_env_reconfigures_memory(self) -> None:
        mocks = self._run_update(set(), removed_envs={"mcp-memory"})
        mocks["memory"].assert_called_once_with()
        mocks["migrate"].assert_called_once_with()

    def test_setup_command_reconfigures_agents_after_removing_a_tool_env(self) -> None:
        manifest: dict[str, object] = {"claude-code": {"files": []}}
        with (
            patch("sys.argv", ["llm-prompts", "setup"]),
            patch("llm_prompts.setup.run_setup", return_value=True),
            patch(
                "llm_prompts.cli._standalone_tool_envs",
                side_effect=[{"cline-hooks"}, set()],
            ),
            patch("llm_prompts.manifest.read_manifest", return_value=manifest),
            patch("llm_prompts.cli._reconfigure_agents") as reconfigure,
        ):
            main()
        reconfigure.assert_called_once_with(manifest, memory_changed=False)

    def test_a_cline_hooks_reinstall_via_run_setup_reconfigures_agents_but_not_memory(
        self,
    ) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={
                    "claude-code": {"files": []},
                    "codex": {"files": []},
                    "pi": {"files": []},
                },
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=False),
            patch(
                "llm_prompts.cli._get_installed_dist",
                side_effect=[
                    (Path("env"), "oldhooks"),
                    (Path("env"), "memcommit"),
                    (Path("env"), "newhooks"),
                    (Path("env"), "memcommit"),
                ],
            ),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.install.try_install_hooks_claude_code") as hooks,
            patch("llm_prompts.install.try_install_memory_claude_code") as memory,
            patch("llm_prompts.install.try_allow_update_claude_code") as allow,
            patch("llm_prompts.install.try_install_memory_codex") as codex,
            patch("llm_prompts.install.try_install_memory_pi") as pi_memory,
            patch("llm_prompts.cli._auto_migrate_memory_db") as migrate,
            patch("llm_prompts.cli._restart_memory_service") as restart,
        ):
            mock_config.return_value.exists.return_value = True
            main()

        hooks.assert_called_once_with()
        allow.assert_called_once_with()
        memory.assert_not_called()
        codex.assert_not_called()
        pi_memory.assert_not_called()
        migrate.assert_not_called()
        restart.assert_not_called()

    def test_a_tool_moving_into_the_shared_env_at_the_same_commit_reconfigures_agents(
        self, tmp_path: Path
    ) -> None:
        uv_tools = tmp_path / ".local" / "share" / "uv" / "tools"

        def install_tool(env: str) -> None:
            dist_info = (
                uv_tools / env / "lib" / "site-packages" / "my_tool-0.1.0.dist-info"
            )
            dist_info.mkdir(parents=True)
            (dist_info / "direct_url.json").write_text(
                json.dumps({"vcs_info": {"commit_id": "samecommit"}})
            )

        def move_into_shared_env(
            force_reinstall: set[str] | None, hold: set[str], held: dict[str, str]
        ) -> None:
            install_tool("llm-prompts")
            next((uv_tools / "my-tool").rglob("direct_url.json")).unlink()

        install_tool("my-tool")
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"claude-code": {"files": []}},
            ),
            patch("llm_prompts.cli.Path.home", return_value=tmp_path),
            patch("llm_prompts.cli._RUN_SETUP_TRACKED_TOOLS", ("my-tool",)),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", side_effect=move_into_shared_env),
            patch("llm_prompts.install.main", return_value=False),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.install.try_install_hooks_claude_code") as hooks,
            patch("llm_prompts.install.try_allow_update_claude_code"),
        ):
            mock_config.return_value.exists.return_value = True
            main()

        hooks.assert_called_once_with()

    def test_no_installed_commit_change_via_run_setup_skips_reconfigure(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={
                    "claude-code": {"files": []},
                    "codex": {"files": []},
                    "pi": {"files": []},
                },
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=False),
            patch(
                "llm_prompts.cli._get_installed_dist",
                side_effect=[
                    (Path("env"), "memcommit"),
                    (Path("env"), "hookscommit"),
                    (Path("env"), "memcommit"),
                    (Path("env"), "hookscommit"),
                ],
            ),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.install.try_install_hooks_claude_code") as hooks,
            patch("llm_prompts.install.try_install_memory_claude_code") as memory,
            patch("llm_prompts.install.try_allow_update_claude_code") as allow,
            patch("llm_prompts.install.try_install_memory_codex") as codex,
            patch("llm_prompts.install.try_install_memory_pi") as pi_memory,
            patch("llm_prompts.cli._auto_migrate_memory_db") as migrate,
            patch("llm_prompts.cli._restart_memory_service") as restart,
        ):
            mock_config.return_value.exists.return_value = True
            main()

        for mock in (
            hooks,
            memory,
            allow,
            codex,
            pi_memory,
            migrate,
            restart,
        ):
            mock.assert_not_called()


class TestInstallSizeGuardSkipExitCode:
    def _run_install(
        self, size_guard_failed: bool
    ) -> tuple[int | str | None, dict[str, MagicMock]]:
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "install", "claude-code", "--no-update"],
            ),
            patch("llm_prompts.install.main", return_value=size_guard_failed),
            patch("llm_prompts.install.try_install_hooks_claude_code") as hooks,
            patch("llm_prompts.install.try_install_memory_claude_code") as memory,
            patch("llm_prompts.install.try_allow_update_claude_code") as allow,
        ):
            result = run_capturing_exit(main)
        return result, {"hooks": hooks, "memory": memory, "allow": allow}

    def test_skip_exits_with_code_1(self) -> None:
        exit_code, _ = self._run_install(True)
        assert exit_code == 1

    def test_skip_still_runs_post_install_steps(self) -> None:
        exit_code, mocks = self._run_install(True)
        assert exit_code == 1
        mocks["hooks"].assert_called_once_with()
        mocks["memory"].assert_called_once_with()
        mocks["allow"].assert_called_once_with()

    def test_no_skip_exits_with_code_0(self) -> None:
        exit_code, _ = self._run_install(False)
        assert exit_code in (0, None)


class TestUpdateSizeGuardSkipExitCode:
    def _run_update(
        self, size_guard_failed: str | bool, changed: set[str]
    ) -> tuple[int | str | None, dict[str, MagicMock]]:
        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"claude-code": {"files": []}, "pi": {"files": []}},
            ),
            patch("llm_prompts.cli._pull_local_sources", return_value=changed),
            patch("llm_prompts.setup.detect_stale_local_tools", return_value=set()),
            patch("llm_prompts.setup.run_setup", return_value=False),
            patch("llm_prompts.install.main", return_value=size_guard_failed),
            patch("llm_prompts.cli._get_installed_dist", return_value=None),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.plugins.pull_plugin_sources"),
            patch("llm_prompts.install.try_install_hooks_claude_code") as hooks,
            patch("llm_prompts.install.try_install_memory_claude_code") as memory,
            patch("llm_prompts.install.try_allow_update_claude_code") as allow,
            patch("llm_prompts.install.try_install_memory_codex") as codex,
            patch("llm_prompts.install.try_install_memory_pi") as pi_memory,
            patch("llm_prompts.cli._auto_migrate_memory_db") as migrate,
        ):
            result = run_capturing_exit(main)
        return result, {
            "hooks": hooks,
            "memory": memory,
            "allow": allow,
            "codex": codex,
            "pi_memory": pi_memory,
            "migrate": migrate,
        }

    def test_skip_keeps_the_installed_copies_and_exits_partial(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        exit_code, _ = self._run_update("size_guard_failed", set())
        assert exit_code == cli.PARTIAL_UPDATE_EXIT
        assert (
            "Updated except: prompts (a prompt is over its size limit)"
            in capsys.readouterr().out
        )

    def test_skip_still_runs_post_install_steps(self) -> None:
        exit_code, mocks = self._run_update("size_guard_failed", {"cline-hooks"})
        assert exit_code == cli.PARTIAL_UPDATE_EXIT
        mocks["hooks"].assert_called_once_with()
        mocks["allow"].assert_called_once_with()

    def test_no_skip_exits_with_code_0(self) -> None:
        exit_code, _ = self._run_update(False, set())
        assert exit_code is None


class TestCollectSourcesOverlayPrecedence:
    def test_overlay_skill_wins_name_collision(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base_skill = base / "shared" / "skills" / "collide"
        base_skill.mkdir(parents=True)
        (base_skill / "SKILL.md").write_text("BASE\n")

        overlay = tmp_path / "overlay"
        overlay_skill = overlay / "shared" / "skills" / "collide"
        overlay_skill.mkdir(parents=True)
        (overlay_skill / "SKILL.md").write_text("OVERLAY\n")

        with (
            patch("llm_prompts.cli._get_root_dir", return_value=base),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay],
            ),
        ):
            sources = _collect_sources("claude-code")

        assert sources["skills/collide"].read_text() == "OVERLAY\n"

    def test_overlay_agent_wins_name_collision(self, tmp_path: Path) -> None:
        base = tmp_path / "base"
        base_agents = base / "claude-code" / "agents"
        base_agents.mkdir(parents=True)
        (base_agents / "collide.md").write_text("BASE\n")

        overlay = tmp_path / "overlay"
        overlay_agents = overlay / "claude-code" / "agents"
        overlay_agents.mkdir(parents=True)
        (overlay_agents / "collide.md").write_text("OVERLAY\n")

        with (
            patch("llm_prompts.cli._get_root_dir", return_value=base),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay],
            ),
        ):
            sources = _collect_sources("claude-code")

        assert sources["agents/collide.md"].read_text() == "OVERLAY\n"

    def test_last_overlay_wins_for_extensions(self, tmp_path: Path) -> None:
        dirs = [tmp_path / "base", tmp_path / "overlay"]
        for root in dirs:
            (root / "pi" / "extensions").mkdir(parents=True)
            (root / "pi" / "extensions" / "e.ts").write_text(root.name)
        with (
            patch("llm_prompts.cli._get_root_dir", return_value=dirs[0]),
            patch("llm_prompts.install._discover_overlay_paths", return_value=dirs[1:]),
        ):
            assert _collect_sources("pi")["extensions/e.ts"].read_text() == "overlay"


class TestDetectStaleLocalTools:
    def _write_tool(self, tmp_path: Path, name: str, content: str) -> dict[str, str]:
        repo = tmp_path / name
        repo.mkdir()
        (repo / "pyproject.toml").write_text(content)
        return {"name": name, "source": str(repo)}

    def test_no_config_returns_empty(self, tmp_path: Path) -> None:
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = False
            assert detect_stale_local_tools() == set()

    def test_no_stamp_file_returns_empty(self, tmp_path: Path) -> None:
        tool = self._write_tool(tmp_path, "core", "[project]\nname='core'\n")
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=[tool]),
            patch(
                "llm_prompts.setup._pyproject_stamp_path",
                return_value=tmp_path / "stamp.json",
            ),
        ):
            mock_config.return_value.exists.return_value = True
            assert detect_stale_local_tools() == set()

    def test_matching_hash_is_not_stale(self, tmp_path: Path) -> None:
        tool = self._write_tool(tmp_path, "core", "[project]\nname='core'\n")
        stamp = tmp_path / "stamp.json"
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=[tool]),
            patch("llm_prompts.setup._pyproject_stamp_path", return_value=stamp),
        ):
            mock_config.return_value.exists.return_value = True
            write_pyproject_stamp()
            assert detect_stale_local_tools() == set()

    def test_mismatched_hash_is_stale(self, tmp_path: Path) -> None:
        tool = self._write_tool(tmp_path, "core", "[project]\nname='core'\n")
        stamp = tmp_path / "stamp.json"
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=[tool]),
            patch("llm_prompts.setup._pyproject_stamp_path", return_value=stamp),
        ):
            mock_config.return_value.exists.return_value = True
            write_pyproject_stamp()
            (tmp_path / "core" / "pyproject.toml").write_text("[project]\nname='x'\n")
            assert detect_stale_local_tools() == {"core"}

    def test_tool_missing_from_stamp_is_stale(self, tmp_path: Path) -> None:
        first = self._write_tool(tmp_path, "core", "[project]\nname='core'\n")
        stamp = tmp_path / "stamp.json"
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._pyproject_stamp_path", return_value=stamp),
        ):
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=[first]):
                write_pyproject_stamp()
            second = self._write_tool(tmp_path, "hooks", "[project]\nname='hooks'\n")
            with patch("llm_prompts.setup._load_config", return_value=[first, second]):
                assert detect_stale_local_tools() == {"hooks"}


class TestWritePyprojectStamp:
    def test_round_trip(self, tmp_path: Path) -> None:
        repo = tmp_path / "core"
        repo.mkdir()
        (repo / "pyproject.toml").write_text("[project]\nname='core'\n")
        tool = {"name": "core", "source": str(repo)}
        stamp = tmp_path / "sub" / "stamp.json"
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=[tool]),
            patch("llm_prompts.setup._pyproject_stamp_path", return_value=stamp),
        ):
            mock_config.return_value.exists.return_value = True
            write_pyproject_stamp()
            recorded = json.loads(stamp.read_text())
            assert set(recorded) == {"core"}
            assert detect_stale_local_tools() == set()


class TestRunSetupForceReinstall:
    def _run(
        self,
        fake_subprocess: FakeSubprocess,
        members: list[str],
        force_reinstall: set[str],
    ) -> list[list[str]]:
        env = SharedEnv("core", ["uv", "install"], ["uv", "upgrade"], members, [])
        with (
            patch("llm_prompts.setup._load_config", return_value=[]),
            patch("llm_prompts.setup._validate_paths", return_value=[]),
            patch("llm_prompts.setup._require_uv"),
            patch("llm_prompts.setup._build_commands", return_value=env),
            patch("llm_prompts.setup._has_drifted", return_value=False),
            patch("llm_prompts.setup._startup_problem", return_value=None),
            patch("llm_prompts.setup._remove_member_envs", return_value=False),
            patch("llm_prompts.setup.write_pyproject_stamp"),
            patch("llm_prompts.setup.write_checkout_stamp"),
        ):
            run_setup(force_reinstall=force_reinstall)
        return fake_subprocess.commands

    def test_forced_core_skips_upgrade(self, fake_subprocess: FakeSubprocess) -> None:
        calls = self._run(fake_subprocess, [], {"core"})
        assert calls == [["uv", "install"]]

    def test_stale_member_forces_the_shared_env(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        calls = self._run(fake_subprocess, ["hooks"], {"hooks"})
        assert calls == [["uv", "install"]]

    def test_unforced_core_uses_upgrade(self, fake_subprocess: FakeSubprocess) -> None:
        calls = self._run(fake_subprocess, [], {"other"})
        assert calls == [["uv", "upgrade"]]


class TestCheckForUpdates:
    def test_prints_sentinel_when_no_messages(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            result = _check_for_updates()
        assert result is False
        assert capsys.readouterr().out == "All tools are up to date.\n"

    def test_prints_each_message_no_sentinel(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch("llm_prompts.cli._collect_update_messages", return_value=["a", "b"]):
            result = _check_for_updates()
        assert result is True
        assert capsys.readouterr().out == "a\nb\n"


class TestPrintUpdateStatus:
    def test_lists_updates_without_agent_instruction(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch(
            "llm_prompts.cli._collect_update_messages",
            return_value=["[a] update available", _UPDATE_INSTRUCTION],
        ):
            _print_update_status()
        assert capsys.readouterr().out == (
            "Checking for updates...\n[a] update available\n"
        )

    def test_reports_no_updates(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch("llm_prompts.cli._collect_update_messages", return_value=[]):
            _print_update_status()
        assert capsys.readouterr().out == "Checking for updates...\nNo updates found.\n"

    def test_a_failing_check_does_not_stop_the_update(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with patch(
            "llm_prompts.cli._collect_update_messages",
            side_effect=RuntimeError("no config"),
        ):
            _print_update_status()
        assert "[status unavailable: no config]" in capsys.readouterr().out


class TestSizeGuardRoots:
    def test_includes_own_root_and_discovered_overlays(self, tmp_path: Path) -> None:
        own_root = tmp_path / "own"
        overlay_root = tmp_path / "overlay"
        with (
            patch("llm_prompts.cli._get_root_dir", return_value=own_root),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay_root],
            ),
        ):
            roots = _size_guard_roots()
        assert roots == [own_root, overlay_root]


class TestPrintParkedState:
    def test_no_artifacts_over_final_prints_nothing(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        artifact = Artifact(RULE_BYTES, "claude-code", "a.md", 10, Path("a.md"))
        _print_parked_state([artifact])
        assert capsys.readouterr().out == ""

    def test_over_final_artifacts_grouped_by_metric(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        final = FINALS[RULE_BYTES]
        artifacts = [
            Artifact(RULE_BYTES, "claude-code", "a.md", final + 100, Path("a.md")),
            Artifact(RULE_BYTES, "claude-code", "b.md", final + 5_000, Path("b.md")),
        ]
        _print_parked_state(artifacts)
        out = capsys.readouterr().out
        assert f"current {final + 5_000:,}" in out
        assert f"final {final:,}" in out
        assert "2 files awaiting compression" in out


class TestRunSizeCheck:
    def test_clean_tree_passes_and_exits_zero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = tmp_path / "root"
        (root / "shared" / "rules").mkdir(parents=True)
        (root / "shared" / "rules" / "a.md").write_text("# A\n", encoding="utf-8")
        for target in CHECKED_TARGETS:
            target_dir = root / target
            target_dir.mkdir(parents=True)
            (target_dir / "vars.json").write_text("{}", encoding="utf-8")

        with patch("llm_prompts.cli._size_guard_roots", return_value=[root]):
            _run_size_check()

        assert "All prompt-size checks passed." in capsys.readouterr().out

    def test_oversized_artifact_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = tmp_path / "root"
        (root / "shared" / "rules").mkdir(parents=True)
        (root / "shared" / "rules" / "big.md").write_text(
            "x " * FINALS[RULE_BYTES], encoding="utf-8"
        )
        for target in CHECKED_TARGETS:
            target_dir = root / target
            target_dir.mkdir(parents=True)
            (target_dir / "vars.json").write_text("{}", encoding="utf-8")

        with (
            patch("llm_prompts.cli._size_guard_roots", return_value=[root]),
            pytest.raises(SystemExit) as exc_info,
        ):
            _run_size_check()

        assert exc_info.value.code == 1
        assert "big.md" in capsys.readouterr().out

    def test_stale_allowance_prints_on_a_passing_run(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = tmp_path / "root"
        (root / "shared" / "rules").mkdir(parents=True)
        (root / "shared" / "rules" / "a.md").write_text("# A\n", encoding="utf-8")
        for target in CHECKED_TARGETS:
            target_dir = root / target
            target_dir.mkdir(parents=True)
            (target_dir / "vars.json").write_text("{}", encoding="utf-8")
        (root / ALLOWANCES_FILENAME).write_text(
            json.dumps({RULE_BYTES: {"nonexistent.md": 1_000}}), encoding="utf-8"
        )

        with patch("llm_prompts.cli._size_guard_roots", return_value=[root]):
            _run_size_check()

        assert "nonexistent.md" in capsys.readouterr().out

    def test_declaration_error_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        root = tmp_path / "root"
        (root / "shared" / "rules").mkdir(parents=True)
        (root / "shared" / "rules" / "a.md").write_text("# A\n", encoding="utf-8")
        for target in CHECKED_TARGETS:
            target_dir = root / target
            target_dir.mkdir(parents=True)
            (target_dir / "vars.json").write_text("{}", encoding="utf-8")
        (root / ALLOWANCES_FILENAME).write_text(
            json.dumps({"not_a_metric": {"a": 1}}), encoding="utf-8"
        )

        with (
            patch("llm_prompts.cli._size_guard_roots", return_value=[root]),
            pytest.raises(SystemExit) as exc_info,
        ):
            _run_size_check()

        assert exc_info.value.code == 1
        assert "not_a_metric" in capsys.readouterr().out


class TestRunExtensionFactoryCheck:
    def test_extension_without_default_factory_is_listed_and_exits_nonzero(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        extensions = tmp_path / "pi" / "extensions"
        extensions.mkdir(parents=True)
        (extensions / "good.ts").write_text(
            "// Summary.\nexport default function () {}\n"
        )
        (extensions / "bad.ts").write_text("export function factory() {}\n")
        (extensions / "bare.ts").write_text("export default function () {}\n")

        with (
            patch("llm_prompts.cli._size_guard_roots", return_value=[tmp_path]),
            pytest.raises(SystemExit) as exc_info,
        ):
            _run_extension_factory_check()

        assert exc_info.value.code == 1
        out = capsys.readouterr().out
        assert "bad.ts: no default factory function" in out
        assert "bare.ts: missing summary header" in out
        assert "good.ts" not in out

    def test_all_extensions_with_default_factory_passes(self, tmp_path: Path) -> None:
        extensions = tmp_path / "pi" / "extensions"
        extensions.mkdir(parents=True)
        (extensions / "good.ts").write_text(
            "// Summary.\nexport default function () {}\n"
        )

        with patch("llm_prompts.cli._size_guard_roots", return_value=[tmp_path]):
            _run_extension_factory_check()


class TestCheckSubcommand:
    def test_check_dispatches_to_run_size_check(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "check"]),
            patch("llm_prompts.cli._run_size_check") as mock_check,
            patch("llm_prompts.cli._run_extension_factory_check"),
        ):
            main()
        mock_check.assert_called_once_with()

    def test_check_dispatches_to_run_extension_factory_check(self) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "check"]),
            patch("llm_prompts.cli._run_size_check"),
            patch("llm_prompts.cli._run_extension_factory_check") as mock_check,
        ):
            main()
        mock_check.assert_called_once_with()


class TestVersionFlag:
    def test_version_prints_the_installed_version_without_plugins_or_subprocesses(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "--version"]),
            patch("subprocess.run", side_effect=AssertionError) as mock_run,
            patch("llm_prompts.cli.telemetry.Run.begin") as mock_begin,
            patch(
                "llm_prompts.watch.core.registry.sources", side_effect=AssertionError
            ) as mock_sources,
        ):
            exit_code = run_capturing_exit(main)
        assert exit_code == 0
        assert capsys.readouterr().out == f"llm-prompts {version('llm-prompts')}\n"
        mock_run.assert_not_called()
        mock_begin.assert_not_called()
        mock_sources.assert_not_called()


class TestSizeReportSubcommand:
    def test_size_report_prints_the_report_for_the_base_root(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch(
                "sys.argv", ["llm-prompts", "size-report", "--base-root", str(tmp_path)]
            ),
            patch(
                "llm_prompts.size_report.build_report", return_value="REPORT"
            ) as mock_report,
        ):
            main()
        mock_report.assert_called_once_with(tmp_path)
        assert capsys.readouterr().out == "REPORT\n"


class TestContributeTarget:
    def test_resolves_local_source_from_config(self, tmp_path: Path) -> None:
        (tmp_path / "src" / "pkg" / "prompts").mkdir(parents=True)
        config = [{"name": "llm-prompts", "source": str(tmp_path)}]
        with patch("llm_prompts.setup.config_path") as mock_config:
            mock_config.return_value.exists.return_value = True
            with patch("llm_prompts.setup._load_config", return_value=config):
                assert _contribute_target("llm-prompts") == (
                    tmp_path,
                    "src/pkg/prompts/",
                )

    def test_exits_when_source_is_not_local(self) -> None:
        config = [{"name": "llm-prompts", "source": "git+https://example.com/x.git"}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_target("llm-prompts")

    def test_exits_when_no_llm_prompts_entry(self) -> None:
        config = [{"name": "other-tool", "source": "/tmp/other"}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_target("llm-prompts")

    def test_exits_when_no_prompts_dir_matches(self, tmp_path: Path) -> None:
        config = [{"name": "llm-prompts", "source": str(tmp_path)}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_target("llm-prompts")

    def test_exits_when_multiple_prompts_dirs_match(self, tmp_path: Path) -> None:
        (tmp_path / "src" / "pkg_one" / "prompts").mkdir(parents=True)
        (tmp_path / "src" / "pkg_two" / "prompts").mkdir(parents=True)
        config = [{"name": "llm-prompts", "source": str(tmp_path)}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_target("llm-prompts")


class TestContributeTargets:
    def test_skips_non_local_source(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        local_repo = tmp_path / "local"
        (local_repo / "src" / "pkg" / "prompts").mkdir(parents=True)
        config = [
            {"name": "remote-tool", "source": "git+https://example.com/x.git"},
            {"name": "local-tool", "source": str(local_repo)},
        ]
        fake_subprocess.on(
            "remote", "-v", stdout="origin\thttps://github.com/user/repo.git (fetch)\n"
        )
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
        ):
            mock_config.return_value.exists.return_value = True
            targets = _contribute_targets()
        assert targets == [
            _ContributeTarget("local-tool", local_repo, "src/pkg/prompts/")
        ]

    def test_skips_repo_without_github_remote(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / "src" / "pkg" / "prompts").mkdir(parents=True)
        config = [{"name": "llm-prompts", "source": str(tmp_path)}]
        fake_subprocess.on("remote", "-v", stdout="")
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_targets()

    def test_skips_repo_with_no_prompts_dirs(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        config = [{"name": "llm-prompts", "source": str(tmp_path)}]
        fake_subprocess.on(
            "remote", "-v", stdout="origin\thttps://github.com/user/repo.git (fetch)\n"
        )
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_targets()

    def test_skips_repo_with_multiple_prompts_dirs(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / "src" / "pkg_one" / "prompts").mkdir(parents=True)
        (tmp_path / "src" / "pkg_two" / "prompts").mkdir(parents=True)
        config = [{"name": "llm-prompts", "source": str(tmp_path)}]
        fake_subprocess.on(
            "remote", "-v", stdout="origin\thttps://github.com/user/repo.git (fetch)\n"
        )
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit),
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_targets()

    def test_preserves_config_order(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        repo_b = tmp_path / "b"
        (repo_b / "src" / "pkg" / "prompts").mkdir(parents=True)
        repo_a = tmp_path / "a"
        (repo_a / "src" / "pkg" / "prompts").mkdir(parents=True)
        config = [
            {"name": "b-tool", "source": str(repo_b)},
            {"name": "a-tool", "source": str(repo_a)},
        ]
        fake_subprocess.on(
            "remote", "-v", stdout="origin\thttps://github.com/user/repo.git (fetch)\n"
        )
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
        ):
            mock_config.return_value.exists.return_value = True
            targets = _contribute_targets()
        assert [target.name for target in targets] == ["b-tool", "a-tool"]

    def test_exits_when_no_targets_qualify(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        config = [{"name": "remote-tool", "source": "git+https://example.com/x.git"}]
        with (
            patch("llm_prompts.setup.config_path") as mock_config,
            patch("llm_prompts.setup._load_config", return_value=config),
            pytest.raises(SystemExit) as exc_info,
        ):
            mock_config.return_value.exists.return_value = True
            _contribute_targets()
        assert exc_info.value.code == 1
        assert (
            "No locally-cloned GitHub tool sources with a prompts directory "
            "found in config." in capsys.readouterr().err
        )


class TestPrSubcommand:
    def test_number_and_tool_reach_run_pr(self, tmp_path: Path) -> None:
        with (
            patch(
                "sys.argv", ["llm-prompts", "pr", "7", "--tool", "a", "--tier", "agent"]
            ),
            patch(
                "llm_prompts.cli._contribute_target",
                return_value=(tmp_path, "src/pkg/prompts/"),
            ),
            patch("llm_prompts.pr.run_pr", return_value=0) as mock_pr,
        ):
            assert main() == 0
        mock_pr.assert_called_once_with(tmp_path, "src/pkg/prompts/", 7, "agent")


class TestContributeSubcommand:
    def test_list_reaches_list_targets(self, tmp_path: Path) -> None:
        targets = [_ContributeTarget("llm-prompts", tmp_path, "src/pkg/prompts/")]
        with (
            patch("sys.argv", ["llm-prompts", "contribute", "list"]),
            patch("llm_prompts.cli._contribute_targets", return_value=targets),
            patch("llm_prompts.contribute.list_targets", return_value=0) as mock_list,
        ):
            assert main() == 0
        mock_list.assert_called_once_with(targets)

    def test_sync_flags_reach_sync_targets(self, tmp_path: Path) -> None:
        targets = [_ContributeTarget("llm-prompts", tmp_path, "src/pkg/prompts/")]
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "sync", "--apply", "--rescan"],
            ),
            patch("llm_prompts.cli._get_gh_login", return_value="octocat"),
            patch("llm_prompts.cli._contribute_targets", return_value=targets),
            patch("llm_prompts.contribute.sync_targets", return_value=0) as mock_sync,
        ):
            assert main() == 0
        mock_sync.assert_called_once_with(
            targets, "octocat", SyncOptions(apply=True, rescan=True), targets
        )

    @pytest.mark.parametrize(
        ("argv", "options"),
        [
            (["--ready", "feat/x"], SyncOptions(ready="feat/x")),
            (
                ["--reviewed", "feat/x", "--reviewed", "feat/y"],
                SyncOptions(reviewed=("feat/x", "feat/y")),
            ),
            (["--why", "feat/x", "Because."], SyncOptions(why=("feat/x", "Because."))),
            (
                ["--title", "feat/x", "feat: x"],
                SyncOptions(title=("feat/x", "feat: x")),
            ),
            (
                ["--depends-on", "feat/x", "b:feat/y"],
                SyncOptions(depends_on=("feat/x", "b:feat/y")),
            ),
            (
                ["--no-depends-on", "feat/x", "b:feat/y"],
                SyncOptions(no_depends_on=("feat/x", "b:feat/y")),
            ),
        ],
    )
    def test_record_edits_make_no_gh_call_and_link_edits_see_every_tool(
        self, tmp_path: Path, argv: list[str], options: SyncOptions
    ) -> None:
        one = _ContributeTarget("a", tmp_path, "src/pkg/prompts/")
        every = [one, _ContributeTarget("b", tmp_path, "src/pkg/prompts/")]
        with (
            patch(
                "sys.argv", ["llm-prompts", "contribute", "sync", "--tool", "a", *argv]
            ),
            patch("llm_prompts.cli._get_gh_login", side_effect=AssertionError),
            patch(
                "llm_prompts.cli._contribute_target",
                return_value=(tmp_path, "src/pkg/prompts/"),
            ),
            patch("llm_prompts.cli._contribute_targets", return_value=every),
            patch("llm_prompts.contribute.sync_targets", return_value=0) as mock_sync,
        ):
            assert main() == 0
        linking = options.depends_on or options.no_depends_on
        mock_sync.assert_called_once_with(
            [one], "", options, every if linking else [one]
        )

    def test_tool_flag_selects_configured_target(self, tmp_path: Path) -> None:
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "list", "--tool", "mcp-memory"],
            ),
            patch(
                "llm_prompts.cli._contribute_target",
                return_value=(tmp_path, "src/pkg/prompts/"),
            ) as mock_target,
            patch("llm_prompts.contribute.list_targets", return_value=0),
        ):
            main()
        mock_target.assert_called_once_with("mcp-memory")

    @pytest.mark.parametrize("flag", ["--branch", "--forget", "--ready", "--local"])
    def test_record_edits_without_tool_error(self, flag: str) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "contribute", "sync", flag, "feat/x"]),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 2

    @pytest.mark.parametrize(
        "argv",
        [
            ["--ready", "feat/x", "--local", "feat/y"],
            ["--depends-on", "feat/x", "b:feat/y", "--forget", "feat/x"],
            ["--rescan", "--ready", "feat/x"],
        ],
        ids=["two-edits", "link-and-edit", "rescan-and-edit"],
    )
    def test_conflicting_record_options_error(
        self,
        fake_subprocess: FakeSubprocess,
        argv: list[str],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with (
            patch(
                "sys.argv", ["llm-prompts", "contribute", "sync", "--tool", "a", *argv]
            ),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 2
        assert "Pass only one of" in capsys.readouterr().err

    @pytest.mark.parametrize(
        "argv", [["--ready", "feat/x"], ["--rescan"]], ids=["edit", "rescan"]
    )
    def test_only_with_a_record_edit_or_rescan_errors(
        self,
        fake_subprocess: FakeSubprocess,
        argv: list[str],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "sync", "--tool", "a", "--only", "feat/y"]
                + argv,
            ),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 2
        assert "--only cannot be used with" in capsys.readouterr().err

    @pytest.mark.parametrize("flag", ["--depends-on", "--no-depends-on"])
    def test_link_edits_without_tool_error(self, flag: str) -> None:
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "sync", flag, "feat/x", "b:feat/y"],
            ),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 2

    def test_update_pr_without_tool_errors(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "contribute", "update", "--pr", "3"]),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 2
        assert "--pr requires --tool NAME." in capsys.readouterr().err

    def test_update_reaches_update_targets(self, tmp_path: Path) -> None:
        targets = [_ContributeTarget("tool-a", tmp_path / "a", "src/pkg/prompts/")]
        with (
            patch("sys.argv", ["llm-prompts", "contribute", "update", "--apply"]),
            patch("llm_prompts.cli._contribute_targets", return_value=targets),
            patch("llm_prompts.contribute.update_targets", return_value=0) as mock,
        ):
            assert main() == 0
        mock.assert_called_once_with(targets, True, (), False)

    def test_update_include_auto_merge_reaches_update_targets(
        self, tmp_path: Path
    ) -> None:
        targets = [_ContributeTarget("tool-a", tmp_path / "a", "src/pkg/prompts/")]
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "update", "--include-auto-merge"],
            ),
            patch("llm_prompts.cli._contribute_targets", return_value=targets),
            patch("llm_prompts.contribute.update_targets", return_value=0) as mock,
        ):
            assert main() == 0
        mock.assert_called_once_with(targets, False, (), True)

    def test_update_repeated_pr_flags_reach_update_targets(
        self, tmp_path: Path
    ) -> None:
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "update", "--tool", "tool-a"]
                + ["--pr", "3", "--pr", "4"],
            ),
            patch(
                "llm_prompts.cli._contribute_target",
                return_value=(tmp_path, "src/pkg/prompts/"),
            ),
            patch("llm_prompts.contribute.update_targets", return_value=0) as mock,
        ):
            assert main() == 0
        assert mock.call_args.args[1:] == (False, [3, 4], False)

    def test_ready_without_tool_errors(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch(
                "sys.argv",
                ["llm-prompts", "contribute", "ready", "3", "--tier", "agent"],
            ),
            pytest.raises(SystemExit) as exc_info,
        ):
            main()
        assert exc_info.value.code == 2
        assert "ready requires --tool NAME." in capsys.readouterr().err

    def test_ready_reaches_run_ready(self, tmp_path: Path) -> None:
        with (
            patch(
                "sys.argv",
                [
                    "llm-prompts",
                    "contribute",
                    "ready",
                    "3",
                    "--tool",
                    "tool-a",
                    "--tier",
                    "owner",
                ],
            ),
            patch(
                "llm_prompts.cli._contribute_target",
                return_value=(tmp_path, "src/pkg/prompts/"),
            ),
            patch("llm_prompts.contribute.run_ready", return_value=0) as mock,
        ):
            assert main() == 0
        mock.assert_called_once_with(tmp_path, 3, "owner")


class TestGetGhLoginWithoutGh:
    def test_delegates_to_the_github_api(self) -> None:
        with (
            patch("llm_prompts.cli.shutil.which", return_value=None),
            patch("llm_prompts.cli.github_api.login", return_value="octocat"),
        ):
            assert cli._get_gh_login() == "octocat"

    def test_api_failure_exits_with_its_stderr(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        error = subprocess.CalledProcessError(
            1, ["GET", "/x"], stderr="HTTP 401: Bad credentials"
        )
        with (
            patch("llm_prompts.cli.shutil.which", return_value=None),
            patch("llm_prompts.cli.github_api.login", side_effect=error),
            pytest.raises(SystemExit) as caught,
        ):
            cli._get_gh_login()

        assert caught.value.code == 1
        assert "HTTP 401: Bad credentials" in capsys.readouterr().err


class TestUpdateOnly:
    def test_reinstalls_only_the_mapped_source_without_pulling_or_setup(self) -> None:
        source = Path("/synthetic/rule.md")
        with (
            patch("sys.argv", ["llm-prompts", "update", "--only", "/synthetic/x.md"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"kiro": {"files": []}},
            ),
            patch("llm_prompts.install.partial_source", return_value=source),
            patch("llm_prompts.install.main", return_value=False) as mock_install,
            patch("llm_prompts.cli._pull_local_sources") as mock_pull_local,
            patch("llm_prompts.plugins.pull_plugin_sources") as mock_pull_plugins,
            patch("llm_prompts.setup.run_setup") as mock_setup,
            patch("llm_prompts.cli._reconfigure_agents") as mock_reconfigure,
        ):
            exit_code = run_capturing_exit(main)

        mock_install.assert_called_once_with(["kiro"], only=source, verbose=False)
        mock_pull_local.assert_not_called()
        mock_pull_plugins.assert_not_called()
        mock_setup.assert_not_called()
        mock_reconfigure.assert_not_called()
        assert exit_code == 0

    def test_refuses_an_unmapped_extension_instead_of_running_a_full_update(
        self,
    ) -> None:
        with (
            patch("sys.argv", ["llm-prompts", "update", "--only", "/synthetic/x.ts"]),
            patch(
                "llm_prompts.manifest.read_manifest",
                return_value={"pi": {"files": []}},
            ),
            patch("llm_prompts.install.partial_source", return_value=None),
            patch("llm_prompts.install.main") as mock_install,
            patch("llm_prompts.cli._pull_local_sources") as mock_pull_local,
        ):
            exit_code = run_capturing_exit(main)

        mock_install.assert_not_called()
        mock_pull_local.assert_not_called()
        assert "/synthetic/x.ts" in str(exit_code)


class TestInstallRoot:
    def test_root_is_passed_on_and_machine_wide_installs_are_skipped(
        self, tmp_path: Path
    ) -> None:
        argv = ["llm-prompts", "install", "pi", "--root", str(tmp_path)]
        with (
            patch("sys.argv", argv),
            patch("llm_prompts.install.main", return_value=False) as install,
            patch("llm_prompts.install.try_install_memory_pi") as memory,
        ):
            main()

        install.assert_called_once_with(["pi"], verbose=False, root=tmp_path)
        memory.assert_not_called()
