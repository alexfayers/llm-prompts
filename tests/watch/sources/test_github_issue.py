"""Tests for the watch gh-issue source."""

from __future__ import annotations

import argparse
from typing import Any

import pytest
from conftest import FakeSubprocess, run_cli
from test_github_pr import HUMAN, FakeGithub

from llm_prompts.watch.core.runner import watch
from llm_prompts.watch.core.source import WatchError
from llm_prompts.watch.sources.github_issue import (
    GithubIssueDiscovery,
    GithubIssueSource,
)
from llm_prompts.watch.sources.rest import parse_target

ISSUE = "repos/o/r/issues/5"
COMMENTS = f"{ISSUE}/comments?per_page=100"


@pytest.fixture
def github(fake_subprocess: FakeSubprocess) -> FakeGithub:
    return FakeGithub(fake_subprocess)


def issue(github: FakeGithub, **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "state": "open",
        "labels": [{"name": "bug"}],
        "assignees": [{"login": "me"}],
        "comments": 0,
        "updated_at": "2026-01-01T00:00:00Z",
        **fields,
    }
    github.bodies[ISSUE] = body
    return body


def test_gh_issue_reports_state_labels_assignees_and_update_time(
    github: FakeGithub,
) -> None:
    issue(github)

    assert GithubIssueSource("o/r", 5).poll() == {
        "state": "OPEN",
        "closed": "false",
        "labels": "bug",
        "assignees": "me",
        "comments": "",
        "updated": "2026-01-01T00:00:00Z",
    }


def test_gh_issue_comments_change_only_on_a_comment_from_a_person(
    github: FakeGithub,
) -> None:
    body = issue(github)
    source = GithubIssueSource("o/r", 5)
    first = source.poll()["comments"]

    body["comments"] = 2
    github.bodies[COMMENTS] = [
        {"id": 1, "user": HUMAN, "body": "[LLM] triaged"},
        {"id": 2, "user": {"login": "ci", "type": "Bot"}, "body": "stale"},
    ]
    assert source.poll()["comments"] == first

    body["comments"] = 3
    github.bodies[COMMENTS] += [{"id": 3, "user": HUMAN, "body": "still broken"}]  # type: ignore[operator]
    assert source.poll()["comments"] == "3"


@pytest.mark.parametrize(
    ("until", "code"),
    [("closed", 0), ("label=wont*", 0), ("label=docs", 124), ("update", 124)],
)
def test_gh_issue_stops_on_its_conditions(
    github: FakeGithub, until: str, code: int
) -> None:
    issue(github, state="closed", labels=[{"name": "bug"}, {"name": "wontfix"}])

    assert (
        watch([GithubIssueSource("o/r", 5)], [until], interval=0, timeout=0.05) == code
    )


def test_gh_issue_discovery_lists_matching_issues_but_not_pull_requests_or_dashboards(
    github: FakeGithub, capsys: pytest.CaptureFixture[str]
) -> None:
    issue(github)
    github.bodies["user"] = {"login": "me"}
    query = "per_page=100&assignee=me&labels=bug%2Cp1"
    github.bodies[f"repos/o/r/issues?state=open&{query}"] = [
        {"number": 5},
        {"number": 6, "pull_request": {}},
        {"number": 7, "labels": [{"name": "dependency-dashboard"}]},
        {
            "number": 8,
            "user": {"login": "renovate[bot]"},
            "title": "Dependency Dashboard",
        },
    ]
    github.bodies[
        f"repos/o/r/issues?state=closed&sort=updated&direction=desc&{query}"
    ] = []
    discovery = GithubIssueDiscovery({"assignee": "@me", "labels": "bug,p1"}, ["o/r"])

    code = watch(
        [], ["closed"], interval=0, timeout=0.05, follow=True, discover=discovery
    )

    assert code == 124
    assert "o/r#6" not in capsys.readouterr().out
    assert [source.describe() for source in discovery()] == ["gh-issue o/r#5"]


def test_gh_issue_discovery_lists_dashboards_when_the_label_filter_names_them(
    github: FakeGithub,
) -> None:
    query = "per_page=100&labels=dependency-dashboard"
    github.bodies[f"repos/o/r/issues?state=open&{query}"] = [
        {"number": 7, "labels": [{"name": "dependency-dashboard"}]},
        {
            "number": 8,
            "user": {"login": "renovate[bot]"},
            "title": "Dependency Dashboard",
        },
    ]
    github.bodies[
        f"repos/o/r/issues?state=closed&sort=updated&direction=desc&{query}"
    ] = []
    discovery = GithubIssueDiscovery({"labels": "dependency-dashboard"}, ["o/r"])

    assert [source.describe() for source in discovery()] == [
        "gh-issue o/r#7",
        "gh-issue o/r#8",
    ]


def test_gh_issue_follow_exits_on_a_closed_issue(
    github: FakeGithub, capsys: pytest.CaptureFixture[str]
) -> None:
    issue(github, state="closed")

    assert (
        watch(
            [GithubIssueSource("o/r", 5)],
            ["comments"],
            interval=0,
            timeout=5,
            follow=True,
        )
        == 0
    )
    assert capsys.readouterr().out.startswith("gh-issue o/r#5: ")


def test_gh_issue_discovery_adds_only_issues_closed_since_the_last_call(
    github: FakeGithub, monkeypatch: pytest.MonkeyPatch
) -> None:
    github.bodies["repos/o/r/issues?state=open&per_page=100"] = []
    github.bodies[
        "repos/o/r/issues?state=closed&sort=updated&direction=desc&per_page=100"
    ] = [
        {"number": 7, "closed_at": "2026-01-01T00:05:00Z"},
        {"number": 8, "closed_at": "2026-01-01T00:01:00Z"},
    ]
    clock = iter(["2026-01-01T00:03:00Z", "2026-01-01T00:10:00Z"])
    monkeypatch.setattr(
        "llm_prompts.watch.sources.github_issue.now", lambda: next(clock)
    )
    discovery = GithubIssueDiscovery({}, ["o/r"])

    assert [source.describe() for source in discovery()] == ["gh-issue o/r#7"]


def test_gh_issue_refuses_a_pull_request(github: FakeGithub) -> None:
    issue(github, pull_request={})

    with pytest.raises(WatchError, match="is a pull request"):
        GithubIssueSource("o/r", 5).poll()


def test_issue_target_parses_an_issue_url_and_names_the_kind_when_invalid() -> None:
    assert parse_target("https://github.com/o/r/issues/5", "issue", "issues") == (
        "o/r",
        5,
    )
    with pytest.raises(argparse.ArgumentTypeError, match="invalid issue target 'x'"):
        parse_target("x", "issue", "issues")


def test_gh_issue_bare_number_is_in_the_only_repo(
    github: FakeGithub, monkeypatch: pytest.MonkeyPatch
) -> None:
    issue(github, state="closed")

    assert (
        run_cli(monkeypatch, "gh-issue", "5", "--repo", "o/r", "--until", "closed") == 0
    )
