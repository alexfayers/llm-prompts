"""Tests for the watch gh-pr source."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeSubprocess, run_cli

from llm_prompts import contribute
from llm_prompts.home import live_dir
from llm_prompts.watch.core.runner import watch
from llm_prompts.watch.core.store import Persisted
from llm_prompts.watch.sources.github_pr import GithubPrDiscovery, GithubPrSource


class FakeGithub:
    """Serves ``gh api -i`` reads by path, answering a matching ETag with a 304."""

    def __init__(self, fake_subprocess: FakeSubprocess) -> None:
        self.bodies: dict[str, object] = {}
        self.next_pages: dict[str, str] = {}
        self.requests: list[list[str]] = []
        fake_subprocess.on_match(
            lambda argv: argv[:3] == ["gh", "api", "-i"],
            side_effect=self._respond,
        )

    def _respond(
        self, argv: list[str], kwargs: dict[str, Any]
    ) -> subprocess.CompletedProcess[str]:
        self.requests.append(argv)
        path = argv[3]
        if path not in self.bodies:
            return subprocess.CompletedProcess(
                argv, 1, "HTTP/2.0 404 Not Found\n\n", "gh: HTTP 404"
            )
        etag = f'"{hash(json.dumps(self.bodies[path], sort_keys=True))}"'
        headers = f"Etag: {etag}\n"
        if f"If-None-Match: {etag}" in argv:
            return subprocess.CompletedProcess(
                argv, 1, f"HTTP/2.0 304 Not Modified\n{headers}\n", "gh: HTTP 304"
            )
        if path in self.next_pages:
            headers += f'Link: <{self.next_pages[path]}>; rel="next"\n'
        body = json.dumps(self.bodies[path])
        return subprocess.CompletedProcess(
            argv, 0, f"HTTP/2.0 200 OK\n{headers}\n{body}", ""
        )

    def pr(
        self, runs: list[dict[str, Any]] | None = None, labels: tuple[str, ...] = ()
    ) -> None:
        self.bodies["repos/o/r/pulls/7"] = {
            "state": "open",
            "merged": False,
            "draft": False,
            "auto_merge": None,
            "head": {"sha": "abc123", "ref": "feature"},
            "labels": [{"name": name} for name in labels],
            "user": AUTHOR,
        }
        self.bodies["repos/o/r/pulls/7/reviews?per_page=100"] = []
        self.bodies["repos/o/r/commits/abc123/check-runs?filter=all&per_page=100"] = {
            "check_runs": [
                {
                    "id": i,
                    "name": f"check-{i}",
                    "check_suite": {"id": 1},
                    "external_id": run.get("name", f"check-{i}"),
                    **run,
                }
                for i, run in enumerate(runs or [])
            ]
        }
        self.bodies["repos/o/r/commits/abc123/check-suites?per_page=100"] = {
            "check_suites": []
        }
        self.bodies["repos/o/r/commits/abc123/status?per_page=100"] = {
            "state": "pending",
            "total_count": 0,
            "statuses": [],
        }

    def status(self, *statuses: tuple[str, str]) -> None:
        """Serve a combined status built from (context, state) pairs."""
        states = {state for _, state in statuses}
        self.bodies["repos/o/r/commits/abc123/status?per_page=100"] = {
            "state": next(
                (s for s in ("failure", "error", "pending") if s in states), "success"
            ),
            "total_count": len(statuses),
            "statuses": [
                {"context": context, "state": state} for context, state in statuses
            ],
        }


@pytest.fixture
def github(fake_subprocess: FakeSubprocess) -> FakeGithub:
    return FakeGithub(fake_subprocess)


@pytest.mark.parametrize(("head", "ci"), [(None, "fail"), ("def456", "pending")])
def test_gh_pr_ci_fails_over_pending_until_the_head_matches(
    github: FakeGithub, head: str | None, ci: str
) -> None:
    github.pr(
        [
            {"status": "completed", "conclusion": "failure"},
            {"status": "in_progress", "conclusion": None},
        ]
    )

    assert GithubPrSource("o/r", 7, head).poll()["ci"] == ci


def advisory_pr(github: FakeGithub, workflow_path: str) -> None:
    github.pr(
        [
            {
                "name": "automate / rebase-queue",
                "details_url": "https://github.com/o/r/actions/runs/5/job/6",
                "status": "completed",
                "conclusion": "cancelled",
            },
            {"name": "test", "status": "completed", "conclusion": "success"},
        ]
    )
    github.bodies["repos/o/r/actions/runs/5"] = {"path": workflow_path}


def test_gh_pr_ci_ignores_the_cancelled_rebase_queue_job(github: FakeGithub) -> None:
    advisory_pr(github, ".github/workflows/project-automation.yml")

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pass"


def test_gh_pr_ci_keeps_a_cancelled_job_of_the_same_name_from_another_workflow(
    github: FakeGithub,
) -> None:
    advisory_pr(github, ".github/workflows/ci.yml")

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "cancelled"


@pytest.mark.parametrize(
    "identity",
    [{"check_suite": {"id": None}}, {"external_id": None}, {"check_suite": None}],
)
def test_gh_pr_ci_aggregates_a_run_without_a_stable_identity(
    github: FakeGithub, identity: dict[str, Any]
) -> None:
    github.pr(
        [
            {
                "id": 1,
                "name": "test",
                "status": "completed",
                "conclusion": "cancelled",
                **identity,
            },
            {
                "id": 2,
                "name": "test",
                "status": "completed",
                "conclusion": "success",
                **identity,
            },
        ]
    )

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "cancelled"


@pytest.mark.parametrize("details_url", [None, "https://example.test/job/6"])
def test_gh_pr_ci_aggregates_a_rebase_queue_job_it_cannot_trace_to_a_workflow(
    github: FakeGithub, details_url: str | None
) -> None:
    github.pr(
        [
            {
                "name": "automate / rebase-queue",
                "details_url": details_url,
                "status": "completed",
                "conclusion": "cancelled",
            }
        ]
    )

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "cancelled"


def test_gh_pr_ci_aggregates_a_rebase_queue_job_when_the_workflow_lookup_fails(
    github: FakeGithub,
) -> None:
    advisory_pr(github, ".github/workflows/project-automation.yml")
    del github.bodies["repos/o/r/actions/runs/5"]

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "cancelled"


@pytest.mark.parametrize(
    ("first", "second", "ci"),
    [("success", "failure", "fail"), ("cancelled", "success", "cancelled")],
)
def test_gh_pr_ci_does_not_let_a_job_hide_another_job_with_the_same_name(
    github: FakeGithub, first: str, second: str, ci: str
) -> None:
    github.pr(
        [
            {
                "id": 1,
                "name": "test",
                "external_id": "a",
                "status": "completed",
                "conclusion": first,
            },
            {
                "id": 2,
                "name": "test",
                "external_id": "b",
                "status": "completed",
                "conclusion": second,
            },
        ]
    )

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == ci


def rerun_pr(
    github: FakeGithub, job_attempts: list[tuple[int, int | str | None]]
) -> None:
    """A failed then a successful run of job `test`, whose jobs are (id, run_attempt)."""
    github.pr(
        [
            {
                "id": 6,
                "name": "test",
                "external_id": "first",
                "details_url": "https://github.com/o/r/actions/runs/5/job/6",
                "status": "completed",
                "conclusion": "failure",
            },
            {
                "id": 7,
                "name": "test",
                "external_id": "second",
                "details_url": "https://github.com/o/r/actions/runs/5/job/7",
                "status": "completed",
                "conclusion": "success",
            },
        ]
    )
    github.bodies["repos/o/r/actions/runs/5/jobs?filter=all&per_page=100"] = {
        "jobs": [
            {"id": job, "name": "test"}
            | ({} if attempt == "missing" else {"run_attempt": attempt})
            for job, attempt in job_attempts
        ]
    }


def test_gh_pr_ci_matches_a_rerun_attempt_whose_external_id_changed(
    github: FakeGithub,
) -> None:
    rerun_pr(github, [(6, 1), (7, 2)])

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pass"


def test_gh_pr_ci_does_not_match_attempts_when_two_jobs_share_a_name(
    github: FakeGithub,
) -> None:
    rerun_pr(github, [(6, 1), (7, 2), (8, 2)])

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "fail"


@pytest.mark.parametrize("attempt", ["missing", None, 0, "2"])
def test_gh_pr_ci_does_not_match_attempts_when_one_has_no_valid_attempt_number(
    github: FakeGithub, attempt: int | str | None
) -> None:
    rerun_pr(github, [(6, 1), (7, attempt), (8, "missing")])

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "fail"


def test_gh_pr_ci_does_not_match_attempts_when_the_jobs_lookup_fails(
    github: FakeGithub,
) -> None:
    rerun_pr(github, [(6, 1), (7, 2)])
    del github.bodies["repos/o/r/actions/runs/5/jobs?filter=all&per_page=100"]

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "fail"


def test_gh_pr_lists_every_check_run_attempt(github: FakeGithub) -> None:
    github.pr()

    GithubPrSource("o/r", 7, None).poll()

    assert "repos/o/r/commits/abc123/check-runs?filter=all&per_page=100" in {
        argv[3] for argv in github.requests
    }


def test_gh_pr_ci_passes_when_a_failed_run_was_rerun_successfully(
    github: FakeGithub,
) -> None:
    github.pr(
        [
            {"id": 1, "name": "test", "status": "completed", "conclusion": "failure"},
            {"id": 2, "name": "test", "status": "completed", "conclusion": "success"},
        ]
    )

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pass"


RERUN_CONCLUSIONS = [("success", "pass"), ("skipped", "cancelled"), ("failure", "fail")]


@pytest.mark.parametrize(("rerun", "ci"), RERUN_CONCLUSIONS)
def test_gh_pr_ci_keeps_a_cancelled_run_until_its_rerun_succeeds(
    github: FakeGithub, rerun: str, ci: str
) -> None:
    github.pr(
        [
            {"id": 1, "name": "test", "status": "completed", "conclusion": "cancelled"},
            {"id": 2, "name": "test", "status": "completed", "conclusion": rerun},
        ]
    )

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == ci


@pytest.mark.parametrize(
    ("name", "suite"), [("test", 2), ("lint", 1)], ids=["workflow", "name"]
)
def test_gh_pr_ci_keeps_a_cancelled_run_when_another_check_succeeds(
    github: FakeGithub, name: str, suite: int
) -> None:
    github.pr(
        [
            {"id": 1, "name": "test", "status": "completed", "conclusion": "cancelled"},
            {
                "id": 2,
                "name": name,
                "check_suite": {"id": suite},
                "status": "completed",
                "conclusion": "success",
            },
        ]
    )

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "cancelled"


@pytest.mark.parametrize(
    ("newer_workflow", "newer_run", "newer", "listed", "ci"),
    [
        (3, 8, "success", "completed", "pass"),
        (3, 8, "failure", "completed", "fail"),
        (4, 8, "success", "completed", "cancelled"),
        (3, 2, "success", "completed", "cancelled"),
        (None, 8, "success", "completed", "pending"),
        (4, 8, "success", "queued", "pending"),
        (4, 8, "success", "queued automation", "cancelled"),
    ],
    ids=[
        "superseded",
        "newer-fails",
        "other-workflow",
        "older-run",
        "lookup-fails",
        "queued-run",
        "queued-automation-run",
    ],
)
def test_gh_pr_ci_drops_a_cancelled_run_a_newer_run_of_its_workflow_replaced(
    github: FakeGithub,
    newer_workflow: int | None,
    newer_run: int,
    newer: str,
    listed: str,
    ci: str,
) -> None:
    github.pr(
        [
            {
                "id": 1,
                "name": "unblocked",
                "details_url": "https://github.com/o/r/actions/runs/5/job/1",
                "status": "completed",
                "conclusion": "cancelled",
            },
            {
                "id": 2,
                "name": "unblocked",
                "check_suite": {"id": 2},
                "details_url": f"https://github.com/o/r/actions/runs/{newer_run}/job/2",
                "status": "completed",
                "conclusion": newer,
            },
        ]
    )
    github.bodies.update(
        {
            "repos/o/r/actions/runs/5": {"id": 5, "workflow_id": 3},
            "repos/o/r/actions/runs?head_sha=abc123&per_page=100": {
                "workflow_runs": [
                    {
                        "id": 9,
                        "status": listed.split()[0],
                        "path": ".github/workflows/project-automation.yml"
                        if "automation" in listed
                        else ".github/workflows/ci.yml",
                    }
                ]
            },
        }
    )
    if newer_workflow is not None:
        github.bodies[f"repos/o/r/actions/runs/{newer_run}"] = {
            "id": newer_run,
            "workflow_id": newer_workflow,
        }

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == ci


def test_gh_pr_ci_fails_when_a_commit_status_fails(github: FakeGithub) -> None:
    github.pr([{"status": "completed", "conclusion": "success"}])
    github.status(("dependencies", "failure"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "fail"


def test_gh_pr_ci_ignores_a_pending_owner_review_status_when_runs_passed(
    github: FakeGithub,
) -> None:
    github.pr([{"status": "completed", "conclusion": "success"}])
    github.status(("dependencies", "success"), ("codeowner-review", "pending"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pass"


def test_gh_pr_ci_ignores_the_unblocked_status_when_only_dependencies_block(
    github: FakeGithub,
) -> None:
    github.pr(
        [{"status": "completed", "conclusion": "success"}],
        labels=("blocked:dependencies",),
    )
    github.status(("unblocked", "pending"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pass"


def test_gh_pr_ci_waits_on_the_unblocked_status_beside_another_blocked_label(
    github: FakeGithub,
) -> None:
    github.pr(
        [{"status": "completed", "conclusion": "success"}],
        labels=("blocked:dependencies", "blocked:checks"),
    )
    github.status(("unblocked", "pending"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pending"


def test_gh_pr_ci_ignores_a_pending_owner_review_status_with_no_runs(
    github: FakeGithub,
) -> None:
    github.pr()
    github.status(("codeowner-review", "pending"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "none"


def test_gh_pr_ci_ignores_the_statuses_the_config_names(
    github: FakeGithub, isolated_config_dir: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        '[watch]\nignore_statuses = ["human-wait"]\n', encoding="utf-8"
    )
    github.pr([{"status": "completed", "conclusion": "success"}])
    github.status(("human-wait", "pending"), ("codeowner-review", "pending"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pending"
    github.status(("human-wait", "pending"))
    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pass"


def test_gh_pr_ci_stays_pending_while_a_status_on_a_later_page_is_pending(
    github: FakeGithub,
) -> None:
    github.pr([{"status": "completed", "conclusion": "success"}])
    github.status(("dependencies", "success"))
    first = "repos/o/r/commits/abc123/status?per_page=100"
    second = "https://api.github.com/repositories/1/commits/abc123/status?page=2"
    github.next_pages[first] = second
    github.bodies[second] = {
        "state": "success",
        "total_count": 2,
        "statuses": [{"context": "late", "state": "pending"}],
    }

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pending"


def test_gh_pr_ci_stays_pending_while_a_machine_status_is_pending(
    github: FakeGithub,
) -> None:
    github.pr([{"status": "completed", "conclusion": "success"}])
    github.status(("dependencies", "pending"), ("codeowner-review", "success"))

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == "pending"


def test_gh_pr_ci_fails_on_a_failed_run_on_a_later_page(github: FakeGithub) -> None:
    github.pr([{"status": "completed", "conclusion": "success"}])
    first = "repos/o/r/commits/abc123/check-runs?filter=all&per_page=100"
    second = "https://api.github.com/repositories/1/commits/abc123/check-runs?page=2"
    github.next_pages[first] = second
    github.bodies[second] = {
        "check_runs": [
            {
                "id": 9,
                "name": "late",
                "check_suite": {"id": 1},
                "status": "completed",
                "conclusion": "failure",
            }
        ]
    }
    source = GithubPrSource("o/r", 7, None)

    assert source.poll()["ci"] == "fail"
    assert source.poll()["ci"] == "fail"


def test_gh_pr_sends_etags_reuses_fields_on_not_modified_and_sees_dismissals(
    github: FakeGithub,
) -> None:
    github.pr()
    reviews = "repos/o/r/pulls/7/reviews?per_page=100"
    github.bodies[reviews] = [{"id": 1, "user": {"login": "a"}, "state": "APPROVED"}]
    source = GithubPrSource("o/r", 7, None)
    first = source.poll()
    github.requests.clear()

    assert source.poll() == first
    assert all(
        any(a.startswith("If-None-Match: ") for a in argv) for argv in github.requests
    )

    github.bodies[reviews] = [{"id": 1, "user": {"login": "a"}, "state": "DISMISSED"}]

    assert source.poll()["reviews"] != first["reviews"]


def test_gh_pr_a_later_watch_reuses_the_etags_an_earlier_one_stored(
    github: FakeGithub,
) -> None:
    github.pr()
    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)
    github.requests.clear()

    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)

    assert all(
        any(a.startswith("If-None-Match: ") for a in argv) for argv in github.requests
    )


@pytest.mark.parametrize(
    ("merged", "base", "fields"),
    [
        (True, None, "merged=true base="),
        (False, None, "merged=false base="),
        (
            True,
            {"ref": "main", "repo": {"default_branch": "main"}},
            "merged=true base=main",
        ),
        (
            True,
            {"ref": "feature-a", "repo": {"default_branch": "main"}},
            "merged=false base=feature-a",
        ),
    ],
)
def test_gh_pr_follow_exits_on_a_merged_or_closed_pr(
    github: FakeGithub,
    capsys: pytest.CaptureFixture[str],
    merged: bool,
    base: dict[str, Any] | None,
    fields: str,
) -> None:
    github.pr()
    github.bodies["repos/o/r/pulls/7"] = {
        "state": "closed",
        "merged": merged,
        "head": {"sha": "abc123", "ref": "feature"},
        "labels": [],
        **({"base": base} if base else {}),
    }
    source = GithubPrSource("o/r", 7, None)

    assert watch([source], ["ci"], interval=0, timeout=5, follow=True) == 0
    assert capsys.readouterr().out.startswith("gh-pr o/r#7: ") and fields == " ".join(
        f"{key}={source.poll()[key]}" for key in ("merged", "base")
    )


@pytest.mark.parametrize(
    ("until", "label", "code"),
    [
        ("label=blocked:conflicts", "blocked:conflicts", 0),
        ("label=blocked:*", "blocked:conflicts", 0),
        ("label=blocked:checks", "blocked:conflicts", 124),
        ("blocked", "blocked:conflicts", 0),
        ("blocked", "blocked:dependencies", 124),
        ("blocked", "blocked:draft", 0),
    ],
)
def test_gh_pr_stops_while_the_pr_has_a_matching_label(
    github: FakeGithub, until: str, label: str, code: int
) -> None:
    github.pr()
    github.bodies["repos/o/r/pulls/7"]["labels"] = [  # type: ignore[index]
        {"name": "docs"},
        {"name": label},
    ]

    assert (
        watch([GithubPrSource("o/r", 7, None)], [until], interval=0, timeout=0.05)
        == code
    )


@pytest.mark.parametrize(("mergeable", "code"), [(False, 0), (True, 124), (None, 124)])
def test_gh_pr_conflicts_stops_only_once_github_reports_a_conflict(
    github: FakeGithub, mergeable: bool | None, code: int
) -> None:
    github.pr()
    github.bodies["repos/o/r/pulls/7"]["mergeable"] = mergeable  # type: ignore[index]

    assert (
        watch([GithubPrSource("o/r", 7, None)], ["conflicts"], interval=0, timeout=0.05)
        == code
    )


def _block_cache() -> Path:
    blocker = live_dir("cache")
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("")
    return blocker


def test_gh_pr_watch_goes_on_when_the_cache_cannot_be_written(
    github: FakeGithub,
) -> None:
    github.pr()
    _block_cache()

    assert (
        watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)
        == 0
    )


@pytest.mark.parametrize("stored", ["[]", '{"repos/o/r/pulls/7": null}'])
def test_gh_pr_watch_ignores_stored_state_of_the_wrong_shape(
    github: FakeGithub, stored: str
) -> None:
    github.pr()
    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)
    for file in (live_dir("cache") / "watch").glob("*.json"):
        file.write_text(stored)

    assert (
        watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)
        == 0
    )


def test_gh_pr_cache_file_is_private_to_the_user(github: FakeGithub) -> None:
    github.pr()

    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)

    (cache,) = (live_dir("cache") / "watch").glob("*.json")
    assert cache.stat().st_mode & 0o777 == 0o600


def test_gh_pr_loose_cache_file_is_made_private(github: FakeGithub) -> None:
    github.pr()
    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)
    (cache,) = (live_dir("cache") / "watch").glob("*.json")
    cache.chmod(0o644)

    Persisted(GithubPrSource("o/r", 7, None))

    assert cache.stat().st_mode & 0o777 == 0o600


def test_gh_pr_cache_write_is_retried_after_a_failure(github: FakeGithub) -> None:
    github.pr()
    blocker = _block_cache()
    source = Persisted(GithubPrSource("o/r", 7, None))
    source.poll()
    blocker.unlink()

    source.poll()

    assert list((live_dir("cache") / "watch").glob("*.json"))


def test_gh_pr_failed_cache_replace_leaves_no_temporary_file_and_is_retried(
    github: FakeGithub, monkeypatch: pytest.MonkeyPatch
) -> None:
    github.pr()
    source = Persisted(GithubPrSource("o/r", 7, None))
    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", _fail_replace)
        source.poll()
    directory = live_dir("cache") / "watch"
    assert list(directory.iterdir()) == []

    source.poll()

    assert len(list(directory.glob("*.json"))) == 1


def _fail_replace(self: Path, target: Path) -> Path:
    raise OSError("replace failed")


def test_gh_pr_author_watch_picks_up_a_new_pr_and_drops_a_merged_one(
    github: FakeGithub, capsys: pytest.CaptureFixture[str]
) -> None:
    github.pr()
    for path in ("pulls/9", "pulls/9/reviews?per_page=100"):
        github.bodies[f"repos/o/r/{path}"] = github.bodies[
            f"repos/o/r/{path.replace('9', '7')}"
        ]
    github.bodies["repos/o/r/pulls/7"] = {
        "state": "closed",
        "merged": True,
        "head": {"sha": "abc123", "ref": "feature"},
        "labels": [],
    }
    github.bodies["user"] = {"login": "me"}
    listings = iter(
        [
            [{"number": 7, "user": {"login": "me"}}],
            [
                {"number": 8, "user": {"login": "someone"}},
                {"number": 9, "user": {"login": "ME"}},
            ],
        ]
    )
    pulls = "repos/o/r/pulls?state=open&per_page=100"
    github.bodies[
        "repos/o/r/pulls?state=closed&sort=updated&direction=desc&per_page=100"
    ] = []
    discovery = GithubPrDiscovery("@me", ["o/r"], None)

    def listed() -> list[GithubPrSource]:
        github.bodies[pulls] = next(listings, [])
        return discovery()

    code = watch([], ["ci"], interval=0, timeout=0.2, follow=True, discover=listed)

    assert code == 124
    out = capsys.readouterr().out
    assert out.count("gh-pr o/r#7: ") == 1
    assert "gh-pr o/r#9: " in out
    assert "o/r#8" not in out


def test_gh_pr_author_watch_reports_a_pr_opened_and_merged_between_polls(
    github: FakeGithub,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    github.pr()
    github.bodies["repos/o/r/pulls/11"] = {
        "state": "closed",
        "merged": True,
        "head": {"sha": "abc123", "ref": "feature"},
        "labels": [],
    }
    github.bodies["repos/o/r/pulls/11/reviews?per_page=100"] = []
    github.bodies["repos/o/r/pulls/12"] = {
        "state": "closed",
        "merged": True,
        "head": {"sha": "abc123", "ref": "feature"},
        "labels": [],
    }
    github.bodies["repos/o/r/pulls/12/reviews?per_page=100"] = []
    github.bodies["repos/o/r/pulls?state=open&per_page=100"] = []
    github.bodies[
        "repos/o/r/pulls?state=closed&sort=updated&direction=desc&per_page=100"
    ] = [
        {"number": 11, "user": {"login": "me"}, "closed_at": "2026-01-01T00:05:00Z"},
        {"number": 12, "user": {"login": "me"}, "closed_at": "2026-01-01T00:01:00Z"},
        {"number": 13, "user": {"login": "x"}, "closed_at": "2026-01-01T00:05:00Z"},
    ]
    clock = iter(["2026-01-01T00:05:00Z", "2026-01-01T00:10:00Z"])
    monkeypatch.setattr(
        "llm_prompts.watch.sources.github_pr.now",
        lambda: next(clock, "2026-01-01T00:15:00Z"),
    )
    discovery = GithubPrDiscovery("me", ["o/r"], None)

    code = watch([], ["ci"], interval=0, timeout=0.2, follow=True, discover=discovery)

    assert code == 124
    out = capsys.readouterr().out
    assert out.count("gh-pr o/r#11: ") == 1
    assert "o/r#12" not in out
    assert "o/r#13" not in out


HUMAN = {"login": "octocat", "type": "User"}
AUTHOR = {"login": "Me", "type": "User"}


def test_gh_pr_comments_change_only_on_a_comment_not_from_an_agent(
    github: FakeGithub,
) -> None:
    github.pr()
    issue = "repos/o/r/issues/7/comments?per_page=100"
    inline = "repos/o/r/pulls/7/comments?per_page=100"
    pull: dict[str, Any] = github.bodies["repos/o/r/pulls/7"]  # type: ignore[assignment]
    source = GithubPrSource("o/r", 7, None)
    first = source.poll()["comments"]

    pull["comments"] = 1
    github.bodies[issue] = [{"id": 1, "user": HUMAN, "body": "[LLM] fixed"}]
    assert source.poll()["comments"] == first

    pull["comments"] = 2
    github.bodies[issue] += [{"id": 2, "user": HUMAN, "body": "please rename"}]  # type: ignore[operator]
    second = source.poll()["comments"]
    assert second != first

    pull["comments"] = 1
    github.bodies[issue] = [{"id": 1, "user": HUMAN, "body": "[LLM] fixed"}]
    assert source.poll()["comments"] == first

    pull["review_comments"] = 1
    github.bodies[inline] = [{"id": 3, "user": HUMAN, "body": "nit"}]
    assert source.poll()["comments"] != second


def test_gh_pr_comments_skip_a_bot_comment(github: FakeGithub) -> None:
    github.pr()
    issue = "repos/o/r/issues/7/comments?per_page=100"
    pull: dict[str, Any] = github.bodies["repos/o/r/pulls/7"]  # type: ignore[assignment]
    source = GithubPrSource("o/r", 7, None)
    first = source.poll()["comments"]

    pull["comments"] = 1
    github.bodies[issue] = [
        {
            "id": 1,
            "user": {"login": "github-actions[bot]", "type": "Bot"},
            "body": "## Coverage report",
        }
    ]
    assert source.poll()["comments"] == first

    pull["comments"] = 2
    github.bodies[issue] += [{"id": 3, "user": None, "body": "why?"}]  # type: ignore[operator]
    assert source.poll()["comments"] == "i3"


def test_gh_pr_comments_count_a_copilot_review_comment(github: FakeGithub) -> None:
    github.pr()
    inline = "repos/o/r/pulls/7/comments?per_page=100"
    pull: dict[str, Any] = github.bodies["repos/o/r/pulls/7"]  # type: ignore[assignment]
    source = GithubPrSource("o/r", 7, None)

    pull["review_comments"] = 1
    github.bodies[inline] = [
        {"id": 2, "user": {"login": "Copilot", "type": "Bot"}, "body": "nit"}
    ]
    assert source.poll()["comments"] == "r2"


def test_gh_pr_comments_skip_the_pr_author_reply_in_a_review_thread(
    github: FakeGithub,
) -> None:
    github.pr()
    inline = "repos/o/r/pulls/7/comments?per_page=100"
    pull: dict[str, Any] = github.bodies["repos/o/r/pulls/7"]  # type: ignore[assignment]
    source = GithubPrSource("o/r", 7, None)
    copilot = {"login": "Copilot", "type": "Bot"}

    pull["review_comments"] = 2
    github.bodies[inline] = [
        {"id": 2, "user": copilot, "body": "nit"},
        {"id": 3, "user": AUTHOR, "body": "Fixed.", "in_reply_to_id": 2},
    ]
    assert source.poll()["comments"] == "r2"

    pull["review_comments"] = 3
    github.bodies[inline] += [{"id": 4, "user": AUTHOR, "body": "rename this"}]  # type: ignore[operator]
    assert source.poll()["comments"] == "r2,r4"


OWNER = {"login": "O", "type": "User"}
REVIEW_CONFIG = "repos/o/r/contents/.github/review.json"


def _approval_comments(github: FakeGithub) -> tuple[GithubPrSource, list[Any]]:
    github.pr()
    comments: list[Any] = []
    github.bodies["repos/o/r/issues/7/comments?per_page=100"] = comments
    return GithubPrSource("o/r", 7, None), comments


def _comment(pull: Any, comments: list[Any], user: Any, body: str) -> None:
    comments.append({"id": len(comments) + 1, "user": user, "body": body})
    pull["comments"] = len(comments)


def test_gh_pr_comments_skip_the_owner_approval_comment(github: FakeGithub) -> None:
    config = base64.b64encode(json.dumps({"approvalComment": "approved"}).encode())
    github.bodies[REVIEW_CONFIG] = {"content": config.decode()}
    source, comments = _approval_comments(github)
    pull = github.bodies["repos/o/r/pulls/7"]
    first = source.poll()["comments"]

    _comment(pull, comments, OWNER, " Approved\n")
    assert source.poll()["comments"] == first

    _comment(pull, comments, OWNER, "approved, but rename it")
    assert source.poll()["comments"] == "i2"

    _comment(pull, comments, HUMAN, "approved")
    assert source.poll()["comments"] == "i2,i3"


def test_gh_pr_comments_count_an_approval_without_a_review_config(
    github: FakeGithub,
) -> None:
    source, comments = _approval_comments(github)
    pull = github.bodies["repos/o/r/pulls/7"]
    source.poll()

    _comment(pull, comments, {"login": "bot", "type": "Bot"}, "report")
    _comment(pull, comments, OWNER, "[LLM] fixed")
    _comment(pull, comments, OWNER, "approved")
    assert source.poll()["comments"] == "i3"


def test_gh_pr_requests_a_missing_review_config_once_per_run(
    github: FakeGithub,
) -> None:
    source, comments = _approval_comments(github)
    pull = github.bodies["repos/o/r/pulls/7"]
    _comment(pull, comments, HUMAN, "please rename")
    source.poll()

    _comment(pull, comments, HUMAN, "and retest")
    source.poll()

    assert [argv[3] for argv in github.requests].count(REVIEW_CONFIG) == 1


def test_gh_pr_reads_comments_again_only_when_the_pr_count_changes(
    github: FakeGithub,
) -> None:
    github.pr()
    issue = "repos/o/r/issues/7/comments?per_page=100"
    github.bodies["repos/o/r/pulls/7"]["comments"] = 1  # type: ignore[index]
    github.bodies[issue] = [{"id": 1, "user": HUMAN, "body": "please rename"}]
    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)
    github.requests.clear()

    watch([GithubPrSource("o/r", 7, None)], ["state=OPEN"], interval=0, timeout=5)

    assert not any(issue in " ".join(argv) for argv in github.requests)


def test_ready_accepts_a_pr_blocked_only_by_dependencies_with_a_pending_unblocked_status(
    github: FakeGithub, fake_subprocess: FakeSubprocess, tmp_path: Path
) -> None:
    github.pr(
        [{"status": "completed", "conclusion": "success"}],
        labels=("blocked:dependencies",),
    )
    github.status(("unblocked", "pending"))
    fake_subprocess.on("remote", "get-url", "upstream", returncode=2)
    fake_subprocess.on("remote", "get-url", "origin", stdout="git@github.com:o/r.git\n")
    fake_subprocess.on("gh", "api", "repos/o/r/labels", stdout="review:agent\n")

    assert contribute.run_ready(tmp_path, 7, "agent") == 0


@pytest.mark.parametrize(
    ("draft", "ci", "ready"),
    [(False, "pass", "true"), (True, "pass", "false"), (False, "fail", "false")],
)
def test_gh_pr_reports_branch_draft_auto_merge_and_ready(
    github: FakeGithub,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    draft: bool,
    ci: str,
    ready: str,
) -> None:
    conclusion = "success" if ci == "pass" else "failure"
    github.pr([{"status": "completed", "conclusion": conclusion}])
    github.bodies["repos/o/r/pulls/7"].update(  # type: ignore[attr-defined]
        {"draft": draft, "auto_merge": {"merge_method": "squash"}}
    )

    argv = ("7", "--repo", "o/r", "--until", "ready", "--json", "--timeout", "0.05")

    assert run_cli(monkeypatch, "gh-pr", *argv) == (0 if ready == "true" else 124)
    fields = json.loads(capsys.readouterr().out.splitlines()[-1])["fields"]
    assert (fields["branch"], fields["draft"], fields["auto_merge"]) == (
        "feature",
        str(draft).lower(),
        "true",
    )


def suite(
    github: FakeGithub,
    conclusion: str | None,
    workflow_path: str | None = ".github/workflows/ci.yml",
) -> None:
    """Serve one check suite of workflow_path, whose run lookup fails when it is None."""
    github.bodies["repos/o/r/commits/abc123/check-suites?per_page=100"] = {
        "check_suites": [{"id": 2, "status": "completed", "conclusion": conclusion}]
    }
    if workflow_path:
        github.bodies["repos/o/r/actions/runs?check_suite_id=2"] = {
            "workflow_runs": [{"path": workflow_path}]
        }


@pytest.mark.parametrize(
    ("runs", "conclusion", "matched"),
    [
        ([], "action_required", True),
        ([], None, False),
        ([{"status": "completed", "conclusion": "success"}], "action_required", True),
        ([{"status": "completed", "conclusion": "failure"}], "action_required", False),
    ],
)
def test_gh_pr_ci_is_approval_while_a_suite_waits_for_a_maintainer(
    github: FakeGithub,
    runs: list[dict[str, str]],
    conclusion: str | None,
    matched: bool,
) -> None:
    github.pr(runs)
    suite(github, conclusion)

    assert watch(
        [GithubPrSource("o/r", 7, None)], ["approval"], interval=0, timeout=0.05
    ) == (0 if matched else 124)


@pytest.mark.parametrize(
    ("workflow_path", "ci"),
    [
        (".github/workflows/project-automation.yml", "pass"),
        (".github/workflows/ci.yml", "approval"),
        (None, "approval"),
    ],
)
def test_gh_pr_ci_ignores_approval_on_the_project_automation_suite(
    github: FakeGithub, workflow_path: str | None, ci: str
) -> None:
    github.pr([{"name": "test", "status": "completed", "conclusion": "success"}])
    suite(github, "action_required", workflow_path)

    assert GithubPrSource("o/r", 7, None).poll()["ci"] == ci


@pytest.mark.parametrize("conclusion", ["action_required", "success"])
def test_gh_pr_until_ci_stops_on_approval(github: FakeGithub, conclusion: str) -> None:
    github.pr([{"status": "in_progress", "conclusion": None}])
    suite(github, conclusion)

    assert watch(
        [GithubPrSource("o/r", 7, None)], ["ci"], interval=0, timeout=0.05
    ) == (0 if conclusion == "action_required" else 124)


def test_gh_pr_bare_number_with_several_repos_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(SystemExit, match="give owner/repo#N"):
        argv = ("1306", "--repo", "o/r", "--repo", "o/s", "--until", "merged")
        run_cli(monkeypatch, "gh-pr", *argv)
