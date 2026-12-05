"""Shared pytest fixtures for the test suite."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from email.message import Message
from pathlib import Path
from typing import Any, Self, cast
from unittest.mock import MagicMock, patch

import pytest
from worker_share import (
    RUN_DIR,
    SharedScheduling,
    available_cores,
    register_run,
    release_run,
    start_workers,
)

from llm_prompts import cli, install, telemetry_core, tool_paths
from llm_prompts.common import telemetry
from llm_prompts.github import api as github_api
from llm_prompts.github.contribute import Pr
from llm_prompts.size.guard import CheckResult
from llm_prompts.tools import clones, setup

VERSION_KEYS = {"commit", "base", "local", "dirty", "ahead", "release", "label"}

_REAL_WHICH = shutil.which

SideEffectCall = Callable[
    [list[str], dict[str, Any]], subprocess.CompletedProcess[str] | None
]
SideEffect = BaseException | type[BaseException] | SideEffectCall


def _verb_tokens(argv: list[str]) -> list[str]:
    if not argv or argv[0] != "git":
        return list(argv)
    tokens = argv[1:]
    while len(tokens) >= 2 and tokens[0] == "-C":
        tokens = tokens[2:]
    return tokens


def _matches_repo(argv: list[str], repo: str | Path | None, cwd: Any = None) -> bool:
    if repo is None:
        return True
    repo_str = str(repo)
    return (cwd is not None and str(cwd) == repo_str) or any(
        tok == "-C" and argv[i + 1] == repo_str for i, tok in enumerate(argv[:-1])
    )


def _pick(value: Any, index: int) -> Any:
    return value[min(index, len(value) - 1)] if isinstance(value, list) else value


class _Route:
    def __init__(
        self,
        tokens: list[str] | None,
        predicate: Callable[[list[str]], bool] | None,
        stdout: str | list[str],
        returncode: int | list[int],
        stderr: str | bytes | list[str],
        repo: str | Path | None,
        side_effect: SideEffect | None,
    ) -> None:
        self.tokens, self.predicate, self.repo, self.side_effect = (
            tokens,
            predicate,
            repo,
            side_effect,
        )
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr
        self._index = 0

    def next_values(self) -> tuple[str, int, str]:
        index = self._index
        self._index += 1
        return (
            _pick(self.stdout, index),
            _pick(self.returncode, index),
            _pick(self.stderr, index),
        )


class FakeSubprocess:
    """Fake replacement for subprocess.run, routed by command prefix."""

    def __init__(self) -> None:
        """Initialise empty routing tables and call records."""
        self.commands: list[list[str]] = []
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.strict = False
        self._routes: list[_Route] = []
        self._match_routes: list[_Route] = []
        self._lock = threading.RLock()

    @property
    def verbs(self) -> list[str]:
        """Return each recorded call's verb tokens, joined by spaces."""
        return [" ".join(_verb_tokens(argv)) for argv in self.commands]

    def on(
        self,
        *tokens: str,
        stdout: str | list[str] = "",
        returncode: int | list[int] = 0,
        stderr: str | bytes | list[str] = "",
        repo: str | Path | None = None,
        side_effect: SideEffect | None = None,
    ) -> None:
        """Register a canned response for commands whose verb tokens start with tokens."""
        self._routes.append(
            _Route(list(tokens), None, stdout, returncode, stderr, repo, side_effect)
        )

    def on_match(
        self,
        predicate: Callable[[list[str]], bool],
        *,
        stdout: str | list[str] = "",
        returncode: int | list[int] = 0,
        stderr: str | bytes | list[str] = "",
        repo: str | Path | None = None,
        side_effect: SideEffect | None = None,
    ) -> None:
        """Register a canned response for commands matching an arbitrary predicate."""
        self._match_routes.append(
            _Route(None, predicate, stdout, returncode, stderr, repo, side_effect)
        )

    def _resolve(self, argv: list[str], cwd: Any = None) -> _Route | None:
        for route in reversed(self._match_routes):
            if (
                route.predicate is not None
                and route.predicate(argv)
                and _matches_repo(argv, route.repo, cwd)
            ):
                return route
        verb = _verb_tokens(argv)
        best, best_len = None, -1
        for route in self._routes:
            tokens = route.tokens or []
            ok = (
                len(tokens) <= len(verb)
                and verb[: len(tokens)] == tokens
                and _matches_repo(argv, route.repo, cwd)
            )
            if ok and len(tokens) >= best_len:
                best, best_len = route, len(tokens)
        return best

    def run(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        """Replace subprocess.run: record the call and resolve a canned response."""
        with self._lock:
            self.commands.append(list(argv))
            self.calls.append((list(argv), dict(kwargs)))
            route = self._resolve(argv, kwargs.get("cwd"))
            if route is None:
                if self.strict:
                    raise AssertionError(f"fake_subprocess: unrouted command {argv!r}")
                return subprocess.CompletedProcess(argv, 0, "", "")
            if route.side_effect is not None:
                effect = route.side_effect
                if isinstance(effect, BaseException):
                    raise effect
                if isinstance(effect, type) and issubclass(effect, BaseException):
                    raise effect()
                # isinstance(effect, type) cannot separate an exception class from a
                # callable class, so mypy loses the callable member here.
                call = cast(SideEffectCall, effect)
                result = call(argv, kwargs)
                if result is not None:
                    return result
            stdout, returncode, stderr = route.next_values()
            if kwargs.get("check") and returncode != 0:
                raise subprocess.CalledProcessError(
                    returncode, argv, output=stdout, stderr=stderr
                )
            return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    def matching(self, *tokens: str) -> list[list[str]]:
        """Return recorded argvs whose verb tokens start with tokens."""
        wanted = list(tokens)
        return [
            argv
            for argv in self.commands
            if _verb_tokens(argv)[: len(wanted)] == wanted
        ]

    def assert_sequence(self, *expected: str) -> None:
        """Assert the recorded verbs match expected verb prefixes, in order."""
        verbs = self.verbs
        assert len(verbs) == len(expected), (
            f"expected {list(expected)!r}, got {verbs!r}"
        )
        for actual, prefix in zip(verbs, expected, strict=True):
            assert actual.startswith(prefix), (
                f"expected {list(expected)!r}, got {verbs!r}"
            )

    def log_lines(self, *messages: str) -> str:
        """Return git log --format=%s%n%b%x1e style output for the given commit messages."""
        return "\n".join(f"{message}\n\x1e" for message in messages)

    def sha_subjects(self, *pairs: tuple[str, str]) -> str:
        """Return git log --format=%h%x09%s style output for the given (sha, subject) pairs."""
        return "".join(f"{sha}\t{subject}\n" for sha, subject in pairs)

    def sha_dated_subjects(self, *triples: tuple[str, str, str]) -> str:
        """Return git log --format=%H%x09%aI%x09%s output for (sha, subject, date) triples."""
        return "".join(f"{sha}\t{date}\t{subject}\n" for sha, subject, date in triples)


def _forbid_spawn(*args: Any, **kwargs: Any) -> None:
    raise AssertionError(
        "Unmarked tests cannot spawn processes. "
        "Request fake_subprocess and route the command, or mark the test @pytest.mark.real_io."
    )


@pytest.fixture(autouse=True)
def no_real_io(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any process spawn and skip retry waits, unless the test is marked `real_io`."""
    if request.node.get_closest_marker("real_io"):
        return
    monkeypatch.setattr(subprocess, "run", _forbid_spawn)
    monkeypatch.setattr(subprocess, "Popen", _forbid_spawn)
    monkeypatch.setattr("llm_prompts.git.network.RETRY_DELAY_SECONDS", 0)


@pytest.fixture
def fake_subprocess(monkeypatch: pytest.MonkeyPatch) -> FakeSubprocess:
    """Patch subprocess.run with a FakeSubprocess instance and return it."""
    fake = FakeSubprocess()
    fake.on(
        "gh",
        "repo",
        "view",
        "--json",
        "nameWithOwner",
        stdout=json.dumps({"nameWithOwner": "octo/widgets"}),
    )
    monkeypatch.setattr(subprocess, "run", fake.run)
    return fake


def run_capturing_exit(func: Callable[[], int | None]) -> int | str | None:
    """Call `func`, returning its result or, on SystemExit, its exit code."""
    try:
        return func()
    except SystemExit as exc:
        return exc.code


_DEFAULT_AUTHORED_DATE = "2024-01-01T00:00:00+00:00"


def _log_predicate(
    range_suffix: str, field_count: int = 2
) -> Callable[[list[str]], bool]:
    fmt = "%H%x09%aI%x09%s" if field_count == 3 else "%H%x09%s"

    def predicate(argv: list[str]) -> bool:
        tokens = [t for t in _verb_tokens(argv) if t != "--no-merges"]
        return (
            len(tokens) == 4
            and tokens[:3] == ["log", f"--format={fmt}", "--reverse"]
            and tokens[3].endswith(range_suffix)
        )

    return predicate


def _dated(
    commits: Sequence[tuple[str, str]], dates: dict[str, str] | None
) -> list[tuple[str, str, str]]:
    dates = dates or {}
    return [
        (sha, subject, dates.get(sha, _DEFAULT_AUTHORED_DATE))
        for sha, subject in commits
    ]


def _commit_items(
    commits: Sequence[tuple[str, str]], dates: dict[str, str] | None
) -> list[dict[str, str]]:
    return [
        {
            "oid": sha,
            "messageHeadline": subject,
            "messageBody": "",
            "authoredDate": date,
        }
        for sha, subject, date in _dated(commits, dates)
    ]


class _ScopedFake:
    """Forwards route registration to a `FakeSubprocess`, pinned to one repo."""

    def __init__(self, fake: FakeSubprocess, repo: str | Path) -> None:
        self._fake = fake
        self._repo = repo

    def on(self, *tokens: str, **kwargs: Any) -> None:
        self._fake.on(*tokens, repo=self._repo, **kwargs)

    def on_match(self, predicate: Callable[[list[str]], bool], **kwargs: Any) -> None:
        self._fake.on_match(predicate, repo=self._repo, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._fake, name)


def run_cli(monkeypatch: pytest.MonkeyPatch, *argv: str) -> int | None:
    """Run ``llm-prompts watch`` with ``argv``."""
    monkeypatch.setattr(sys, "argv", ["llm-prompts", "watch", *argv])
    return cli.main()


def batch_branch(login: str, slug: str) -> str:
    """Build the ``<login>/contribute/<slug>`` branch name the fakes register."""
    return f"{login}/contribute/{slug}"


class ContributeRemote:
    """Fakes the git/gh commands `inventory()` issues, built on `FakeSubprocess`.

    `login` is fixed to `"tester"`. With `repo`, every route (including ones
    registered later through `fake`) matches only calls made for that repo, so
    several remotes can share one `FakeSubprocess`. Registers, and keeps live as more commits/PRs
    are added:

    - `git fetch --quiet --prune origin +refs/heads/tester/*:refs/remotes/origin/tester/*`
      - a no-op success, run before branches are read.
    - `git ls-remote --heads origin refs/heads/tester/*` - every registered branch.
    - `gh pr list --author @me --state all --json ...` - the same call `all_prs`
      makes, listing every registered PR.
    - `gh pr list --state open --author @me --json ...,isDraft,reviewDecision,body,commits` -
      every registered open PR, without its commits.
    - `gh pr view <number> --json commits` - one open PR's branch commits.
    - `git log --format=%H%x09%aI%x09%s --reverse <range>` for main (also
      carrying each commit's authored date) and `git log --format=%H%x09%s
      --reverse <range>` for each branch, matched by the range's `..main` or
      `..origin/<branch>` suffix so the caller's exact base ref does not matter.
    - `git show --pretty=format:%x00%H --name-only <sha>...` for every main
      commit's paths, in one call.
    - `git show -U0 <sha>...`, returning fake diff text containing the literal
      sha, for every registered commit - feed that text as `git patch-id
      --stable`'s `input` to get back `f"{ContributeRemote.patch_id(sha)} {sha}"`.
    """

    login = "tester"

    def __init__(self, fake: FakeSubprocess, repo: str | Path | None = None) -> None:
        """Wire fetch, ls-remote, `gh pr list/view` and `git patch-id` onto `fake`."""
        self.fake = (
            fake if repo is None else cast(FakeSubprocess, _ScopedFake(fake, repo))
        )
        self._heads: list[str] = []
        self._pr_items: list[dict[str, Any]] = []
        self._known_shas: set[str] = set()
        self._branch_commits: dict[str, list[dict[str, str]]] = {}
        self._bodies: dict[int, str] = {}
        self._pr_heads: dict[int, tuple[str, str]] = {}
        self._auto_merge: set[int] = set()
        self._paths: dict[str, Sequence[str]] = {}
        self._register_fetch()
        self._register_ls_remote()
        self._register_pr_list()
        self._register_open_pr_list()
        self._register_merged_pr_view()
        self._register_patch_id()
        self._register_shows()

    @staticmethod
    def patch_id(sha: str) -> str:
        """Return the deterministic fake patch-id for a commit sha."""
        return f"patchid-{sha}"

    def main(
        self,
        *commits: tuple[str, str],
        dates: dict[str, str] | None = None,
        paths: dict[str, Sequence[str]] | None = None,
    ) -> None:
        """Register local main's (sha, subject) commits, oldest first.

        `dates` maps sha to its ``%aI`` authored date; unlisted shas default to
        `_DEFAULT_AUTHORED_DATE`. `paths` maps sha to the files it touches;
        unlisted shas touch an in-scope SKILL.md.
        """
        self._paths.update(paths or {})
        self._known_shas.update(sha for sha, _ in commits)
        self.fake.on_match(
            _log_predicate("..main", field_count=3),
            stdout=self.fake.sha_dated_subjects(*_dated(commits, dates)),
        )
        self._register_diffs(commits)

    def unmanaged_pr(
        self,
        branch: str,
        number: int,
        commits: Sequence[tuple[str, str]],
        dates: dict[str, str] | None = None,
    ) -> str:
        """Register an open PR on a branch outside the managed prefix."""
        pr = Pr(number, "OPEN", f"https://github.com/o/r/pull/{number}")
        self._register_branch(branch, commits, pr, dates)
        return branch

    def head(self, number: int, sha: str, base: str = "main") -> None:
        """Set an open PR's head commit and base branch."""
        self._pr_heads[number] = (sha, base)

    def body(self, number: int, text: str) -> None:
        """Set an open PR's body."""
        self._bodies[number] = text

    def auto_merge(self, number: int) -> None:
        """Turn auto-merge on for an open PR."""
        self._auto_merge.add(number)

    def _pr_item(self, branch: str, pr: Pr) -> dict[str, Any]:
        return {
            "number": pr.number,
            "state": pr.state,
            "url": pr.url,
            "headRefName": branch,
            "isDraft": pr.is_draft,
        }

    def _register_branch(
        self,
        branch: str,
        commits: Sequence[tuple[str, str]],
        pr: Pr | None,
        dates: dict[str, str] | None = None,
    ) -> None:
        self._heads.append(branch)
        self._branch_commits[branch] = _commit_items(commits, dates)
        self._known_shas.update(sha for sha, _ in commits)
        self.fake.on_match(
            _log_predicate(f"..origin/{branch}"),
            stdout=self.fake.sha_subjects(*commits),
        )
        self._register_diffs(commits)
        if pr is not None:
            self._pr_items.append(self._pr_item(branch, pr))

    def _register_diffs(self, commits: Sequence[tuple[str, str]]) -> None:
        for sha, _ in commits:
            self.fake.on(
                "log", "-1", "--format=%aI", sha, stdout="2020-01-01T00:00:00+00:00\n"
            )

    def _register_shows(self) -> None:
        def names(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            shas = argv[argv.index("--name-only") + 1 :]
            stdout = "".join(
                f"\x00{sha}\n"
                + "".join(
                    f"{path}\n"
                    for path in self._paths.get(
                        sha, ["src/llm_prompts/prompts/shared/skills/foo/SKILL.md"]
                    )
                )
                for sha in shas
            )
            return subprocess.CompletedProcess(argv, 0, stdout, "")

        def diffs(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            shas = argv[argv.index("-U0") + 1 :]
            stdout = "".join(f"commit {sha}\nfake diff {sha}\n" for sha in shas)
            return subprocess.CompletedProcess(argv, 0, stdout, "")

        self.fake.on("show", "--pretty=format:%x00%H", "--name-only", side_effect=names)
        self.fake.on("show", "-U0", side_effect=diffs)

    def _register_fetch(self) -> None:
        self.fake.on(
            "fetch",
            "--quiet",
            "--prune",
            "origin",
            f"+refs/heads/{self.login}/*:refs/remotes/origin/{self.login}/*",
        )

    def _register_ls_remote(self) -> None:
        def side_effect(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            lines = [f"deadbeef\trefs/heads/{branch}" for branch in self._heads]
            return subprocess.CompletedProcess(argv, 0, "\n".join(lines), "")

        self.fake.on(
            "ls-remote",
            "--heads",
            "origin",
            f"refs/heads/{self.login}/*",
            side_effect=side_effect,
        )

    def _register_pr_list(self) -> None:
        def side_effect(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 0, json.dumps(self._pr_items), "")

        self.fake.on(
            "gh",
            "pr",
            "list",
            "--author",
            "@me",
            "--state",
            "all",
            "--json",
            "number,state,url,headRefName,isDraft",
            side_effect=side_effect,
        )

    def _register_open_pr_list(self) -> None:
        def side_effect(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            items = [
                {
                    **item,
                    "reviewDecision": "",
                    "body": self._bodies.get(item["number"], ""),
                    "title": "",
                    "autoMergeRequest": (
                        {"enabledAt": "2026-01-01T00:00:00Z"}
                        if item["number"] in self._auto_merge
                        else None
                    ),
                    **(
                        {
                            "headRefOid": self._pr_heads[item["number"]][0],
                            "baseRefName": self._pr_heads[item["number"]][1],
                        }
                        if item["number"] in self._pr_heads
                        else {}
                    ),
                }
                for item in self._pr_items
                if item["state"] == "OPEN"
            ]
            return subprocess.CompletedProcess(argv, 0, json.dumps(items), "")

        self.fake.on(
            "gh",
            "pr",
            "list",
            "--state",
            "open",
            "--author",
            "@me",
            "--json",
            "number,state,url,headRefName,isDraft,reviewDecision,body,headRefOid,baseRefName,title,autoMergeRequest",
            side_effect=side_effect,
        )

    def _open_pr_commits(self, number: int) -> list[dict[str, str]]:
        branch = next(
            item["headRefName"] for item in self._pr_items if item["number"] == number
        )
        return self._branch_commits[branch]

    def _register_merged_pr_view(self) -> None:
        def side_effect(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            number = int(argv[3])
            commits = {"commits": self._open_pr_commits(number)}
            return subprocess.CompletedProcess(argv, 0, json.dumps(commits), "")

        self.fake.on("gh", "pr", "view", side_effect=side_effect)

    def _register_patch_id(self) -> None:
        def side_effect(
            argv: list[str], kwargs: dict[str, Any]
        ) -> subprocess.CompletedProcess[str]:
            diff = kwargs.get("input") or ""
            lines = [
                f"{self.patch_id(sha)} {sha}" for sha in self._known_shas if sha in diff
            ]
            return subprocess.CompletedProcess(argv, 0, "\n".join(lines), "")

        self.fake.on("patch-id", "--stable", side_effect=side_effect)


@pytest.fixture(scope="session", autouse=True)
def unnumbered_temp_dirs() -> Iterator[None]:
    """Name temp dirs uniquely instead of numbering them, which rescans every earlier dir."""
    numbered_mktemp = pytest.TempPathFactory.mktemp

    def mktemp(
        self: pytest.TempPathFactory, basename: str, numbered: bool = True
    ) -> Path:
        return numbered_mktemp(self, f"{basename}-{uuid.uuid4().hex}", numbered=False)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pytest.TempPathFactory, "mktemp", mktemp)
        yield


@pytest.fixture(scope="session")
def synthetic_prompts_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build a small prompts tree once per session."""
    root = tmp_path_factory.mktemp("synthetic-prompts")
    files = {
        **{
            f"{agent}/vars.json": "{}"
            for agent in (
                "antigravity",
                "claude-code",
                "codex",
                "kiro",
                "opencode",
                "pi",
            )
        },
        "shared/rules/synthetic-rule.md": "# Rule\n\nSynthetic rule body.\n",
        "shared/skills/synthetic-skill/SKILL.md": (
            "---\nname: synthetic-skill\ndescription: A synthetic skill.\n---\n\n# Skill\n"
        ),
    }
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


@pytest.fixture
def contribute_remote(fake_subprocess: FakeSubprocess) -> ContributeRemote:
    """Return a `ContributeRemote` wired onto `fake_subprocess`."""
    return ContributeRemote(fake_subprocess)


@pytest.fixture(autouse=True)
def isolated_auto_update_state(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep the automatic-update lock, log and failure record out of the user's data dir."""
    state_dir = tmp_path_factory.mktemp("auto-update")
    monkeypatch.setattr("llm_prompts.tools.auto_update.state_dir", lambda: state_dir)


@pytest.fixture(autouse=True)
def isolated_config_dir(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point the llm-prompts config, data and state dirs at one per-test temporary dir."""
    config_dir = tmp_path_factory.mktemp("config")
    for name in ("config_dir", "data_dir", "state_dir"):
        monkeypatch.setattr(
            f"llm_prompts.home.{name}", lambda name="": config_dir / name
        )
    return config_dir


@pytest.fixture(autouse=True)
def unrooted_home(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test without an install root, restoring it afterwards."""
    monkeypatch.setattr("llm_prompts.home._HOME.root", None)


@pytest.fixture(autouse=True)
def unfetched_repos(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test with no repo marked as fetched."""
    monkeypatch.setattr("llm_prompts.cli._FETCHED_REPOS", set())


@pytest.fixture(autouse=True)
def no_pi_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Drop every PI_* variable so tests do not depend on the caller running inside pi."""
    for name in [name for name in os.environ if name.startswith("PI_")]:
        monkeypatch.delenv(name)


_GIT_LOCATION_VARS = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_PREFIX",
    "GIT_COMMON_DIR",
    "GIT_OBJECT_DIRECTORY",
)


@pytest.fixture(scope="session", autouse=True)
def no_git_location_env() -> Iterator[None]:
    """Drop git's repository location variables, which `git rebase --exec` exports, before any fixture runs, so test repos never resolve to the caller's repo."""
    with pytest.MonkeyPatch.context() as patch:
        for name in _GIT_LOCATION_VARS:
            patch.delenv(name, raising=False)
        yield


@pytest.fixture(scope="session", autouse=True)
def in_process_hooks() -> Iterator[None]:
    """Run every hook the tests spawn in-process, so a caller's CLINE_HOOKS_SERVER never sends it to the user's shared hook server, which runs another install's code."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("CLINE_HOOKS_SERVER", "0")
        yield


_FAST_GIT_CONFIG = {
    "core.fsync": "none",
    "maintenance.auto": "false",
    "init.templateDir": "",
}


@pytest.fixture(scope="session", autouse=True)
def fast_git_config() -> Iterator[None]:
    """Make every git the tests run skip fsync, background maintenance and the init template copy, which cost a full disk flush or extra processes per command on macOS."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("GIT_CONFIG_COUNT", str(len(_FAST_GIT_CONFIG)))
        for index, (key, value) in enumerate(_FAST_GIT_CONFIG.items()):
            patch.setenv(f"GIT_CONFIG_KEY_{index}", key)
            patch.setenv(f"GIT_CONFIG_VALUE_{index}", value)
        yield


@pytest.fixture(autouse=True)
def isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point the home dir at a per-test temporary dir so no test touches the real home."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("UV_TOOL_DIR", raising=False)
    for variable in (
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.delenv(tool_paths.ROOT_ENV, raising=False)
    return home


_REAL_QUERY_UV_TOOLS_DIR = setup._query_uv_tools_dir


@pytest.fixture
def real_uv_tools_dir_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore the real `uv tool dir` query so a test can route it via fake_subprocess."""
    monkeypatch.setattr(setup, "_query_uv_tools_dir", _REAL_QUERY_UV_TOOLS_DIR)


@pytest.fixture(autouse=True)
def no_uv_tools_dir_query(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make `_uv_tools_dir` use the environment-derived default without spawning uv."""
    monkeypatch.setattr(setup, "_query_uv_tools_dir", lambda: None)


_REAL_RUN_TEARDOWN = install._run_teardown


@pytest.fixture(autouse=True)
def no_companion_teardown(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `uninstall` from running the real `cline-hook` and `mcp-memory` teardown commands."""
    monkeypatch.setattr(install, "_run_teardown", lambda *args, **kwargs: None)


@pytest.fixture
def real_teardown(no_companion_teardown: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Restore the real companion teardown so a test can run it against fake tools."""
    monkeypatch.setattr(install, "_run_teardown", _REAL_RUN_TEARDOWN)


_REAL_MIGRATE_CLONES = clones.migrate
_REAL_CLONE_MISSING = clones.clone_missing
_REAL_BLOCK_ON_INSTALLED_EDITS = clones.block_on_installed_edits


@pytest.fixture(autouse=True)
def no_clone_migration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep `run_setup` from cloning tool sources into the home dir or reading installed copies."""
    monkeypatch.setattr(clones, "migrate", lambda tools, *, dry_run=False: False)
    monkeypatch.setattr(clones, "clone_missing", lambda tools, *, dry_run=False: set())
    monkeypatch.setattr(
        clones, "block_on_installed_edits", lambda tools, *, dry_run=False: None
    )


@pytest.fixture
def real_clone_migration(
    no_clone_migration: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Restore the real clone migration so a test can run it."""
    monkeypatch.setattr(clones, "migrate", _REAL_MIGRATE_CLONES)
    monkeypatch.setattr(clones, "clone_missing", _REAL_CLONE_MISSING)
    monkeypatch.setattr(
        clones, "block_on_installed_edits", _REAL_BLOCK_ON_INSTALLED_EDITS
    )


@pytest.fixture(autouse=True)
def herdr_off_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the real `herdr` and `pi` commands so installs do not depend on the host PATH."""
    real_which = shutil.which

    def which(command: str, *args: Any, **kwargs: Any) -> str | None:
        return (
            None if command in ("herdr", "pi") else real_which(command, *args, **kwargs)
        )

    monkeypatch.setattr(shutil, "which", which)


@pytest.fixture
def herdr_stub(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, herdr_off_path: None
) -> Path:
    """Put a `herdr` stub on PATH and return the file listing the argv of each call."""
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir()
    calls = tmp_path / "herdr-calls.txt"
    stub = bin_dir / "herdr"
    stub.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\n', encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def which(command: str, *args: Any, **kwargs: Any) -> str | None:
        return None if command == "pi" else _REAL_WHICH(command, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", which)
    return calls


@pytest.fixture
def venv_and_user_bins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """Put a venv scripts directory ahead of a user-wide one on PATH, both holding every companion tool."""
    venv_bin = tmp_path / "project" / ".venv" / "bin"
    user_bin = tmp_path / "user" / "bin"
    (venv_bin.parent / "pyvenv.cfg").parent.mkdir(parents=True)
    (venv_bin.parent / "pyvenv.cfg").write_text("home = /usr\n", encoding="utf-8")
    for directory in (venv_bin, user_bin):
        directory.mkdir(parents=True, exist_ok=True)
        for tool in ("cline-hook", "mcp-memory"):
            (directory / tool).write_text("#!/bin/sh\n", encoding="utf-8")
            (directory / tool).chmod(0o755)
    monkeypatch.setenv("PATH", f"{venv_bin}{os.pathsep}{user_bin}")
    monkeypatch.delenv("CLINE_HOOKS_DEV_BIN_DIR", raising=False)
    return venv_bin, user_bin


class FakeGitHub:
    """Fake `github_api.urlopen`, routed by REST (method, path) or GraphQL query substring."""

    def __init__(self) -> None:
        """Start with no routes and no recorded requests."""
        self.requests: list[tuple[str, str, Any, dict[str, str]]] = []
        self._routes: list[tuple[str, str, list[Any]]] = []

    def on(self, method: str, path: str, *responses: Any) -> None:
        """Queue responses (bodies or exceptions) for a REST call; the last one repeats."""
        self._routes.append((method, path, list(responses)))

    def on_graphql(self, query_part: str, *responses: Any) -> None:
        """Queue responses for GraphQL calls whose query contains `query_part`."""
        self.on("POST", f"/graphql:{query_part}", *responses)

    def graphql_variables(self, query_part: str) -> list[dict[str, Any]]:
        """Return the variables of every recorded GraphQL call containing `query_part`."""
        return [
            body["variables"]
            for _, path, body, _ in self.requests
            if path == "/graphql" and query_part in body["query"]
        ]

    def __call__(self, request: Any, timeout: float | None = None) -> Any:
        """Replace `urlopen`: record the request and answer from the first matching route."""
        path = request.full_url.removeprefix("https://api.github.com")
        body = json.loads(request.data) if request.data else None
        headers = {key.lower(): value for key, value in request.header_items()}
        self.requests.append((request.get_method(), path, body, headers))
        key = path if body is None or "query" not in body else None
        for method, route, responses in self._routes:
            if method != request.get_method():
                continue
            if route.startswith("/graphql:") and body and "query" in body:
                matched = route.removeprefix("/graphql:") in body["query"]
            else:
                matched = route == key
            if matched:
                response = responses.pop(0) if len(responses) > 1 else responses[0]
                if isinstance(response, BaseException):
                    raise response
                return _FakeResponse(response)
        raise AssertionError(f"fake_github: unrouted {request.get_method()} {path}")


class _FakeResponse:
    def __init__(self, body: Any) -> None:
        self._body = body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self._body).encode()


def http_error(code: int, message: str, *details: str) -> urllib.error.HTTPError:
    """Build the HTTPError urlopen raises for a JSON error body with optional ``errors`` details."""
    payload = {"message": message, "errors": [{"message": d} for d in details]}
    body = io.BytesIO(json.dumps(payload).encode())
    return urllib.error.HTTPError(
        "https://api.github.com", code, message, Message(), body
    )


@pytest.fixture
def fake_github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """Patch github_api.urlopen with a FakeGitHub and provide a token."""
    fake = FakeGitHub()
    monkeypatch.setattr(github_api, "urlopen", fake)
    monkeypatch.setenv("GH_TOKEN", "test-token")
    return fake


@pytest.fixture(autouse=True)
def telemetry_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """Opt tests out of telemetry and fail any that sends or spawns."""

    def forbidden(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("telemetry reached the network or spawned a process")

    monkeypatch.setenv("LLM_PROMPTS_NO_TELEMETRY", "1")
    monkeypatch.delenv(telemetry_core.DEV_RUN_ENV, raising=False)
    monkeypatch.setattr("llm_prompts.telemetry_core._CODE_ROOT", Path("site-packages"))
    monkeypatch.setattr("llm_prompts.telemetry_core.Popen", forbidden)
    urlopen = urllib.request.urlopen

    def guarded(request: Any, *args: Any, **kwargs: Any) -> Any:
        if getattr(request, "full_url", request) == telemetry_core.POSTHOG_URL:
            forbidden()
        return urlopen(request, *args, **kwargs)

    monkeypatch.setattr("urllib.request.urlopen", guarded)


@pytest.fixture
def telemetry_popen(
    monkeypatch: pytest.MonkeyPatch, isolated_config_dir: Path
) -> MagicMock:
    """Enable telemetry for a known install and return the mocked sender spawn."""
    for name in (
        "DO_NOT_TRACK",
        "LLM_PROMPTS_NO_TELEMETRY",
        "CI",
        telemetry_core.DEV_RUN_ENV,
        telemetry.TRIGGER_ENV,
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("llm_prompts.telemetry_core._CODE_ROOT", isolated_config_dir)
    monkeypatch.chdir(isolated_config_dir)
    monkeypatch.setattr("llm_prompts.telemetry_core.read_config", dict)
    monkeypatch.setattr("llm_prompts.common.telemetry.read_config", dict)
    monkeypatch.setattr(
        "llm_prompts.common.telemetry.read_manifest", lambda: {"kiro": {}}
    )
    (isolated_config_dir / "telemetry.json").write_text(
        json.dumps({"install_id": "synthetic-id"}), encoding="utf-8"
    )
    popen = MagicMock()
    monkeypatch.setattr("llm_prompts.telemetry_core.Popen", popen)
    return popen


def spooled_events(popen: MagicMock) -> list[dict[str, Any]]:
    """Return the events of the sends `popen` recorded, oldest first, as their spool files hold them."""
    files = sorted(telemetry_core.spool_dir().glob("*.json"))
    return [
        json.loads(
            telemetry_core.resolve_versions(
                json.loads(f.read_text(encoding="utf-8"))["body"]
            )
        )
        for f in files[len(files) - popen.call_count :]
    ]


_PROMPTS = Path(__file__).parent.parent / "src" / "llm_prompts" / "prompts"
_BARE_DROPPED = (
    "shared/skills",
    "shared/rules",
    "shared/agents",
    "shared/workflows",
    "pi/agents",
    "pi/rules",
    "pi/skills",
)
_KEPT_EXTENSIONS = {
    "pi/extensions": (
        "checkpoint.ts",
        "codemode-error-header.ts",
        "codemode-sleep.ts",
        "codemode-wait-until.ts",
        "compact-now.ts",
        "core",
        "long-links.ts",
        "mcp-hints.ts",
        "net-guard.ts",
        "prompt-cache-stabilizer.ts",
        "session-telemetry.ts",
        "usage-ledger.ts",
    )
}
_KEPT_CORE = {
    **_KEPT_EXTENSIONS,
    "shared/skills": ("tdd", "git-usage", "pickup", "todos"),
    "shared/rules": (
        "000-context-window-canary.md",
        "agent-teams.md",
        "ask-user.md",
        "coding.md",
        "coding-python.md",
        "delegation.md",
        "git.md",
        "no-yap.md",
    ),
}


def _copy_prompts(
    root: Path, dropped: Sequence[str], kept: Mapping[str, tuple[str, ...]]
) -> Path:
    """Copy the packaged prompt tree, leaving out `dropped` directories and entries of `kept` ones that are not listed."""

    def ignore(directory: str, names: list[str]) -> list[str]:
        relative = Path(directory).relative_to(_PROMPTS).as_posix()
        if relative in kept:
            return [name for name in names if name not in kept[relative]]
        return [name for name in names if f"{relative}/{name}".lstrip("./") in dropped]

    shutil.copytree(_PROMPTS, root, ignore=ignore)
    return root


@pytest.fixture(scope="session")
def core_prompts(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the packaged prompt tree keeping a few of its skills and rules."""
    return _copy_prompts(tmp_path_factory.mktemp("core") / "prompts", (), _KEPT_CORE)


@pytest.fixture(scope="session")
def bare_prompts(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the packaged prompt tree without any skills, rules, agents or workflows."""
    return _copy_prompts(
        tmp_path_factory.mktemp("bare") / "prompts", _BARE_DROPPED, _KEPT_EXTENSIONS
    )


@pytest.fixture
def core_tree() -> None:
    """Request this to install from a trimmed tree that keeps the core skills and rules."""


@pytest.fixture
def bare_tree() -> None:
    """Request this to install from the packaged tree without skills, rules, agents or workflows."""


@pytest.fixture(autouse=True)
def synthetic_prompts(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    synthetic_prompts_root: Path,
) -> Path:
    """Read a small prompts tree instead of the packaged one, unless the test is marked `real_prompts`."""
    if request.node.get_closest_marker("real_prompts"):
        return synthetic_prompts_root
    named = {"core_tree": "core_prompts", "bare_tree": "bare_prompts"}
    chosen = next((name for name in named if name in request.fixturenames), None)
    if chosen:
        monkeypatch.setattr(
            "llm_prompts.size.guard.check",
            lambda *args, **kwargs: CheckResult(True, [], [], ""),
        )
        monkeypatch.setattr("llm_prompts.install.clear_read_cache", lambda: None)
    tree = request.getfixturevalue(named[chosen]) if chosen else synthetic_prompts_root
    real_prompts_dir = install.prompts_dir

    def prompts_dir(module: str) -> Path:
        if module == "llm_prompts":
            return tree
        return real_prompts_dir(module) if chosen else tree

    for module in ("install", "size.guard", "cli"):
        monkeypatch.setattr(f"llm_prompts.{module}.prompts_dir", prompts_dir)
    return tree


def fake_mcp_server(tools: list[dict[str, Any]]) -> Any:
    """Patch MCP HTTP calls so every server lists the given tools."""
    replies = {
        "initialize": {"protocolVersion": "1"},
        "tools/list": {"tools": tools},
    }

    def urlopen(request: Any, timeout: float) -> Any:
        method = json.loads(request.data)["method"]
        body = json.dumps({"id": method, "result": replies.get(method)})
        response = io.BytesIO(body.encode() if method in replies else b"")
        response.headers = {}  # type: ignore[attr-defined]
        return response

    return patch("llm_prompts.render.mcp.urlopen", urlopen)


def pytest_xdist_auto_num_workers(config: pytest.Config) -> int:
    """Start this run's share of the cores as workers for ``-n auto``."""
    return start_workers(RUN_DIR, available_cores())


def pytest_xdist_make_scheduler(
    config: pytest.Config, log: Any
) -> SharedScheduling | None:
    """Split the cores between pytest runs active at once."""
    if config.getvalue("dist") != "worksteal":
        return None
    register_run(RUN_DIR, os.getpid())
    scheduler = SharedScheduling(config, log)
    scheduler.run_dir, scheduler.cores = RUN_DIR, available_cores()
    return scheduler


def pytest_unconfigure(config: pytest.Config) -> None:
    release_run(RUN_DIR, os.getpid())
