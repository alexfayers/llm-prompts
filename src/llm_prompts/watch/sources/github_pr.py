"""Watch a GitHub pull request through conditional REST requests."""

from __future__ import annotations

import argparse
import base64
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, ClassVar, Self

from ...telemetry_core import read_config
from ..core.source import Fields, WatchError
from .github_triage import is_expected
from .rest import BOOLEAN, PAGE, CachedRest, now, parse_target, resolve_bare

FAILED_CONCLUSIONS = frozenset(
    {"failure", "timed_out", "action_required", "startup_failure"}
)
ADVISORY_CHECK = "automate / rebase-queue"
ADVISORY_WORKFLOW = ".github/workflows/project-automation.yml"
DEFAULT_IGNORED_STATUSES = ("codeowner-review",)
DEPENDENCY_LABEL = "blocked:dependencies"
UNBLOCKED_STATUS = "unblocked"
REVIEW_CONFIG = ".github/review.json"


def _job(run: dict[str, Any]) -> tuple[object, ...] | None:
    """A check's identity across reruns, or None where GitHub gave no stable one."""
    attempt_key: tuple[object, ...] | None = run.get("attempt_key")
    if attempt_key:
        return attempt_key
    suite = (run.get("check_suite") or {}).get("id")
    external_id = run.get("external_id")
    return (run["name"], suite, external_id) if suite and external_id else None


def _is_advisory_workflow(workflow_run: dict[str, Any]) -> bool:
    return str(workflow_run.get("path", "")).split("@")[0] == ADVISORY_WORKFLOW


def _order(run: dict[str, Any]) -> tuple[int, int]:
    return run.get("run_attempt", 0), run["id"]


def _superseded(run: dict[str, Any], runs: list[dict[str, Any]]) -> bool:
    """Whether run was cancelled and a newer run of its workflow has a run of its name."""
    workflow = run.get("workflow")
    return (
        run["conclusion"] == "cancelled"
        and workflow is not None
        and any(
            other["name"] == run["name"]
            and other.get("workflow") == workflow
            and other["workflow_run"] > run["workflow_run"]
            for other in runs
        )
    )


