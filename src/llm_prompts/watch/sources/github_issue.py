"""Watch a GitHub issue through conditional REST requests."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Self
from urllib.parse import urlencode

from ..core.source import Fields, WatchError
from .github_triage import is_expected
from .rest import BOOLEAN, PAGE, CachedRest, now, parse_target, resolve_bare

UNLISTED_LABELS = frozenset({"dependency-dashboard"})
DASHBOARD = ("renovate[bot]", "Dependency Dashboard")


class GithubIssueDiscovery(CachedRest):
    """Lists the open issues matching the filters in each repo, and those closed since the last call.

    Pull requests and Renovate dashboards (an ``UNLISTED_LABELS`` label, or the ``DASHBOARD`` author and title)
    are left out, unless the labels filter names an ``UNLISTED_LABELS`` label.
    """

    def __init__(self, filters: Mapping[str, str], repos: Sequence[str]) -> None:
        """List issues in repos by the creator, assignee and labels filters, where ``@me`` is the signed-in user."""
        super().__init__()
        self._filters = filters
        self._repos = repos
        self._since = now()

    def describe(self) -> str:
        """Return the label named when a listing fails."""
        return f"gh-issue {', '.join(self._repos)}"

    def __call__(self) -> list[GithubIssueSource]:
        """Return a source for each open issue found now and each one closed since the last call."""
        me = self._get("user")[0]["login"] if "@me" in self._filters.values() else None
        query = urlencode(
            {
                "per_page": 100,
                **{k: me if v == "@me" else v for k, v in self._filters.items()},
            }
        )
        since, self._since = self._since, now()
        unlisted = UNLISTED_LABELS - set(self._filters.get("labels", "").split(","))
        found = []
        for repo in self._repos:
            listed = self._get_all(f"repos/{repo}/issues?state=open&{query}")
            # shortcut: only the 100 most recently updated closed issues are read, page on if a poll gap can close more.
            closed, _ = self._get(
                f"repos/{repo}/issues?state=closed&sort=updated&direction=desc&{query}"
            )
            listed += [item for item in closed if item["closed_at"] >= since]
            found += [
                GithubIssueSource(repo, item["number"])
                for item in listed
                if "pull_request" not in item
                and not (unlisted and _is_dashboard(item, unlisted))
            ]
        return found


def _is_dashboard(item: Mapping[str, Any], unlisted: frozenset[str]) -> bool:
    """Whether an issue carries an unlisted label or is Renovate's dashboard by author and title."""
    return (
        item.get("user", {}).get("login"),
        item.get("title"),
    ) == DASHBOARD or not unlisted.isdisjoint(
        label["name"] for label in item.get("labels", ())
    )


def _discovers(args: argparse.Namespace) -> bool:
    """Whether --repo lists issues, not just names the repo of bare targets."""
    return bool(args.repo) and bool(
        args.author or args.assignee or args.label or not args.target
    )


class GithubIssueSource(CachedRest):
    """Reports an issue's state, labels, assignees, comments and update time."""

    name: ClassVar[str] = "gh-issue"
    default_interval: ClassVar[float] = 30.0
    aliases: ClassVar[Mapping[str, Sequence[str]]] = {
        "closed": ["closed=true"],
        "comments": ["changed:comments"],
        "update": ["changed:updated"],
        "labels": ["changed:labels"],
    }
    terminal: ClassVar[Sequence[str]] = ["state=CLOSED"]
    values: ClassVar[Mapping[str, Sequence[str]]] = {
        "state": ["OPEN", "CLOSED"],
        "closed": BOOLEAN,
    }

    def __init__(self, repo: str, number: int) -> None:
        """Watch issue number in repo."""
        super().__init__()
        self._repo = repo
        self._number = number

    @classmethod
    def add_arguments(cls, parser: argparse.ArgumentParser) -> None:
        """Add the target and filter arguments."""
        parser.add_argument(
            "target",
            nargs="*",
            type=lambda text: parse_target(text, "issue", "issues"),
            help="Issue numbers, owner/repo#number or issue URLs. Any match stops the watch.",
        )
        parser.add_argument(
            "--repo",
            action="append",
            default=[],
            help="The repo of bare issue numbers, given once. With --follow and filters or no targets, also watch every open issue in this owner/repo that the filters match, picking up new ones and leaving out Renovate's Dependency Dashboard unless --label dependency-dashboard is given. Repeat for several.",
        )
        parser.add_argument(
            "--author", help="List only issues this user (or @me) opened."
        )
        parser.add_argument(
            "--assignee", help="List only issues assigned to this user (or @me)."
        )
        parser.add_argument(
            "--label",
            action="append",
            default=[],
            help="List only issues with this label. Repeat to need several.",
        )

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> list[Self]:
        """Build one source per target from parsed arguments."""
        if (args.author or args.assignee or args.label) and not args.repo:
            raise SystemExit("watch: --author, --assignee and --label need --repo.")
        if _discovers(args) and not args.follow:
            raise SystemExit("watch: listing a --repo's issues needs --follow.")
        if not args.target and not args.repo:
            raise SystemExit("watch: give an issue target or --repo.")
        return [
            cls(repo, number) for repo, number in resolve_bare(args.target, args.repo)
        ]

    @classmethod
    def discoverer(cls, args: argparse.Namespace) -> GithubIssueDiscovery | None:
        """Return the lister of the matching open issues, or None without --repo."""
        filters = {
            key: value
            for key, value in (
                ("creator", args.author),
                ("assignee", args.assignee),
                ("labels", ",".join(args.label)),
            )
            if value
        }
        return GithubIssueDiscovery(filters, args.repo) if _discovers(args) else None

    def describe(self) -> str:
        """Return the short label printed with the result."""
        return f"gh-issue {self._repo}#{self._number}"

    @property
    def state_key(self) -> str:
        """Return the key its cached responses are stored under."""
        return f"{self._repo}#{self._number}"

    def poll(self) -> Fields:
        """Return the issue's current fields."""
        path = f"repos/{self._repo}/issues/{self._number}"
        issue: dict[str, Any] = self._get(path)[0]
        if "pull_request" in issue:
            raise WatchError(
                f"{self._repo}#{self._number} is a pull request. Use watch gh-pr."
            )
        owner = self._repo.partition("/")[0]
        comments = [
            str(comment["id"])
            for comment in self._comments(f"{path}/comments{PAGE}", issue["comments"])
            if not is_expected(comment, owner, None)
        ]
        return {
            "state": issue["state"].upper(),
            "closed": str(issue["state"] == "closed").lower(),
            "labels": ",".join(sorted(label["name"] for label in issue["labels"])),
            "assignees": ",".join(sorted(user["login"] for user in issue["assignees"])),
            "comments": ",".join(sorted(comments)),
            "updated": issue["updated_at"],
        }
