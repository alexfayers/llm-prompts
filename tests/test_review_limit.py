"""Tests for the in-flight review limit guard."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import cast
from unittest.mock import MagicMock

import pytest
from cline_hooks.core.plugin import HookResult, HooksPlugin, hookimpl, plugins_override
from cline_hooks.handlers.commands import ParsedCommand

from llm_prompts.guards.review_limit import ReviewLimitGuard


@pytest.fixture(autouse=True)
def guard_loaded() -> Iterator[None]:
    """Load only this guard, with its built-in GitHub source."""
    with plugins_override([ReviewLimitGuard()]):
        yield


@pytest.fixture
def open_prs(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Turn the guards on and report 5 of the user's open PRs in acme/widgets to `gh api`."""
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")
    replies = {
        "user": "me\n",
        "pulls": "me\nother\n" + "me\n" * 4,
        "repos": "acme/widgets\n",
        "graphql": "",
    }
    run = MagicMock(
        side_effect=lambda args, **_: MagicMock(
            returncode=0,
            stdout=next(v for k, v in replies.items() if k in args[4] or k == args[2]),
        )
    )
    monkeypatch.setattr("llm_prompts.guards.review_limit.subprocess.run", run)
    return run


def _guard(command: str) -> HookResult | None:
    return ReviewLimitGuard().on_hook(
        "PreShell",
        logger=logging.getLogger("test"),
        command=command,
        workspace_roots=["/work"],
    )


@pytest.mark.parametrize(
    ("command", "repo", "cwd"),
    [
        ("cd x && gh pr create --fill", "acme/widgets", "/work/x"),
        ("gh pr create --repo other/app --fill", "other/app", "/work"),
        ("gh pr create -R other/app --fill", "other/app", "/work"),
        ("gh pr create --repo=other/app --fill", "other/app", "/work"),
    ],
)
def test_blocks_a_new_pr_at_the_limit_of_the_repo_it_targets(
    open_prs: MagicMock, command: str, repo: str, cwd: str
) -> None:
    result = _guard(command)
    assert result is not None and f"{repo} are open, at the limit of 5" in (
        result.block or ""
    )
    assert open_prs.call_args.kwargs["cwd"] == cwd
    pulls = next(c.args[0] for c in open_prs.call_args_list if "pulls" in c.args[0][4])
    assert pulls[4].startswith(f"repos/{repo}/pulls?state=open")
    assert "--paginate" in pulls


def _queue_one(open_prs: MagicMock, graphql: str | None) -> None:
    rest = open_prs.side_effect

    def run(args: list[str], **kwargs: object) -> MagicMock:
        if args[2] != "graphql":
            return cast("MagicMock", rest(args, **kwargs))
        return MagicMock(returncode=0 if graphql is not None else 1, stdout=graphql)

    open_prs.side_effect = run


def test_a_queued_pr_does_not_count(open_prs: MagicMock) -> None:
    assert _guard("gh pr create --fill") is not None
    _queue_one(open_prs, "1\n")
    assert _guard("gh pr create --fill") is None
    graphql = next(
        c.args[0] for c in open_prs.call_args_list if c.args[0][2] == "graphql"
    )
    assert ["-f", "owner=acme"] == graphql[
        graphql.index("-f") : graphql.index("-f") + 2
    ]
    assert "-F" not in graphql


def test_a_failed_queue_lookup_keeps_the_plain_count(open_prs: MagicMock) -> None:
    _queue_one(open_prs, None)
    assert _guard("gh pr create --fill") is not None


def test_counts_a_repo_named_with_its_host_on_that_host(open_prs: MagicMock) -> None:
    assert _guard("gh pr create --repo ghe.example.com/other/app --fill") is not None
    calls = [c.args[0] for c in open_prs.call_args_list]
    assert any(c[4].startswith("repos/other/app/pulls?") for c in calls)
    assert all(c[-2:] == ["--hostname", "ghe.example.com"] for c in calls)


@pytest.mark.parametrize("command", ["gh pr edit 5 --title x", "git push"])
def test_never_blocks_updates_or_checks_the_count(
    open_prs: MagicMock, command: str
) -> None:
    assert _guard(command) is None
    open_prs.assert_not_called()


@pytest.mark.usefixtures("open_prs")
def test_a_raised_limit_applies_to_the_next_check(isolated_config_dir: Path) -> None:
    (isolated_config_dir / "config.toml").write_text("[reviews]\nmax_in_flight = 6\n")
    assert _guard("gh pr create --fill") is None


@pytest.mark.usefixtures("open_prs")
def test_a_repo_limit_overrides_the_default(isolated_config_dir: Path) -> None:
    (isolated_config_dir / "config.toml").write_text(
        '[reviews]\nmax_in_flight = 9\n\n[reviews.repos]\n"acme/widgets" = 5\n'
    )
    assert _guard("gh pr create --fill") is not None


@pytest.mark.usefixtures("open_prs")
def test_a_repo_limit_matches_the_repo_in_any_case(isolated_config_dir: Path) -> None:
    (isolated_config_dir / "config.toml").write_text(
        '[reviews]\nmax_in_flight = 5\n\n[reviews.repos]\n"ACME/widgets" = 9\n'
    )
    assert _guard("gh pr create --repo Acme/Widgets --fill") is None


def test_a_registered_source_blocks_at_its_limit(
    open_prs: MagicMock, isolated_config_dir: Path
) -> None:
    class FakeSource(HooksPlugin):
        @hookimpl
        def open_reviews(
            self, command: ParsedCommand, cwd: str
        ) -> tuple[str, int] | None:
            return ("team/pkg", 2) if command.name == "review" else None

    (isolated_config_dir / "config.toml").write_text(
        '[reviews.repos]\n"team/pkg" = 2\n'
    )
    with plugins_override([ReviewLimitGuard(), FakeSource()]):
        result = _guard("review --draft")
    assert result is not None and "team/pkg are open, at the limit of 2" in (
        result.block or ""
    )


@pytest.mark.real_io
def test_import_skips_the_shell_parser() -> None:
    check = (
        "import sys, llm_prompts.guards.review_limit; print('bashlex' in sys.modules)"
    )
    completed = subprocess.run(
        [sys.executable, "-c", check], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "False"


@pytest.mark.usefixtures("open_prs")
def test_the_limit_scales_by_the_afk_factor_while_a_session_is_afk(
    isolated_config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = isolated_config_dir / "config.toml"
    config.write_text("[reviews]\nmax_in_flight = 5\n[afk]\nlimit_factor = 2\n")
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path))
    assert _guard("gh pr create --fill") is not None
    afk = tmp_path / "pi-context" / "afk"
    afk.mkdir(parents=True)
    (afk / "session.pid").write_text(str(os.getpid()))
    assert _guard("gh pr create --fill") is None
    config.write_text("[reviews]\nmax_in_flight = 2\n[afk]\nlimit_factor = 2\n")
    result = _guard("gh pr create --fill")
    assert result is not None and "at the limit of 4 (x2 while a session is AFK)" in (
        result.block or ""
    )
    config.write_text("[reviews]\nmax_in_flight = 5\n")
    assert _guard("gh pr create --fill") is not None
    config.write_text("[reviews]\nmax_in_flight = 5\n[afk]\nlimit_factor = 0.5\n")
    result = _guard("gh pr create --fill")
    assert result is not None and "at the limit of 2 (x0.5" in (result.block or "")
