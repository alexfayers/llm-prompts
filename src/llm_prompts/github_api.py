"""Minimal GitHub API client, used by ``contribute`` when the gh CLI is not installed or lacks a field."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from functools import cache, partial
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .exit_reason import ExitReason
from .network import run_with_retries

_CREDENTIAL_QUERY = "protocol=https\nhost=github.com\n\n"
_REMOTE_REPO = re.compile(
    r"^(?:git\+)?(?:[a-z+]+://)?(?:[^/@]+@)?([^/:@]+)[/:]([^/:]+)/([^/:@#?]+?)(?:\.git)?/?(?:[@#?].*)?$"
)
_API_URL = "https://api.github.com"
_API_VERSION = "2022-11-28"
_REQUEST_TIMEOUT_SECONDS = 30
_MAX_LISTED_PRS = 1000
_PAGE_SIZE = 100
_COMMITS_SELECTION = "commits(first: 250) { nodes { commit { oid messageHeadline messageBody authoredDate } } }"
_NO_TOKEN_MESSAGE = (
    "contribute needs the GitHub CLI or a token: install gh and run `gh auth login`, "
    "or set GH_TOKEN to a token with pull request read/write access."
)


@cache
def token() -> str:
    """Return a GitHub token from GH_TOKEN, GITHUB_TOKEN, or the git credential helper."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        if value := os.environ.get(name):
            return value
    completed = subprocess.run(
        ["git", "credential", "fill"],
        input=_CREDENTIAL_QUERY,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    for line in completed.stdout.splitlines():
        if line.startswith("password=") and len(line) > len("password="):
            return line.removeprefix("password=")
    raise ExitReason("no_github_token", _NO_TOKEN_MESSAGE)


def has_upstream(repo: Path) -> bool:
    """Return whether ``repo`` has an ``upstream`` remote."""
    return _remote_url(repo, "upstream") is not None


def _remote_url(repo: Path, remote: str) -> str | None:
    completed = subprocess.run(
        ["git", "-C", str(repo), "remote", "get-url", remote],
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip() if completed.returncode == 0 else None


def parse_remote(url: str) -> tuple[str, str, str] | None:
    """Return the (host, owner, name) of a git remote or tool source URL, or None when it names no repo."""
    match = _REMOTE_REPO.match(url)
    return match.groups() if match else None  # type: ignore[return-value]


def base_remote_url(repo: Path) -> str:
    """Return the URL of ``repo``'s upstream remote, else origin, else ""."""
    return _remote_url(repo, "upstream") or _remote_url(repo, "origin") or ""


@cache
def base_repo(repo: Path) -> tuple[str, str]:
    """Return the (owner, name) of ``repo``'s upstream remote, else origin."""
    parsed = parse_remote(base_remote_url(repo))
    if parsed is None:
        raise ExitReason(
            "no_github_remote",
            f"Cannot find the GitHub repository of {repo} from its remotes.",
        )
    return parsed[1], parsed[2]


@cache
def _canonical_repo(repo: Path) -> tuple[str, str]:
    """Return the current owner and name of ``repo``'s base repository.

    GitHub redirects a GET for a moved repository, but not a POST, a PATCH or a search.
    """
    owner, name = base_repo(repo)
    full_name = str(request("GET", f"/repos/{owner}/{name}")["full_name"])
    new_owner, _, new_name = full_name.partition("/")
    return new_owner, new_name


def request(method: str, path: str, payload: Any = None) -> Any:
    """Call the GitHub REST (or GraphQL) API and return the decoded JSON response."""
    api_request = Request(
        f"{_API_URL}{path}",
        data=None if payload is None else json.dumps(payload).encode(),
        method=method,
        headers={
            "Authorization": f"Bearer {token()}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": _API_VERSION,
        },
    )
    try:
        with urlopen(api_request, timeout=_REQUEST_TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except HTTPError as error:
        body = json.loads(error.read() or b"{}")
        details = [e["message"] for e in body.get("errors", []) if "message" in e]
        message = ": ".join([body.get("message", error.reason), *details])
        raise subprocess.CalledProcessError(
            1, [method, path], stderr=f"HTTP {error.code}: {message}"
        ) from error
    except URLError as error:
        raise subprocess.CalledProcessError(
            1, [method, path], stderr=f"failed to connect: {error.reason}"
        ) from error


def graphql(query: str, variables: dict[str, Any]) -> Any:
    """Run a GraphQL query and return its ``data``."""
    response = request("POST", "/graphql", {"query": query, "variables": variables})
    if response.get("errors"):
        raise subprocess.CalledProcessError(
            1,
            ["POST", "/graphql"],
            stderr=f"GraphQL: {response['errors'][0]['message']}",
        )
    return response["data"]


@cache
def login() -> str:
    """Return the authenticated user's login."""
    return str(graphql("query { viewer { login } }", {})["viewer"]["login"])


_FIELD_SELECTIONS = {
    "commits": _COMMITS_SELECTION,
    "autoMergeRequest": "autoMergeRequest { enabledAt }",
    "mergeQueueEntry": "mergeQueueEntry { id }",
}


def _selection(fields: Sequence[str]) -> str:
    return " ".join(_FIELD_SELECTIONS.get(field, field) for field in fields)


def _gh_graphql(repo: Path, query: str, variables: dict[str, Any]) -> Any:
    """Run a GraphQL query through ``gh api graphql`` and return its ``data``."""
    argv = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        argv += [] if value is None else ["-f", f"{key}={value}"]
    ran = run_with_retries(argv, cwd=repo, capture_output=True, text=True, check=True)
    return json.loads(ran.stdout)["data"]


def pr_list(
    repo: Path, qualifier: str, fields: Sequence[str], gh_repo: str | None = None
) -> list[dict[str, Any]]:
    """List the authenticated user's PRs in ``repo`` matching the search ``qualifier``.

    With ``gh_repo`` (``owner/name``) the search runs through gh instead of the API token.
    """
    if gh_repo is None:
        owner, name = _canonical_repo(repo)
        scope, run = f"repo:{owner}/{name} is:pr author:{login()}", graphql
    else:
        scope, run = f"repo:{gh_repo} is:pr author:@me", partial(_gh_graphql, repo)
    query = (
        "query($q: String!, $cursor: String) { search(query: $q, type: ISSUE, "
        f"first: {_PAGE_SIZE}, after: $cursor) {{ pageInfo {{ hasNextPage endCursor }} "
        f"nodes {{ ... on PullRequest {{ {_selection(fields)} }} }} }} }}"
    )
    variables: dict[str, Any] = {
        "q": f"{scope} {qualifier}".rstrip(),
        "cursor": None,
    }
    prs: list[dict[str, Any]] = []
    while len(prs) < _MAX_LISTED_PRS:
        search = run(query, variables)["search"]
        prs.extend(search["nodes"])
        if not search["pageInfo"]["hasNextPage"]:
            break
        variables["cursor"] = search["pageInfo"]["endCursor"]
    return prs


def queued_numbers(repo: Path, gh_repo: str) -> frozenset[int]:
    """Return the user's open PRs in ``gh_repo`` that are in the merge queue, where GitHub clears autoMergeRequest.

    The search runs through gh, as gh pr list has no merge queue field. A failed search warns and returns no PRs.
    """
    try:
        nodes = pr_list(repo, "is:open", ["number", "mergeQueueEntry"], gh_repo)
        return frozenset(
            node["number"] for node in nodes if node.get("mergeQueueEntry")
        )
    except (
        subprocess.CalledProcessError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
    ) as error:
        print(f"warning: merge queue search failed: {error}", file=sys.stderr)
        return frozenset()


def pr_view(repo: Path, number: int, fields: Sequence[str]) -> dict[str, Any]:
    """Return ``fields`` of PR ``number``, with commits flattened to a list."""
    owner, name = _canonical_repo(repo)
    query = (
        "query($owner: String!, $name: String!, $number: Int!) { "
        "repository(owner: $owner, name: $name) { "
        f"pullRequest(number: $number) {{ {_selection(fields)} }} }} }}"
    )
    view: dict[str, Any] = graphql(
        query, {"owner": owner, "name": name, "number": number}
    )["repository"]["pullRequest"]
    if "commits" in view:
        view["commits"] = [node["commit"] for node in view["commits"]["nodes"]]
    return view


def viewer_permission(repo: Path) -> str:
    """Return the authenticated user's permission level on ``repo``."""
    owner, name = _canonical_repo(repo)
    query = (
        "query($owner: String!, $name: String!) { "
        "repository(owner: $owner, name: $name) { viewerPermission } }"
    )
    return str(
        graphql(query, {"owner": owner, "name": name})["repository"]["viewerPermission"]
    )


def create_pr(
    repo: Path, base: str, head: str, title: str, body: str, draft: bool = True
) -> str:
    """Open a PR, a draft unless ``draft`` is false, and return its URL."""
    owner, name = _canonical_repo(repo)
    payload = {"base": base, "head": head, "title": title, "body": body, "draft": draft}
    return str(request("POST", f"/repos/{owner}/{name}/pulls", payload)["html_url"])


def edit_pr(repo: Path, number: int, title: str, body: str) -> None:
    """Replace the title and body of PR ``number``."""
    owner, name = _canonical_repo(repo)
    payload = {"title": title, "body": body}
    request("PATCH", f"/repos/{owner}/{name}/pulls/{number}", payload)


def add_label(repo: Path, number: int, label: str) -> None:
    """Add ``label`` to PR ``number``."""
    owner, name = _canonical_repo(repo)
    request(
        "POST", f"/repos/{owner}/{name}/issues/{number}/labels", {"labels": [label]}
    )


def mark_ready(repo: Path, number: int) -> None:
    """Mark draft PR ``number`` ready for review."""
    mutation = (
        "mutation($id: ID!) { markPullRequestReadyForReview(input: "
        "{pullRequestId: $id}) { pullRequest { number } } }"
    )
    graphql(mutation, {"id": pr_view(repo, number, ["id"])["id"]})


def update_pr_branch(repo: Path, number: int) -> None:
    """Rebase PR ``number``'s branch onto its base."""
    mutation = (
        "mutation($id: ID!) { updatePullRequestBranch(input: "
        "{pullRequestId: $id, updateMethod: REBASE}) { pullRequest { number } } }"
    )
    graphql(mutation, {"id": pr_view(repo, number, ["id"])["id"]})
