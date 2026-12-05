"""End-to-end tests that run real git against temporary repositories."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Literal

import pytest

from llm_prompts import cli
from llm_prompts.git import main_sync
from llm_prompts.hooks import remedies
from llm_prompts.tools import plugins, setup

_SCRIPT = (
    Path(__file__).parent.parent
    / "src"
    / "llm_prompts"
    / "prompts"
    / "shared"
    / "skills"
    / "git-usage"
    / "rewrite_range.py"
)


pytestmark = pytest.mark.real_io

_IDENTITY = {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_COUNT": "3",
    "GIT_CONFIG_KEY_0": "core.fsync",
    "GIT_CONFIG_VALUE_0": "none",
    "GIT_CONFIG_KEY_1": "maintenance.auto",
    "GIT_CONFIG_VALUE_1": "false",
    "GIT_CONFIG_KEY_2": "init.templateDir",
    "GIT_CONFIG_VALUE_2": "",
}


def git(repo: Path, *args: str) -> str:
    """Run real git in repo and return stdout."""
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **_IDENTITY},
    ).stdout.strip()


def commit_file(repo: Path, name: str, content: str, message: str) -> None:
    """Write a file and commit it."""
    is_new = not (repo / name).exists()
    (repo / name).write_text(content)
    if is_new:
        git(repo, "add", name)
    git(repo, "commit", "-q", "-a", "-m", message)


def subjects(repo: Path) -> list[str]:
    """Return the commit subjects of HEAD, newest first."""
    return git(repo, "log", "--format=%s").splitlines()


def copy_repo(source: Path, dest: Path, old_url: Path, new_url: Path) -> Path:
    """Copy a repository without spawning git, repointing its origin."""
    shutil.copytree(source, dest)
    config = dest / ".git" / "config"
    config.write_text(config.read_text().replace(str(old_url), str(new_url)))
    return dest


@pytest.fixture(autouse=True)
def git_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give real git a fixed identity and no user or system config."""
    for key, value in _IDENTITY.items():
        monkeypatch.setenv(key, value)


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Build once a bare upstream with one commit on main and a clone of it."""
    root = tmp_path_factory.mktemp("template")
    seed, bare, clone = root / "seed", root / "upstream.git", root / "clone"
    git(root, "init", "-q", "-b", "main", str(seed))
    commit_file(seed, "shared.txt", "base\n", "base")
    git(root, "clone", "-q", "--bare", str(seed), str(bare))
    git(root, "clone", "-q", str(bare), str(clone))
    return bare, clone


@pytest.fixture
def upstream(tmp_path: Path, template: tuple[Path, Path]) -> Path:
    """Return a per-test copy of the bare upstream."""
    return shutil.copytree(template[0], tmp_path / "upstream.git")


@pytest.fixture
def clone(tmp_path: Path, template: tuple[Path, Path], upstream: Path) -> Path:
    """Return a per-test clone tracking origin/main."""
    return copy_repo(template[1], tmp_path / "clone", template[0], upstream)


@pytest.fixture
def other(tmp_path: Path, template: tuple[Path, Path], upstream: Path) -> Path:
    """Return a second clone, used to push upstream changes."""
    return copy_repo(template[1], tmp_path / "other", template[0], upstream)


def push_commit(other: Path, name: str, content: str) -> None:
    """Push a new commit that rewrites shared.txt."""
    commit_file(other, "shared.txt", content, name)
    git(other, "push", "-q", "origin", "main")


def sync(clone: Path) -> list[str]:
    """Run the local-source pull on the clone and return its messages."""
    return cli._pull_one_local_source("core", str(clone)).messages


class TestRewriteRangeE2E:
    """e2e: rewrite_range.py drives a real `git rebase -i`."""

    @pytest.fixture
    def mod(self, monkeypatch: pytest.MonkeyPatch) -> ModuleType:
        """Load the rewrite_range script as a module."""
        monkeypatch.syspath_prepend(str(_SCRIPT.parent))
        spec = importlib.util.spec_from_file_location("rewrite_range", _SCRIPT)
        assert spec and spec.loader
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_e2e_reorders_and_squashes_real_commits(
        self,
        mod: ModuleType,
        clone: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        base = git(clone, "rev-parse", "HEAD")
        for name in "bcd":
            commit_file(clone, f"{name}.txt", name, f"feat: {name.upper()}")
        shas = git(clone, "log", "--reverse", "--format=%H", f"{base}..HEAD").split()
        plan = [
            {"sha": shas[1], "verb": "pick"},
            {"sha": shas[0], "verb": "pick"},
            {"sha": shas[2], "verb": "squash", "message": "feat: B and D"},
        ]
        plan_path = tmp_path / "plan.json"
        plan_path.write_text(json.dumps(plan))
        monkeypatch.chdir(clone)
        monkeypatch.setattr(sys, "argv", ["rewrite_range.py", str(plan_path), base])

        with pytest.raises(SystemExit) as exited:
            mod.main()

        assert exited.value.code == 0
        assert subjects(clone) == ["feat: B and D", "feat: C", "base"]
        assert git(clone, "status", "--porcelain") == ""

    def test_e2e_message_overrides_follow_plan_order(
        self,
        mod: ModuleType,
        clone: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        base = git(clone, "rev-parse", "HEAD")
        for name in "bcde":
            commit_file(clone, f"{name}.txt", name, f"feat: {name.upper()}")
        shas = git(clone, "log", "--reverse", "--format=%H", f"{base}..HEAD").split()
        verbs = [("reword", None), ("reword", "feat: renamed C")]
        verbs += [("squash", None), ("squash", "feat: group")]
        plan = [
            {"sha": sha, "verb": verb, **({"message": msg} if msg else {})}
            for sha, (verb, msg) in zip(shas, verbs, strict=True)
        ]
        plan_path = tmp_path / "plan.json"
        plan_path.write_text(json.dumps(plan))
        monkeypatch.chdir(clone)
        monkeypatch.setattr(sys, "argv", ["rewrite_range.py", str(plan_path), base])

        with pytest.raises(SystemExit) as exited:
            mod.main()

        assert exited.value.code == 0
        assert subjects(clone) == ["feat: group", "feat: B", "base"]


class TestPullLocalSourceE2E:
    """e2e: syncing a real clone against a real upstream."""

    def test_e2e_fast_forward_then_diverged_clone_syncs_onto_upstream(
        self, clone: Path, other: Path
    ) -> None:
        push_commit(other, "upstream change", "up\n")

        assert sync(clone) == ["[core] pulled 1 new commit(s)"]
        assert subjects(clone) == ["upstream change", "base"]

        commit_file(clone, "local.txt", "local\n", "local change")
        push_commit(other, "second upstream change", "up again\n")

        assert sync(clone)[0] == "[core] rebased local commits onto 1 new commit(s)"
        assert subjects(clone) == [
            "local change",
            "second upstream change",
            "upstream change",
            "base",
        ]
        assert git(clone, "status", "--porcelain") == ""

    @pytest.mark.parametrize("upstream_moved", [False, True])
    @pytest.mark.parametrize("on_open_pr", [False, True])
    def test_e2e_warns_only_about_local_commits_on_no_open_pr(
        self, clone: Path, other: Path, on_open_pr: bool, upstream_moved: bool
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        if on_open_pr:
            for ref in ("heads/local", "pull/5/head", "pull/5/merge"):
                git(clone, "push", "-q", "origin", f"HEAD:refs/{ref}")
        if upstream_moved:
            push_commit(other, "upstream change", "up\n")

        messages = sync(clone)

        warning = (
            f"[core] warning: main holds 1 commit(s) on no open PR"
            f" ({git(clone, 'rev-parse', '--short', 'HEAD')}); drop them with:"
            f" cd {clone} && git rebase -i {main_sync.UPSTREAM} main"
        )
        moved = ["[core] rebased local commits onto 1 new commit(s)"]
        assert messages == [
            *(moved if upstream_moved else []),
            *([] if on_open_pr else [warning]),
        ]

    def test_e2e_unpublished_leaves_out_recorded_copies(self, clone: Path) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        identity = git(clone, "log", "-1", "--format=%at%x09%s")

        assert main_sync.unpublished(clone, "origin/main", {identity}) == []
        assert main_sync.unpublished(clone, "origin/main", set()) == [
            git(clone, "rev-parse", "--short", "HEAD")
        ]

    @pytest.mark.parametrize("subject", ["local change", "local change (#7)"])
    def test_e2e_unpublished_leaves_out_commits_on_the_followed_branch_past_the_release(
        self, clone: Path, other: Path, subject: str
    ) -> None:
        release = git(clone, "rev-parse", "HEAD")
        commit_file(clone, "local.txt", "local\n", "local change")
        content = "local\n" if subject == "local change" else "squashed\n"
        commit_file(other, "local.txt", content, subject)
        git(other, "push", "-q", "origin", "main")
        git(clone, "fetch", "-q")

        assert main_sync.unpublished(clone, release, set()) == []

    @pytest.mark.parametrize("identical", [False, True])
    def test_e2e_a_rewritten_main_stays_reachable_from_the_earlier_mains_ref(
        self, clone: Path, other: Path, identical: bool
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        if identical:
            commit_file(other, "local.txt", "local\n", "same change")
            git(other, "push", "-q", "origin", "main")
        else:
            push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")
        head = git(clone, "rev-parse", "HEAD")

        result = main_sync.sync_diverged(clone)

        assert result.mode in {"rebased", "reset"}
        git(clone, "merge-base", "--is-ancestor", head, main_sync.EARLIER_MAINS_REF)

    def test_e2e_conflicting_local_commit_is_saved_on_a_branch_and_main_moves(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "shared.txt", "local\n", "local change")
        local = git(clone, "rev-parse", "HEAD")
        push_commit(other, "upstream change", "up\n")

        outcome = cli._pull_one_local_source("core", str(clone))
        branch = f"llm-prompts/conflict-{local[:12]}"
        saved = (
            f"[core] local commits that a sync set aside are saved on branch"
            f" {branch}; reapply them with: cd {clone} && git rebase main {branch}"
            f" && git switch main && git merge --ff-only {branch}"
            f" && git branch -d {branch}"
        )
        notes = [saved, remedies.REAPPLY_INSTRUCTION]
        assert outcome.failed is None
        assert outcome.messages == ["[core] moved main to 1 new commit(s)", *notes]
        assert cli._waiting_conflict_messages("core", str(clone)) == notes
        assert git(clone, "rev-parse", branch) == local
        assert git(clone, "status", "--porcelain") == ""
        assert subjects(clone) == ["upstream change", "base"]

    @pytest.mark.parametrize(
        ("rule_file", "mode", "replayed", "main_subjects"),
        [
            ("shared.txt", "saved", 1, []),
            ("rule.txt", "squash-synced", 2, ["feat: rule"]),
        ],
    )
    def test_e2e_a_local_commit_whose_reworded_squash_merged_upstream_is_saved_or_replayed(
        self,
        clone: Path,
        other: Path,
        rule_file: str,
        mode: Literal["saved", "squash-synced"],
        replayed: int,
        main_subjects: list[str],
    ) -> None:
        lines = "".join(f"l{n}\n" for n in range(1, 11))
        push_commit(other, "chore: lines", lines)
        git(clone, "pull", "-q", "--ff-only")
        commit_file(clone, "other.txt", "other\n", "chore: other")
        commit_file(clone, rule_file, lines.replace("l2\n", "l2\nrule\n"), "feat: rule")
        local = git(clone, "rev-parse", "HEAD")
        push_commit(
            other, "feat: rule (#5)", lines.replace("l8\n", "l8\nreworded rule\n")
        )
        git(clone, "fetch", "-q")

        result = main_sync.sync_diverged(clone)

        branch = f"llm-prompts/conflict-{local[:12]}" if mode == "saved" else ""
        assert result == main_sync.SyncResult(mode, replayed=replayed, detail=branch)
        assert subjects(clone) == [
            *main_subjects,
            "chore: other",
            "feat: rule (#5)",
            "chore: lines",
            "base",
        ]
        conflict_tips = git(
            clone,
            "for-each-ref",
            "--format=%(objectname)",
            "refs/heads/llm-prompts/conflict-*",
        )
        assert conflict_tips == (local if branch else "")

    def test_e2e_only_conflicting_local_commits_stay_off_main(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "clean change")
        commit_file(clone, "shared.txt", "local\n", "conflicting change")
        local = git(clone, "rev-parse", "HEAD")
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")

        result = main_sync.sync_diverged(clone)

        branch = f"llm-prompts/conflict-{local[:12]}"
        assert result == main_sync.SyncResult("saved", replayed=1, detail=branch)
        assert subjects(clone) == ["clean change", "upstream change", "base"]
        assert git(clone, "rev-parse", branch) == local

    def test_e2e_an_existing_conflict_branch_at_the_same_commit_is_kept(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "shared.txt", "local\n", "local change")
        local = git(clone, "rev-parse", "HEAD")
        branch = f"llm-prompts/conflict-{local[:12]}"
        git(clone, "branch", branch)
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")

        result = main_sync.sync_diverged(clone)

        assert result == main_sync.SyncResult("saved", detail=branch)
        assert git(clone, "rev-parse", branch) == local

    def test_e2e_a_rebase_that_cannot_start_reports_its_own_error(
        self, clone: Path, other: Path
    ) -> None:
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")
        (clone / ".git" / "index.lock").touch()

        messages = sync(clone)

        assert "index.lock" in messages[1]
        assert messages[1].endswith("; nothing changed")

    def test_e2e_the_reapply_command_on_a_detached_head_lands_the_commits(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        local = git(clone, "rev-parse", "HEAD")
        git(clone, "branch", f"llm-prompts/conflict-{local[:12]}")
        git(clone, "reset", "-q", "--hard", "HEAD^")
        git(clone, "switch", "-q", "--detach")

        [line] = main_sync.saved_conflicts(clone)
        subprocess.run(line.partition("reapply them with: ")[2], shell=True, check=True)

        assert git(clone, "rev-parse", "HEAD") == local
        assert main_sync.saved_conflicts(clone) == []

    def test_e2e_the_reapply_command_targets_the_synced_branch(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "shared.txt", "local\n", "local change")
        branch = f"llm-prompts/conflict-{git(clone, 'rev-parse', 'HEAD')[:12]}"
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")
        main_sync.sync_diverged(clone)
        git(clone, "switch", "-q", "-c", "feature")

        [line] = main_sync.saved_conflicts(clone)

        assert line.endswith(
            f"git rebase main {branch} && git switch main"
            f" && git merge --ff-only {branch} && git branch -d {branch}"
        )

    def test_e2e_edits_are_restored_when_the_sync_raises(
        self, clone: Path, other: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        (clone / "local.txt").write_text("edited\n")
        push_commit(other, "upstream change", "up\n")

        def fail(repo: Path, upstream: str) -> main_sync.SyncResult:
            raise RuntimeError("boom")

        monkeypatch.setattr(main_sync, "_sync_clean", fail)

        with pytest.raises(RuntimeError):
            main_sync.sync_diverged(clone, "origin/main")

        assert (clone / "local.txt").read_text() == "edited\n"
        assert git(clone, "stash", "list") == ""

    def test_e2e_only_the_stash_entry_of_this_sync_is_popped(
        self, clone: Path, other: Path
    ) -> None:
        (clone / "other.txt").write_text("older\n")
        git(clone, "add", "other.txt")
        git(clone, "stash", "push", "-q", "-m", "older work")
        commit_file(clone, "local.txt", "local\n", "local change")
        (clone / "local.txt").write_text("edited\n")
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")

        main_sync.sync_diverged(clone, "origin/main")

        assert (clone / "local.txt").read_text() == "edited\n"
        assert not (clone / "other.txt").exists()
        assert git(clone, "stash", "list", "--format=%s").endswith("older work")

    def test_e2e_uncommitted_edits_are_kept_across_the_sync(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        (clone / "local.txt").write_text("edited\n")
        git(clone, "add", "local.txt")
        (clone / "local.txt").write_text("edited again\n")
        push_commit(other, "upstream change", "up\n")

        messages = sync(clone)

        assert messages[0] == "[core] rebased local commits onto 1 new commit(s)"
        assert not any("stash" in message for message in messages)
        assert (clone / "local.txt").read_text() == "edited again\n"
        assert git(clone, "show", ":local.txt") == "edited"
        assert subjects(clone) == ["local change", "upstream change", "base"]
        assert git(clone, "stash", "list") == ""

    def test_e2e_edits_that_would_not_apply_keep_main_at_its_version(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        local = git(clone, "rev-parse", "HEAD")
        (clone / "shared.txt").write_text("edited\n")
        push_commit(other, "upstream change", "up\n")

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.failed == "source_edits_held"
        assert outcome.messages == [
            f"[core] held at its version: {cli._HELD_CAUSES['source_edits_held']}",
            f"  {main_sync.EDITS_HELD}",
        ]
        assert git(clone, "rev-parse", "HEAD") == local
        assert (clone / "shared.txt").read_text() == "edited\n"
        assert git(clone, "stash", "list") == ""

    def test_e2e_a_held_sync_drops_the_conflict_branch_it_saved(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "shared.txt", "local\n", "local change")
        local = git(clone, "rev-parse", "HEAD")
        (clone / "shared.txt").write_text("edited\n")
        push_commit(other, "upstream change", "up\n")

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.failed == "source_edits_held"
        assert not any("set aside" in message for message in outcome.messages)
        assert git(clone, "branch", "--list", "llm-prompts/conflict-*") == ""
        assert git(clone, "rev-parse", "HEAD") == local
        assert (clone / "shared.txt").read_text() == "edited\n"
        assert git(clone, "stash", "list") == ""

    def test_e2e_an_edit_made_before_the_held_reset_is_never_overwritten(
        self, clone: Path, other: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        (clone / "shared.txt").write_text("edited\n")
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")
        run_git = main_sync.run_git

        def write_then_run(
            repo: Path, *args: str, **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            if args[:1] == ("reset",) and "--soft" not in args:
                (clone / "shared.txt").write_text("written before the reset\n")
            return run_git(repo, *args, **kwargs)

        monkeypatch.setattr(main_sync, "run_git", write_then_run)

        main_sync.sync_diverged(clone)

        assert (clone / "shared.txt").read_text() == "written before the reset\n"
        assert git(clone, "show", "stash@{0}:shared.txt") == "edited"

    def test_e2e_kept_stashes_are_listed_highest_first_so_each_command_holds(
        self, clone: Path, other: Path
    ) -> None:
        for content in ("first\n", "second\n"):
            (clone / "local.txt").write_text(content)
            git(clone, "stash", "push", "-q", "-u", "-m", main_sync.KEPT_STASH)
        (clone / "own.txt").write_text("own\n")
        git(clone, "stash", "push", "-q", "-u", "-m", "own work")

        first, second = main_sync.saved_conflicts(clone)
        subprocess.run(
            first.partition("reapply them with: ")[2], shell=True, check=True
        )
        git(clone, "reset", "-q", "--hard")
        git(clone, "clean", "-qfd")
        subprocess.run(
            second.partition("reapply them with: ")[2], shell=True, check=True
        )

        assert (clone / "local.txt").read_text() == "second\n"
        assert git(clone, "stash", "list", "--format=%s").endswith("own work")

    def test_e2e_untracked_files_upstream_adds_keep_main_at_its_version(
        self, clone: Path, other: Path
    ) -> None:
        (clone / "new.txt").write_text("mine\n")
        commit_file(clone, "local.txt", "local\n", "local change")
        local = git(clone, "rev-parse", "HEAD")
        (clone / "local.txt").write_text("edited\n")
        commit_file(other, "new.txt", "theirs\n", "upstream adds new.txt")
        git(other, "push", "-q", "origin", "main")

        outcome = cli._pull_one_local_source("core", str(clone))

        assert outcome.failed == "source_edits_held"
        assert git(clone, "rev-parse", "HEAD") == local
        assert (clone / "new.txt").read_text() == "mine\n"
        assert (clone / "local.txt").read_text() == "edited\n"
        assert git(clone, "stash", "list") == ""

    def test_e2e_edits_made_during_the_sync_are_never_overwritten(
        self, clone: Path, other: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commit_file(clone, "local.txt", "local\n", "local change")
        (clone / "local.txt").write_text("edited\n")
        push_commit(other, "upstream change", "up\n")
        git(clone, "fetch", "-q")
        sync_clean = main_sync._sync_clean

        def sync_then_write(repo: Path, upstream: str) -> main_sync.SyncResult:
            synced = sync_clean(repo, upstream)
            (clone / "local.txt").write_text("written during the sync\n")
            return synced

        monkeypatch.setattr(main_sync, "_sync_clean", sync_then_write)

        main_sync.sync_diverged(clone)

        assert (clone / "local.txt").read_text() == "written during the sync\n"
        assert git(clone, "show", "stash@{0}:local.txt") == "edited"


class TestSquashedWorktreeCopyE2E:
    """e2e: a local squash of a worktree is dropped once its PR is squash-merged upstream."""

    @pytest.mark.parametrize("updated_branch", [False, True])
    def test_e2e_squashed_copy_of_a_multi_commit_pr_is_dropped_after_its_squash_merge(
        self, clone: Path, other: Path, updated_branch: bool
    ) -> None:
        lines = "".join(f"l{n}\n" for n in range(1, 11))
        commit_file(other, "f.txt", lines, "chore: f")
        git(other, "push", "-q", "origin", "main")
        git(clone, "pull", "-q", "--ff-only")
        git(other, "checkout", "-q", "-b", "pr")
        first = lines.replace("l5\n", "a1\n")
        commit_file(other, "f.txt", first, "feat: a")
        commit_file(other, "f.txt", first.replace("l9\n", "a2\n"), "feat: a2")
        git(other, "push", "-q", "origin", "pr:refs/pull/5/head")
        date = git(other, "log", "--format=%aI", "--reverse", "main..pr").splitlines()[
            0
        ]
        git(clone, "fetch", "-q", "origin", "refs/pull/5/head")
        git(clone, "cherry-pick", "-n", "main..FETCH_HEAD")
        git(clone, "commit", "-q", "-m", "feat: a", "--date", date)
        if updated_branch:
            git(other, "checkout", "-q", "main")
            commit_file(other, "f.txt", lines.replace("l2\n", "u1\n"), "chore: u1")
            git(other, "push", "-q", "origin", "main")
            git(other, "checkout", "-q", "pr")
            git(other, "merge", "-q", "--no-edit", "main")
            git(other, "push", "-q", "origin", "pr:refs/pull/5/head")
        git(other, "checkout", "-q", "main")
        git(other, "merge", "-q", "--squash", "pr")
        git(other, "commit", "-q", "-m", "feat: a (#5)")
        later = git(other, "show", "main:f.txt").replace("a1\n", "z\n")
        commit_file(other, "f.txt", later, "chore: later")
        git(other, "push", "-q", "origin", "main")
        git(clone, "fetch", "-q")

        result = main_sync.sync_diverged(clone)

        assert result.mode != "failed", result
        assert git(clone, "log", "--format=%s", "origin/main..main") == ""


class TestMergedCopyE2E:
    """e2e: a local copy of a PR that squash-merged upstream leaves no commit behind."""

    @staticmethod
    def _merge_pr_then_change_it(
        clone: Path, other: Path, local_extra: bool, namesake: bool = False
    ) -> None:
        lines = "".join(f"l{n}\n" for n in range(1, 11))
        commit_file(other, "shared.txt", lines, "chore: lines")
        git(other, "push", "-q", "origin", "main")
        git(clone, "pull", "-q", "--ff-only")
        local = lines.replace("l2\n", "a\n")
        if local_extra:
            local = local.replace("l5\n", "extra\n")
        commit_file(clone, "shared.txt", local, "feat: clash")
        commit_file(clone, "b.txt", "b\n", "feat: b")
        commit_file(clone, "keep.txt", "keep\n", "feat: keep")
        git(clone, "commit", "-q", "--allow-empty", "-m", "chore: marker")
        merged = lines.replace("l2\n", "a\n").replace("l8\n", "a2\n")
        if namesake:
            commit_file(other, "older.txt", "older\n", "feat: clash (#8)")
        commit_file(other, "shared.txt", merged, "feat: clash (#9)")
        (other / "b.txt").write_text("b\n")
        (other / "extra.txt").write_text("extra\n")
        git(other, "add", "b.txt", "extra.txt")
        git(other, "commit", "-q", "-m", "feat: b (#10)")
        commit_file(other, "shared.txt", merged.replace("a\n", "z\n"), "chore: later")
        git(other, "push", "-q", "origin", "main")
        git(clone, "fetch", "-q")

    def test_e2e_a_copy_whose_change_is_upstream_leaves_no_empty_commit(
        self, clone: Path, other: Path
    ) -> None:
        self._merge_pr_then_change_it(clone, other, local_extra=False)

        result = main_sync.sync_diverged(clone)

        assert result.mode == "squash-synced", result
        assert git(clone, "log", "--format=%s", "origin/main..main").splitlines() == [
            "chore: marker",
            "feat: keep",
        ]
        assert git(clone, "diff", "origin/main", "main", "--", "shared.txt") == ""

    def test_e2e_a_copy_with_an_extra_edit_is_saved_on_a_branch(
        self, clone: Path, other: Path
    ) -> None:
        self._merge_pr_then_change_it(clone, other, local_extra=True)
        head = git(clone, "rev-parse", "HEAD")

        result = main_sync.sync_diverged(clone)

        assert result.mode == "saved", result
        assert git(clone, "rev-parse", result.detail) == head
        assert git(clone, "log", "--format=%s", "origin/main..main").splitlines() == [
            "chore: marker",
            "feat: keep",
        ]

    def test_e2e_a_copy_is_dropped_when_an_older_pr_shares_its_subject(
        self, clone: Path, other: Path
    ) -> None:
        self._merge_pr_then_change_it(clone, other, local_extra=False, namesake=True)

        result = main_sync.sync_diverged(clone)

        assert result.mode == "squash-synced", result
        assert git(clone, "log", "--format=%s", "origin/main..main").splitlines() == [
            "chore: marker",
            "feat: keep",
        ]

    def test_e2e_rebuild_drops_a_commit_that_becomes_empty(
        self, clone: Path, other: Path
    ) -> None:
        commit_file(clone, "b.txt", "b\n", "feat: b")
        (other / "b.txt").write_text("b\n")
        (other / "extra.txt").write_text("extra\n")
        git(other, "add", "b.txt", "extra.txt")
        git(other, "commit", "-q", "-m", "feat: b (#10)")
        git(other, "push", "-q", "origin", "main")
        git(clone, "fetch", "-q")

        result = main_sync.rebuild_local(clone, "origin/main", {}, (), {}, ())

        assert result.mode == "rebuilt", result
        assert result.replayed == 0
        assert git(clone, "log", "--format=%s", "origin/main..main") == ""


class TestPluginsE2E:
    """e2e: plugin checkouts cloned and refreshed with real git."""

    @pytest.fixture
    def plugin(self, upstream: Path) -> dict[str, str]:
        """Return a plugin entry sourced from the local bare upstream."""
        return {"name": "p", "source": f"git+file://{upstream}"}

    def test_e2e_clone_then_reset_hard_follows_force_updated_upstream(
        self,
        tmp_path: Path,
        other: Path,
        plugin: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        skill = other / "skills" / "demo" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: demo\ndescription: demo\n---\n")
        git(other, "add", ".")
        git(other, "commit", "-q", "-m", "add skill")
        git(other, "push", "-q", "origin", "main")
        config = tmp_path / "config.toml"
        config.write_text(f'[[plugins]]\nname = "p"\nsource = "{plugin["source"]}"\n')
        monkeypatch.setattr(setup, "config_path", lambda: config)

        dest = plugins.ensure_cloned(plugin)

        assert dest is not None
        assert (dest / ".git").is_dir()
        assert (dest / "skills" / "demo" / "SKILL.md").is_file()

        (other / "shared.txt").write_text("rewritten\n")
        git(other, "commit", "-q", "-a", "--amend", "-m", "rewritten skill")
        git(other, "push", "-q", "--force", "origin", "main")

        plugins.pull_plugin_sources()

        assert git(dest, "rev-parse", "HEAD") == git(other, "rev-parse", "HEAD")
        assert (dest / "shared.txt").read_text() == "rewritten\n"
        assert subjects(dest) == ["rewritten skill", "base"]
        assert "[p] updated to" in capsys.readouterr().out