def _current(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each job's latest run, plus its earlier cancelled runs unless the latest succeeded, without superseded runs."""
    runs = [run for run in runs if not _superseded(run, runs)]
    latest: dict[tuple[object, ...], dict[str, Any]] = {}
    for run in runs:
        job = _job(run)
        if job and (job not in latest or _order(run) > _order(latest[job])):
            latest[job] = run
    return [
        run
        for run in runs
        if (job := _job(run)) is None
        or run is latest[job]
        or (run["conclusion"] == "cancelled" and latest[job]["conclusion"] != "success")
    ]


def _ignored_statuses() -> set[str]:
    """The commit status contexts that wait on a person, from `ignore_statuses` under `[watch]`."""
    watch = read_config().get("watch")
    names = watch.get("ignore_statuses") if isinstance(watch, dict) else None
    if names is None:
        return set(DEFAULT_IGNORED_STATUSES)
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise WatchError("`ignore_statuses` under `[watch]` must be a list of strings.")
    return set(names)


def blocking_labels(labels: list[str]) -> list[str]:
    return [
        label
        for label in labels
        if label.startswith("blocked") and label != DEPENDENCY_LABEL
    ]


def _ci(
    runs: list[dict[str, Any]], statuses: list[dict[str, Any]], labels: list[str]
) -> str:
    current = _current(runs)
    if any(item["state"] in {"failure", "error"} for item in statuses) or any(
        run["conclusion"] in FAILED_CONCLUSIONS for run in current
    ):
        return "fail"
    ignored = _ignored_statuses()
    if DEPENDENCY_LABEL in labels and not blocking_labels(labels):
        ignored.add(UNBLOCKED_STATUS)
    machine = [item for item in statuses if item["context"] not in ignored]
    if any(run["status"] != "completed" for run in current) or any(
        item["state"] == "pending" for item in machine
    ):
        return "pending"
    return (
        "cancelled"
        if any(run["conclusion"] == "cancelled" for run in current)
        else "pass"
        if runs or machine
        else "none"
    )


def _approved(reviews: list[dict[str, Any]]) -> bool:
    latest = {
        review["user"]["login"]: review["state"]
        for review in reviews
        if review["state"] in {"APPROVED", "CHANGES_REQUESTED", "DISMISSED"}
    }
    return "APPROVED" in latest.values() and "CHANGES_REQUESTED" not in latest.values()


class GithubPrDiscovery(CachedRest):
    """Lists the open pull requests an author has in each repo, and those closed since the last call, through conditional REST requests."""

    def __init__(self, author: str, repos: Sequence[str], head: str | None) -> None:
        """List pull requests by author (``@me`` is the signed-in user) in repos."""
        super().__init__()
        self._author = author
        self._repos = repos
        self._head = head
        self._since = now()

    def describe(self) -> str:
        """Return the label named when a listing fails."""
        return f"gh-pr {', '.join(self._repos)}"

    def __call__(self) -> list[GithubPrSource]:
        """Return a source for each open pull request found now and each one closed since the last call."""
        author = (
            self._get("user")[0]["login"] if self._author == "@me" else self._author
        )
        since, self._since = self._since, now()
        found = []
        for repo in self._repos:
            found += [
                GithubPrSource(repo, pull["number"], self._head)
                for pull in self._get_all(f"repos/{repo}/pulls?state=open&per_page=100")
                if pull["user"]["login"].lower() == author.lower()
            ]
            # shortcut: only the 100 most recently updated closed PRs are read, page on if a poll gap can close more.
            closed, _ = self._get(
                f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page=100"
            )
            found += [
                GithubPrSource(repo, pull["number"], self._head)
                for pull in closed
                if pull["user"]["login"].lower() == author.lower()
                and pull["closed_at"] >= since
            ]
        return found


class GithubPrSource(CachedRest):
    """Reports a pull request's state, reviews, head commit and check results."""

    name: ClassVar[str] = "gh-pr"
    default_interval: ClassVar[float] = 30.0
    aliases: ClassVar[Mapping[str, Sequence[str]]] = {
        "merged": ["merged=true"],
        "ci": ["ci=pass", "ci=fail", "ci=cancelled", "ci=approval"],
        "ready": ["ready=true"],
        "approval": ["ci=approval"],
        "update": ["changed:reviews"],
        "comments": ["changed:comments"],
        "conflicts": ["conflicts=true"],
        "blocked": ["blocked=true"],
    }
    terminal: ClassVar[Sequence[str]] = ["merged=true", "state=CLOSED"]
    values: ClassVar[Mapping[str, Sequence[str]]] = {
        "state": ["OPEN", "CLOSED"],
        "merged": BOOLEAN,
        "approved": BOOLEAN,
        "ci": ["pass", "fail", "cancelled", "pending", "approval", "none"],
        "conflicts": BOOLEAN,
        "draft": BOOLEAN,
        "auto_merge": BOOLEAN,
        "ready": BOOLEAN,
        "blocked": BOOLEAN,
    }

    def __init__(self, repo: str, number: int, head: str | None) -> None:
        """Watch pull request number in repo, reporting ``ci=pending`` until head is the PR's head."""
        super().__init__()
        self._repo, self._number, self._head = repo, number, head

    @classmethod
    def add_arguments(cls, parser: argparse.ArgumentParser) -> None:
        """Add the target and head arguments."""
        parser.add_argument(
            "target",
            nargs="*",
            type=parse_target,
            help="PR numbers, owner/repo#number or PR URLs. Any match stops the watch.",
        )
        parser.add_argument(
            "--author",
            help="With --repo and --follow, also watch every open PR this user (or @me) has, picking up new ones.",
        )
        parser.add_argument(
            "--repo",
            action="append",
            default=[],
            help="owner/repo to list --author's PRs in, and, given once, the repo of bare PR numbers. Repeat for several.",
        )
        parser.add_argument(
            "--head",
            help="Report ci=pending until the PR's head commit starts with this.",
        )

    @classmethod
    def from_args(cls, args: argparse.Namespace) -> list[Self]:
        """Build one source per target from parsed arguments."""
        if args.author and not (args.repo and args.follow):
            raise SystemExit("watch: --author needs --repo and --follow.")
        if not args.target and not args.author:
            raise SystemExit("watch: give a PR target or --author.")
        return [
            cls(repo, number, args.head)
            for repo, number in resolve_bare(args.target, args.repo)
        ]

    @classmethod
    def discoverer(cls, args: argparse.Namespace) -> GithubPrDiscovery | None:
        """Return the lister of --author's open PRs, or None without --author."""
        return (
            GithubPrDiscovery(args.author, args.repo, args.head)
            if args.author
            else None
        )

    def describe(self) -> str:
        """Return the short label printed with the result."""
        return f"gh-pr {self._repo}#{self._number}"

    @property
    def state_key(self) -> str:
        """Return the key its cached responses are stored under."""
        return f"{self._repo}#{self._number}"

    def _approval_comment(self) -> str | None:
        """The approval comment text from the repo's review config, or None without one."""
        data, _ = self._get(
            f"repos/{self._repo}/contents/{REVIEW_CONFIG}", optional=True
        )
        return (
            None
            if data is None
            else str(json.loads(base64.b64decode(data["content"]))["approvalComment"])
        )

    def _is_advisory(self, run: dict[str, Any]) -> bool:
        """Whether run is the rebase-queue job of the project automation workflow."""
        return run["name"] == ADVISORY_CHECK and _is_advisory_workflow(
            self._workflow_run(run) or {}
        )

    def _workflow_run(self, run: dict[str, Any]) -> dict[str, Any] | None:
        """The workflow run behind run, or None where it cannot be read."""
        ids = re.search(r"/actions/runs/(\d+)/", run.get("details_url") or "")
        if not ids:
            return None
        try:
            data, _ = self._get(f"repos/{self._repo}/actions/runs/{ids[1]}")
        except WatchError:
            return None
        return data if isinstance(data, dict) else None

    def _awaits_approval(self, suite: dict[str, Any]) -> bool:
        """Whether suite waits for a maintainer, outside the project automation workflow."""
        if suite.get("conclusion") != "action_required":
            return False
        try:
            data, _ = self._get(
                f"repos/{self._repo}/actions/runs?check_suite_id={suite.get('id')}"
            )
        except WatchError:
            return True
        return not any(map(_is_advisory_workflow, data.get("workflow_runs", [])))

    def _with_attempt(self, run: dict[str, Any]) -> dict[str, Any]:
        """Tag run with its workflow run and attempt when each attempt has one job of its name."""
        ids = re.search(r"/actions/runs/(\d+)/job/(\d+)", run.get("details_url") or "")
        if not ids:
            return run
        try:
            jobs = self._get_all(
                f"repos/{self._repo}/actions/runs/{ids[1]}/jobs?filter=all&per_page=100",
                "jobs",
            )
        except WatchError:
            return run
        named = [job for job in jobs if job.get("name") == run["name"]]
        this = [job for job in named if str(job.get("id")) == ids[2]]
        attempts = [job.get("run_attempt") for job in named]
        if (
            len(this) != 1
            or len(attempts) != len(set(attempts))
            or not all(type(attempt) is int and attempt > 0 for attempt in attempts)
        ):
            return run
        return {
            **run,
            "attempt_key": (run["name"], ids[1]),
            "run_attempt": this[0]["run_attempt"],
        }

    def _with_workflow(self, run: dict[str, Any]) -> dict[str, Any]:
        """Tag run with its workflow and workflow run where GitHub gives both."""
        data = self._workflow_run(run)
        if data is None:
            return {
                **run,
                "workflow_unknown": "/actions/runs/" in (run.get("details_url") or ""),
            }
        workflow, workflow_run = data.get("workflow_id"), data.get("id")
        return (
            {**run, "workflow": workflow, "workflow_run": workflow_run}
            if workflow is not None and isinstance(workflow_run, int)
            else run
        )

    def _rerun_may_follow(self, sha: str, runs: list[dict[str, Any]]) -> bool:
        """Whether a newer workflow run may still replace a cancelled run on sha."""
        workflow_runs, _ = self._get(
            f"repos/{self._repo}/actions/runs?head_sha={sha}&per_page=100",
            optional=True,
        )
        return any(run.get("workflow_unknown") for run in runs) or any(
            run.get("status") != "completed" and not _is_advisory_workflow(run)
            for run in (workflow_runs or {}).get("workflow_runs", [])
        )

    def _with_attempts(self, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Tag the runs that share their check name, the only ones a rerun can replace."""
        names = [run["name"] for run in runs]
        return [
            self._with_workflow(self._with_attempt(run))
            if names.count(run["name"]) > 1
            else run
            for run in runs
        ]

    def poll(self) -> Fields:
        """Return the pull request's current fields."""
        pulls = f"repos/{self._repo}/pulls/{self._number}"
        pull, _ = self._get(pulls)
        sha = pull["head"]["sha"]
        labels = sorted(label["name"] for label in pull["labels"])
        reviews = self._get_all(f"{pulls}/reviews{PAGE}")
        approval = self._approval_comment() if pull.get("comments") else None
        owner = self._repo.partition("/")[0]
        author = (pull.get("user") or {}).get("login")
        comments = [
            f"{kind}{comment['id']}"
            for kind, path, count in (
                (
                    "i",
                    f"repos/{self._repo}/issues/{self._number}/comments{PAGE}",
                    pull.get("comments"),
                ),
                ("r", f"{pulls}/comments{PAGE}", pull.get("review_comments")),
            )
            for comment in self._comments(path, count or 0)
            if not is_expected(comment, owner, approval)
            and not (
                comment.get("in_reply_to_id")
                and author
                and (comment.get("user") or {}).get("login") == author
            )
        ]
        if self._head and not sha.startswith(self._head):
            ci = "pending"
        else:
            commit = f"repos/{self._repo}/commits/{sha}"
            runs = self._with_attempts(
                [
                    run
                    for run in self._get_all(
                        f"{commit}/check-runs?filter=all&per_page=100", "check_runs"
                    )
                    if not self._is_advisory(run)
                ]
            )
            ci = _ci(runs, self._get_all(f"{commit}/status{PAGE}", "statuses"), labels)
            if ci == "cancelled" and self._rerun_may_follow(sha, runs):
                ci = "pending"
            if ci != "fail" and any(
                self._awaits_approval(suite)
                for suite in self._get_all(
                    f"{commit}/check-suites{PAGE}", "check_suites"
                )
            ):
                ci = "approval"
        return {
            "state": pull["state"].upper(),
            "merged": str(
                (base := pull.get("base") or {}).get("ref")
                == (base.get("repo") or {}).get("default_branch", base.get("ref"))
                and bool(pull["merged"])
            ).lower(),
            "base": base.get("ref", ""),
            "head": sha,
            "approved": str(_approved(reviews)).lower(),
            "reviews": ",".join(sorted(f"{r['id']}:{r['state']}" for r in reviews)),
            "comments": ",".join(sorted(comments)),
            "ci": ci,
            "labels": ",".join(labels),
            "blocked": str(bool(blocking_labels(labels))).lower(),
            "conflicts": str(pull.get("mergeable") is False).lower(),
            "branch": pull["head"]["ref"],
            "draft": str(bool(pull.get("draft"))).lower(),
            "auto_merge": str(pull.get("auto_merge") is not None).lower(),
            "ready": str(not pull.get("draft") and ci == "pass").lower(),
        }
