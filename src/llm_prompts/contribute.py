"""Keep each worktree branch in sync with local main and its own PR.

A recorded worktree is any number of commits on its own branch. ``sync``
squashes them into one commit in local ``main``, pulls remote changes into the
worktree, rebases the branch onto the base, checks it with the repo's ``just``,
pushes it and opens its PR once the entry is marked ready, and removes the
worktree after its PR merges.
"""

from __future__ import annotations

import contextlib
import graphlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from functools import cache, partial
from pathlib import Path
from typing import Any, NamedTuple, TextIO

from . import github_api, home, main_sync, repos, telemetry, worktrees
from .exit_reason import ExitReason
from .git_snapshot import (
    Diff,
    Snapshot,
    read_diffs,
    read_reflogs,
    read_refs,
    resolve_ref,
)
from .jsonfile import write_json_atomic
from .network import run_with_retries, with_pr_create_retries, with_retries
from .squash_subject import SQUASH_SUFFIX, squash_pr_number
from .watch.core.source import WatchError
from .watch.sources.github_pr import GithubPrSource, blocking_labels
from .worktrees import Link, WorktreeEntry

_DEPENDS_PREFIX = "Depends on "
WHAT_MARK = " [](#sync)"
_PR_SPEC = re.compile(r"[\w.-]+/[\w.-]+#\d+")
_WHAT_HEADING = re.compile(r"^## What\n", re.MULTILINE)
_DEPENDENCIES_HEADING = re.compile(r"^## Dependencies\n", re.MULTILINE)
_HEADING = re.compile(r"^## ", re.MULTILINE)
_SECTION_HEADING = re.compile(r"^##[ \t]+(.*?)[ \t]*$", re.MULTILINE)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_BLANK_LINES = re.compile(r"\n{3,}")
UNRECORDED_DAYS = 14
UNRECORDED_NAMES = 5
BACKUP_DAYS = 7
HELD_COMMITS = 30
LANDED_RULES_VERSION = 1
LANDED_RULES = f"{LANDED_RULES_VERSION}:{HELD_COMMITS}"
_PR_TEMPLATE_PATH = ".github/PULL_REQUEST_TEMPLATE.md"
_PR_LIMITS_PATH = ".github/pr-body.json"
_PR_CHECKER_PATH = ".github/scripts/pr-body.js"
PR_BODY_FILES = (_PR_TEMPLATE_PATH, _PR_LIMITS_PATH, _PR_CHECKER_PATH)
_SLUG_MAX_LEN = 50
_LEFTOVER_COMMENT = "leftover placeholder comment '<!--'"
_JUSTFILES = ("justfile", "Justfile", ".justfile")
_CHECK_TAIL_LINES = 40
_DEV_ENV_VARS = ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")


class Commit(NamedTuple):
    """A single in-scope commit."""

    sha: str
    subject: str
    paths: tuple[str, ...]
    patch_id: str = ""
    authored_date: str = ""
    is_merge: bool = False


class Pr(NamedTuple):
    """A GitHub pull request associated with a branch."""

    number: int
    state: str
    url: str
    is_draft: bool = False


class OpenPr(NamedTuple):
    """An open GitHub pull request with its review state and commits."""

    pr: Pr
    branch: str
    review_decision: str
    commits: tuple[Commit, ...]
    body: str = ""
    head_sha: str = ""
    base_branch: str = ""
    title: str = ""
    auto_merge: bool = False


def _git(*args: str, repo: Path) -> str:
    """Run a git command against ``repo`` and return its stripped stdout."""
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


@cache
def _git_cached(repo: Path, *args: str) -> str:
    """Return ``_git``'s output, kept until ``_refs_moved``."""
    return _git(*args, repo=repo)


@cache
def _refs(repo: Path) -> dict[str, str]:
    """Return the sha of every ref ``read_refs`` lists, kept until ``_refs_moved``."""
    return read_refs(repo)


@cache
def _snapshot(repo: Path, floor: str) -> Snapshot | None:
    """Return what the tracked branches, their earlier versions and ``refs/llm-prompts`` hold above ``floor`` when it names a ref, kept until ``_refs_moved``."""
    refs = _refs(repo)
    if resolve_ref(refs, floor) is None:
        return None
    entries = _tracked.get(repo, ())
    own = [
        ref
        for ref in ["main", *(f"refs/heads/{e.branch}" for e in entries)]
        if resolve_ref(refs, ref) is not None
    ]
    _prime_reflogs(repo, own)
    return Snapshot(
        repo,
        refs,
        floor,
        [
            *own,
            *(sha for ref in own for sha in _reflogs[repo, ref]),
            *(sha for name, sha in refs.items() if name.startswith(_LLM_PROMPTS_REFS)),
        ],
        [sha for e in entries for sha in (e.remote_head, e.copied_tip) if sha],
    )


_LLM_PROMPTS_REFS = "refs/llm-prompts/"
_tracked: dict[Path, Collection[WorktreeEntry]] = {}
_floors: dict[Path, Sequence[str]] = {}


def _track(
    repo: Path, entries: Collection[WorktreeEntry], floors: Sequence[str]
) -> None:
    """Have the snapshots of ``repo`` hold the branches and recorded heads of ``entries`` above each of ``floors``."""
    _tracked[repo] = entries
    _floors[repo] = tuple(dict.fromkeys(floors))
    _snapshot.cache_clear()


def _ask[Answer](
    repo: Path, question: Callable[[Snapshot], Answer | None]
) -> Answer | None:
    """Return the first answer a tracked floor's snapshot gives, or None when git must be asked."""
    for floor in _floors.get(repo, ()):
        if (snapshot := _snapshot(repo, floor)) is not None and (
            answer := question(snapshot)
        ) is not None:
            return answer
    return None


_reflogs: dict[tuple[Path, str], list[str]] = {}


def _prime_reflogs(repo: Path, refs: Collection[str]) -> None:
    """Read the reflogs of the refs that are not yet known, in one pass."""
    missing = [ref for ref in dict.fromkeys(refs) if (repo, ref) not in _reflogs]
    for ref, commits in read_reflogs(repo, missing).items():
        _reflogs[repo, ref] = commits


def _reflog(repo: Path, ref: str) -> list[str]:
    """Return the commits of ``ref``'s reflog, newest first, kept until ``_refs_moved``."""
    _prime_reflogs(repo, [ref])
    return _reflogs[repo, ref]


def _refs_moved() -> None:
    """Forget the git reads that depend on where refs point. Call it after anything moves a ref."""
    _reflogs.clear()
    _git_cached.cache_clear()
    _git_contains.cache_clear()
    _refs.cache_clear()
    _snapshot.cache_clear()


def _heads(repo: Path) -> dict[str, str]:
    """Return the tip of each local branch."""
    return {
        name.removeprefix("refs/heads/"): sha
        for name, sha in _refs(repo).items()
        if name.startswith("refs/heads/")
    }


def _run_with_retries(argv: list[str], cwd: Path) -> str:
    """Run a network command in ``cwd`` and return its stdout, retrying transient failures with backoff."""
    return run_with_retries(
        argv, cwd=cwd, capture_output=True, text=True, check=True
    ).stdout


def _git_network(*args: str, repo: Path) -> str:
    """Run a git command that contacts a remote against ``repo`` and return its stripped stdout."""
    try:
        return _run_with_retries(["git", "-C", str(repo), *args], repo).strip()
    finally:
        _refs_moved()


def _gh_json(*args: str, repo: Path) -> Any:
    """Run a ``gh`` command against ``repo`` and parse its stdout as JSON, if any."""
    stdout = _run_with_retries(["gh", *args], repo)
    return json.loads(stdout) if stdout.strip() else None


def _gh_installed() -> bool:
    """Return whether the gh CLI is on PATH."""
    return shutil.which("gh") is not None


@cache
def _gh_repo_name(repo: Path) -> str:
    """Return the current ``owner/name`` of ``repo``'s base repository through gh.

    ``gh pr list --author`` searches by repository name, and search does not follow a moved repository.
    """
    return str(
        _gh_json("repo", "view", "--json", "nameWithOwner", repo=repo)["nameWithOwner"]
    )


_API_PR_QUALIFIERS = {"all": "", "open": "is:open", "merged": "is:merged"}


def _pr_list(repo: Path, state: str, fields: str) -> list[Any]:
    """List the current user's PRs in ``state`` with ``fields``, through gh or the GitHub API."""
    if _gh_installed():
        author_state = (
            ["--author", "@me", "--state", state]
            if state == "all"
            else ["--state", state, "--author", "@me"]
        )
        try:
            return list(
                _gh_json(
                    "pr",
                    "list",
                    *author_state,
                    "--json",
                    fields,
                    "--limit",
                    "1000",
                    "--repo",
                    _gh_repo_name(repo),
                    repo=repo,
                )
            )
        except subprocess.CalledProcessError as error:
            raise ExitReason(
                "pr_list_failed", f"gh pr list failed: {first_stderr_line(error)}"
            ) from error
    return with_retries(
        partial(github_api.pr_list, repo, _API_PR_QUALIFIERS[state], fields.split(","))
    )


def _pr_view(repo: Path, number: int, fields: str) -> Any:
    """Fetch ``fields`` of PR ``number``, through gh or the GitHub API."""
    if _gh_installed():
        return _gh_json("pr", "view", str(number), "--json", fields, repo=repo)
    return with_retries(partial(github_api.pr_view, repo, number, fields.split(",")))


def _default_branch(repo: Path, remote: str) -> str:
    """Return the branch ``remote`` points its HEAD at, else the checked-out branch's same-named upstream there, else ``main``."""
    try:
        head = _git("symbolic-ref", "--short", f"refs/remotes/{remote}/HEAD", repo=repo)
        if head.startswith(f"{remote}/"):
            return head.removeprefix(f"{remote}/")
    except subprocess.CalledProcessError:
        pass
    try:
        tracked = _git("rev-parse", "--abbrev-ref", "@{u}", repo=repo)
        if tracked == f"{remote}/{_git('branch', '--show-current', repo=repo)}":
            return tracked.removeprefix(f"{remote}/")
    except subprocess.CalledProcessError:
        pass
    return "main"


def fetch_base(repo: Path, remote: str) -> None:
    """Fetch the default branch from ``remote`` so the base ref is up to date."""
    _git_network("fetch", "--quiet", remote, _default_branch(repo, remote), repo=repo)


def base_ref(repo: Path) -> str:
    """Return the base ref to diff against: the default branch of ``upstream`` post-fork, else of ``origin``."""
    remote = (
        "upstream" if "upstream" in _git("remote", repo=repo).splitlines() else "origin"
    )
    return f"{remote}/{_default_branch(repo, remote)}"


def stale_main_warning(repo: Path, base: str) -> str | None:
    """Warn if a commit on ``main`` is already reachable from ``base`` (e.g. squash-merged upstream)."""
    output = _git("cherry", base, "main", repo=repo)
    if not any(line.startswith("-") for line in output.splitlines()):
        return None
    return (
        "warning: local main has commits already merged upstream that are not "
        f"ancestors of {base} - fix with: llm-prompts update"
    )


def _landed(
    repo: Path, base: str, squashes: Mapping[str, Sequence[str]], branch: str
) -> bool:
    """Return whether ``base`` holds ``branch``'s content.

    It does when ``base`` has every patch, a squash with the branch's first or last subject and the same diff, every file the branch changes as the branch has it, or a commit that once held the branch's content.
    """
    subjects = _git(
        "log",
        "--right-only",
        "--cherry-mark",
        "--no-merges",
        "--format=%m%x09%s",
        f"{base}...{branch}",
        repo=repo,
    ).splitlines()
    if all(row.startswith("=") for row in subjects):
        return True
    floor = _git("merge-base", base, branch, repo=repo)
    tip = _git("rev-parse", branch, repo=repo)
    own = _diff_of(repo, tip, floor).patch_id
    ends = {row.split("\t", 1)[1] for row in (subjects[0], subjects[-1])}
    if any(
        _patch_id(repo, sha) == own
        for subject in ends
        for sha in squashes.get(subject, ())
    ):
        return True
    changed = _git(
        "diff", "--name-only", "--no-renames", floor, tip, repo=repo
    ).splitlines()
    return (
        not changed
        or main_sync.run_git(
            repo, "diff", "--quiet", base, tip, "--", *changed
        ).returncode
        == 0
        or _held_once(repo, base, floor, tip, changed)
    )


def _held_once(
    repo: Path, base: str, floor: str, tip: str, changed: Sequence[str]
) -> bool:
    """Return whether one of the first ``HELD_COMMITS`` commits after ``floor`` on ``base`` that change ``changed`` already held ``tip``: merging ``tip`` into it changes nothing."""
    rows = _git(
        "log",
        "--reverse",
        "--format=%H %T",
        f"{floor}..{base}",
        "--",
        *changed,
        repo=repo,
    ).splitlines()
    for sha, tree in (row.split() for row in rows[:HELD_COMMITS]):
        merged = main_sync.run_git(repo, "merge-tree", "--write-tree", sha, tip)
        if merged.returncode == 0 and merged.stdout.strip() == tree:
            return True
    return False


def _landed_tips_path() -> Path:
    return home.state_dir("landed-tips.json")


def _known_landed_tips(repo: Path, base_sha: str) -> tuple[set[str], set[str]]:
    """Return the branch tips found landed on an earlier base that ``base_sha`` contains, and those found not landed on ``base_sha`` itself."""
    try:
        stored = json.loads(_landed_tips_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set(), set()
    entry = stored.get(_repo_key(repo), {})
    old = entry.get("base")
    if (
        not old
        or main_sync.run_git(
            repo, "merge-base", "--is-ancestor", old, base_sha
        ).returncode
    ):
        return set(), set()
    same = old == base_sha and entry.get("rules") == LANDED_RULES
    missing = set(entry.get("not_landed", ())) if same else set()
    return set(entry.get("tips", ())), missing


def _save_landed_tips(
    repo: Path, base_sha: str, tips: Collection[str], not_landed: Collection[str]
) -> None:
    path = _landed_tips_path()
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        stored = {}
    stored[_repo_key(repo)] = {
        "base": base_sha,
        "tips": sorted(tips),
        "not_landed": sorted(not_landed),
        "rules": LANDED_RULES,
    }
    with contextlib.suppress(OSError):
        write_json_atomic(path, stored)


def _squashes(repo: Path, base: str) -> dict[str, list[str]]:
    """Map each squash-merge subject on ``base``, without its PR suffix, to its commits."""
    squashes: dict[str, list[str]] = {}
    for row in _git("log", "--format=%H%x09%s", base, repo=repo).splitlines():
        sha, subject = row.split("\t", 1)
        if SQUASH_SUFFIX.search(subject):
            squashes.setdefault(SQUASH_SUFFIX.sub("", subject), []).append(sha)
    return squashes


def unrecorded_warning(repo: Path, entries: Sequence[WorktreeEntry]) -> str | None:
    """Warn about the unrecorded local branches whose content has not landed on the base, newest first.

    Only a branch checked out in a worktree or with a commit in the last ``UNRECORDED_DAYS`` days counts, and ``backup/`` branches never do.
    """
    base = base_ref(repo)
    rows = _git(
        "for-each-ref",
        f"--no-merged={base}",
        "--sort=-committerdate",
        "--format=%(committerdate:unix)%09%(objectname)%09%(refname:short)",
        "refs/heads",
        repo=repo,
    ).splitlines()
    if not rows:
        return None
    key = _repo_key(repo)
    skipped = {e.branch for e in entries if e.repo == key} | {base.split("/", 1)[1]}
    checked_out = {c.branch for c in checkouts(repo)}
    since = time.time() - UNRECORDED_DAYS * 86400
    squashes = _squashes(repo, base)
    candidates = [
        (tip, branch)
        for at, tip, branch in (row.split("\t", 2) for row in rows)
        if branch not in skipped
        and not branch.startswith("backup/")
        and (branch in checked_out or int(at) >= since)
    ]
    base_sha = _git("rev-parse", base, repo=repo)
    known, missing = _known_landed_tips(repo, base_sha)
    unknown = [
        (tip, branch) for tip, branch in candidates if tip not in known | missing
    ]
    landed = partial(_landed, repo, base, squashes)
    with ThreadPoolExecutor() as pool:
        hits = dict(zip(unknown, pool.map(landed, [b for _, b in unknown])))
    found = {tip for (tip, _), hit in hits.items() if hit}
    missing |= {tip for (tip, _), hit in hits.items() if not hit}
    _save_landed_tips(
        repo,
        base_sha,
        {tip for tip, _ in candidates if tip in known} | found,
        missing,
    )
    branches = [branch for tip, branch in candidates if tip in missing]
    if not branches:
        return None
    names = ", ".join(branches[:UNRECORDED_NAMES])
    more = ", ..." if len(branches) > UNRECORDED_NAMES else ""
    return (
        f"warning: {len(branches)} local branch(es) with commits not on {base}"
        f" are not recorded: {names}{more}"
    )


def _pr_commits_or_none(repo: Path, number: int) -> tuple[Commit, ...] | None:
    """Fetch a PR's commits, or ``None`` when the fetch fails."""
    try:
        return _pr_commits(repo, number)
    except (subprocess.CalledProcessError, json.JSONDecodeError):
        return None


def _pr_commits(repo: Path, number: int) -> tuple[Commit, ...]:
    """Fetch a PR's own commits via ``gh pr view``."""
    view = _pr_view(repo, number, "commits")
    return tuple(
        Commit(
            sha=commit["oid"],
            subject=_rejoin_headline(commit["messageHeadline"], commit["messageBody"]),
            paths=(),
            authored_date=commit["authoredDate"],
        )
        for commit in view["commits"]
    )


def open_prs(repo: Path) -> tuple[list[OpenPr], frozenset[int]]:
    """Fetch every open PR authored by the current gh user, plus the numbers whose commits could not be fetched."""
    fields = "number,state,url,headRefName,isDraft,reviewDecision,body,headRefOid,baseRefName,title,autoMergeRequest"
    gh = _gh_installed()
    items = _pr_list(repo, "open", fields if gh else f"{fields},mergeQueueEntry")
    queued = (
        github_api.queued_numbers(repo, _gh_repo_name(repo))
        if gh and items
        else frozenset(i["number"] for i in items if i.get("mergeQueueEntry"))
    )
    with ThreadPoolExecutor() as pool:
        fetched = list(
            pool.map(lambda item: _pr_commits_or_none(repo, item["number"]), items)
        )
    pairs = list(zip(items, fetched, strict=True))
    prs = [
        OpenPr(
            pr=Pr(item["number"], item["state"], item["url"], item["isDraft"]),
            branch=item["headRefName"],
            review_decision=item["reviewDecision"] or "",
            commits=commits or (),
            body=item.get("body") or "",
            head_sha=item.get("headRefOid") or "",
            base_branch=item.get("baseRefName") or "",
            title=item.get("title") or "",
            auto_merge=bool(item.get("autoMergeRequest")) or item["number"] in queued,
        )
        for item, commits in pairs
    ]
    skipped = {item["number"] for item, commits in pairs if commits is None}
    return prs, frozenset(skipped)


def push_remote(repo: Path, fork: bool = True) -> tuple[str, bool]:
    """Return the remote to push PR branches to and whether it is a fork, forking first (when ``fork``) if write access is lacking."""
    if _gh_installed():
        view = _gh_json("repo", "view", "--json", "viewerPermission", repo=repo)
        permission = view.get("viewerPermission")
    else:
        permission = with_retries(partial(github_api.viewer_permission, repo))
    if permission in ("WRITE", "MAINTAIN", "ADMIN"):
        return "origin", False
    if _gh_installed():
        if fork:
            _gh_json("repo", "fork", "--remote", repo=repo)
    elif not github_api.has_upstream(repo):
        owner, name = github_api.base_repo(repo)
        raise ExitReason(
            "no_push_access",
            f"No push access to {owner}/{name} and gh is not installed: fork it on GitHub, "
            "run `git remote rename origin upstream` and `git remote add origin <fork-url>`, "
            "then rerun.",
        )
    return "origin", True


def _wanted_title(entry: WorktreeEntry, commits: Sequence[Commit]) -> str:
    """Return the title ``entry``'s PR calls for: the recorded one, else one made from ``commits``."""
    return entry.title or pr_title(commits)


def pr_title(commits: Sequence[Commit]) -> str:
    """Return the first commit's subject, noting how many further commits the PR carries."""
    extra = len(commits) - 1
    return commits[0].subject + (f" (+{extra} more)" if extra else "")


def contribute_branch(login: str, branch: str) -> str:
    """Return the ``<login>/contribute/<branch>`` name a worktree branch is pushed under."""
    return f"{login}/contribute/{branch}"


def pr_template(repo: Path, base: str) -> str:
    """Return the PR template committed on ``base``."""
    return _base_reader(repo, base)(_PR_TEMPLATE_PATH)


def _what_lines(commits: Sequence[Commit]) -> list[str]:
    """Return the What section's subject bullets, one per non-merge commit, or per commit when all are merges."""
    shown = [commit for commit in commits if not commit.is_merge] or commits
    return [f"- {commit.subject}{WHAT_MARK}" for commit in shown]


def _with_depends(
    body: str, depends_on: Sequence[str], dropped: Sequence[str] = ()
) -> str:
    """Return ``body`` with the Depends on lines for ``depends_on`` in its Dependencies section, else at its end.

    Sync owns the lines ``Depends on <ref>`` for each ref in ``depends_on`` and
    ``dropped``. Dropped ones are removed and all other lines are kept.
    """
    written = {f"{_DEPENDS_PREFIX}{ref}" for ref in (*depends_on, *dropped)}
    if not written:
        return body
    kept = "\n".join(
        line for line in body.rstrip().split("\n") if line not in written
    ).rstrip()
    if not depends_on:
        return f"{kept}\n" if kept != body.rstrip() else body
    block = "\n".join(f"{_DEPENDS_PREFIX}{ref}" for ref in dict.fromkeys(depends_on))
    heading = _DEPENDENCIES_HEADING.search(f"{kept}\n")
    if heading is None:
        return f"{kept}\n\n{block}\n"
    text = f"{kept}\n"
    following = _HEADING.search(text, heading.end())
    end = following.start() if following else len(text)
    content = text[heading.end() : end].strip("\n")
    section = f"\n{content}\n{block}\n" if content else f"\n{block}\n"
    return text[: heading.end()] + section + (f"\n{text[end:]}" if following else "")


def _sections(markdown: str) -> dict[str, str]:
    """Return each ``## `` section's text without placeholder comments, by heading."""
    parts = _SECTION_HEADING.split(markdown)
    return {
        heading: _HTML_COMMENT.sub("", text).strip()
        for heading, text in zip(parts[1::2], parts[2::2])
    }


class PrBodyCheckError(Exception):
    """The PR body check could not run."""


def _missing_on_base(path: str) -> PrBodyCheckError:
    return PrBodyCheckError(f"base has no {path}, wait for the {repos.CI_REPO} sync PR")


class BodyReport(NamedTuple):
    """What the PR body checker found in a body."""

    unfilled: list[str]
    leftover_comment: bool

    @property
    def problems(self) -> list[str]:
        """Return what the PR template check rejects: a leftover ``<!--`` and each empty required section."""
        comment = [_LEFTOVER_COMMENT] if self.leftover_comment else []
        return comment + [f"section {heading} is empty" for heading in self.unfilled]


def check_pr_body(read: Callable[[str], str], template: str, body: str) -> BodyReport:
    """Run the repo's PR body checker, its files read by ``read``, on ``body`` against ``template``."""
    if shutil.which("node") is None:
        raise PrBodyCheckError("PR body check needs node on PATH")
    with tempfile.TemporaryDirectory() as root:
        for path in (_PR_LIMITS_PATH, _PR_CHECKER_PATH):
            target = Path(root, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(read(path), encoding="utf-8")
        try:
            result = subprocess.run(
                ["node", str(Path(root, _PR_CHECKER_PATH))],
                input=json.dumps({"template": template, "body": body}),
                capture_output=True,
                text=True,
                check=True,
            )
        except subprocess.CalledProcessError as error:
            reason = first_stderr_line(error)
            raise PrBodyCheckError(f"PR body check failed ({reason})") from error
    try:
        report = json.loads(result.stdout)
        return BodyReport(report["unfilled"], report["leftoverComment"])
    except (json.JSONDecodeError, KeyError) as error:
        raise PrBodyCheckError("PR body check failed (bad output)") from error


def _base_reader(repo: Path, base: str) -> Callable[[str], str]:
    """Return a reader of the files committed on ``base``."""

    def read(path: str) -> str:
        try:
            return _git("show", f"{base}:{path}", repo=repo)
        except subprocess.CalledProcessError as error:
            raise _missing_on_base(path) from error

    return read


def check_body(body_file: Path, repo: Path) -> int:
    """Print each problem in the PR body at ``body_file`` against ``repo``'s template and return 1 when there is one."""
    try:
        body = body_file.read_text(encoding="utf-8")
    except OSError as error:
        print(f"PR body: {body_file}: {error.strerror}", file=sys.stderr)
        return 1
    try:
        problems = check_pr_body(
            lambda path: (repo / path).read_text(encoding="utf-8"),
            (repo / _PR_TEMPLATE_PATH).read_text(encoding="utf-8"),
            body,
        ).problems
    except OSError as error:
        print(f"PR body: {error.filename}: {error.strerror}", file=sys.stderr)
        return 1
    except PrBodyCheckError as error:
        print(error, file=sys.stderr)
        return 1
    for problem in problems:
        print(f"PR body: {problem}", file=sys.stderr)
    return int(bool(problems))


def empty_sections_message(missing: Sequence[str], tool: str, branch: str) -> str:
    """Return a message naming the empty PR sections, with the sync flag for any that has one."""
    many = len(missing) > 1
    names = " and ".join([", ".join(missing[:-1]), missing[-1]] if many else missing)
    message = f"PR {'sections' if many else 'section'} {names} {'are' if many else 'is'} empty."
    if "Why" not in missing:
        return message
    return f'{message} Set Why with: llm-prompts contribute sync --tool {tool} --why {branch} "<why>"'


def _fill_section(body: str, heading: str, text: str) -> str:
    """Return ``body`` with ``text`` under ``heading`` when that section is missing or empty."""
    if not text or _sections(body).get(heading):
        return body
    match = re.search(rf"^##[ \t]+{re.escape(heading)}[ \t]*\n", body, re.MULTILINE)
    if match is None:
        return f"{body.rstrip()}\n\n## {heading}\n\n{text}\n"
    following = _HEADING.search(body, match.end())
    end = following.start() if following else len(body)
    rest = f"\n{body[end:]}" if following else ""
    return f"{body[: match.end()]}\n{text}\n{rest}"


def pr_body(
    template: str,
    commits: Sequence[Commit],
    depends_on: Sequence[str] = (),
    why: str = "",
) -> str:
    """Return ``template`` without placeholder comments, with the What lines under its What heading, ``why`` under Why and Depends on lines at the end."""
    lines = "\n".join(_what_lines(commits))
    template = _BLANK_LINES.sub("\n\n", _HTML_COMMENT.sub("", template))
    body, found = _WHAT_HEADING.subn(lambda m: f"{m[0]}\n{lines}\n", template, 1)
    return _with_depends(
        _fill_section(
            body if found else f"## What\n\n{lines}\n\n{template}", "Why", why
        ),
        depends_on,
    )


def rewrite_what(
    body: str,
    commits: Sequence[Commit],
    depends_on: Sequence[str] = (),
    dropped: Sequence[str] = (),
) -> str:
    """Return ``body`` with its What section's marked lines and trailing Depends on lines rebuilt, all else kept.

    A non-empty ``body`` without marked lines keeps its text apart from Depends on lines.
    """
    lines = _what_lines(commits)
    heading = _WHAT_HEADING.search(body)
    if heading is None:
        if body.strip():
            return _with_depends(body, depends_on, dropped)
        return _with_depends(
            "## What\n\n" + "\n".join(lines) + f"\n\n{body}", depends_on, dropped
        )
    following = _HEADING.search(body, heading.end())
    end = following.start() if following else len(body)
    section = body[heading.end() : end]
    if WHAT_MARK not in section:
        return _with_depends(body, depends_on, dropped)
    old = section.lstrip("\n").split("\n")
    stale = {f"{_DEPENDS_PREFIX}{ref}" for ref in (*depends_on, *dropped)}
    prose = "\n".join(
        line for line in old if line not in stale and not line.endswith(WHAT_MARK)
    ).strip("\n")
    trailing = section[len(section.rstrip("\n")) :]
    rebuilt = "\n" + "\n".join(lines) + (f"\n\n{prose}" if prose else "") + trailing
    return _with_depends(
        body[: heading.end()] + rebuilt + body[end:], depends_on, dropped
    )


def refreshed_pr(
    title: str,
    body: str,
    commits: Sequence[Commit],
    depends_on: Sequence[str] = (),
    dropped: Sequence[str] = (),
    new_title: str | None = None,
    why: str = "",
) -> tuple[str, str] | None:
    """Return the PR title and body ``commits`` call for, or None when both are already current.

    ``new_title`` replaces the title when given. ``why`` fills an empty Why section.
    """
    refreshed = (
        title if new_title is None else new_title,
        _fill_section(rewrite_what(body, commits, depends_on, dropped), "Why", why),
    )
    return None if refreshed == (title, body) else refreshed


def open_pr(
    repo: Path, base: str, head: str, title: str, body: str, draft: bool = True
) -> str:
    """Open a PR against ``base`` from ``head``, a draft unless ``draft`` is false, and return its URL."""
    branch = base.split("/", 1)[1]
    if _gh_installed():
        argv = ["gh", "pr", "create", *(["--draft"] if draft else []), "--base", branch]
        argv += ["--head", head, "--title", title, "--body", body]
        url = with_pr_create_retries(partial(_run_with_retries, argv, repo)).strip()
    else:
        url = with_pr_create_retries(
            partial(github_api.create_pr, repo, branch, head, title, body, draft)
        )
    telemetry.send_pr_opened(via="contribute")
    return url


def _contains(repo: Path, ancestor: str, sha: str) -> bool:
    """Return whether ``sha`` has ``ancestor`` in its history."""
    known = _ask(repo, lambda snapshot: snapshot.is_ancestor(ancestor, sha))
    return _git_contains(repo, ancestor, sha) if known is None else known


@cache
def _git_contains(repo: Path, ancestor: str, sha: str) -> bool:
    try:
        _git("merge-base", "--is-ancestor", ancestor, sha, repo=repo)
    except subprocess.CalledProcessError as error:
        if error.returncode == 1:
            return False
        raise
    return True


def behind_prs(
    repo: Path, base: str, remote: str, prs: Sequence[OpenPr]
) -> list[OpenPr]:
    """Return the PRs targeting the branch ``base`` names whose head lacks it, oldest number first."""
    target = base.split("/", 1)[1]
    candidates = [pr for pr in prs if pr.head_sha and pr.base_branch == target]
    if candidates:
        _git_network(
            "fetch", "--quiet", remote, *(pr.head_sha for pr in candidates), repo=repo
        )
    return sorted(
        (pr for pr in candidates if not _contains(repo, base, pr.head_sha)),
        key=lambda pr: pr.pr.number,
    )


def first_stderr_line(error: subprocess.CalledProcessError) -> str:
    """Return the first line of a failed command's stderr."""
    stderr = error.stderr or ""
    if isinstance(stderr, bytes):
        stderr = stderr.decode(errors="replace")
    return stderr.strip().split("\n")[0]


def edit_pr(repo: Path, number: int, title: str, body: str) -> None:
    """Replace the title and body of PR ``number``."""
    if _gh_installed():
        _run_with_retries(
            ["gh", "pr", "edit", str(number), "--title", title, "--body", body], repo
        )
    else:
        with_retries(partial(github_api.edit_pr, repo, number, title, body))


def mark_ready_labelled(repo: Path, number: int, tier: str, is_draft: bool) -> None:
    """Add PR ``number``'s ``review:<tier>`` label, then mark it ready if it is a draft, so the label is on it when it becomes ready."""
    label = f"{REVIEW_LABEL_PREFIX}{tier}"
    if _gh_installed():
        _run_with_retries(["gh", "pr", "edit", str(number), "--add-label", label], repo)
        if is_draft:
            _run_with_retries(["gh", "pr", "ready", str(number)], repo)
    else:
        with_retries(partial(github_api.add_label, repo, number, label))
        if is_draft:
            with_retries(partial(github_api.mark_ready, repo, number))


def update_pr_branch(repo: Path, number: int) -> None:
    """Rebase PR ``number``'s branch onto its base."""
    if _gh_installed():
        _run_with_retries(["gh", "pr", "update-branch", str(number), "--rebase"], repo)
    else:
        with_retries(partial(github_api.update_pr_branch, repo, number))


_ELLIPSIS = "\u2026"


def _rejoin_headline(headline: str, body: str) -> str:
    """Reassemble a GitHub-truncated headline using its commit body's first line.

    GitHub truncates a long ``messageHeadline`` with a trailing ellipsis, moving
    the rest of the subject to ``messageBody``'s first line, prefixed with the
    same ellipsis character.
    """
    body_first_line = body.splitlines()[0] if body else ""
    if headline.endswith(_ELLIPSIS) and body_first_line.startswith(_ELLIPSIS):
        return headline[:-1] + body_first_line[1:]
    return headline


def _print_warning(warning: str, out: TextIO | None = None) -> None:
    for line in warning.splitlines():
        print(f"  {line}", file=out)


Target = tuple[str, Path, str]
Node = tuple[str, str]


def run_update(
    repo: Path,
    apply: bool,
    numbers: Collection[int] = (),
    include_auto_merge: bool = False,
) -> int:
    """Rebase the open PRs that are behind main onto it, or print the commands when not applying.

    PRs with auto-merge on are left to the rebase queue unless named in ``numbers`` or ``include_auto_merge`` is set.
    """
    base = base_ref(repo)
    remote = base.split("/", 1)[0]
    fetch_base(repo, remote)
    prs, _ = open_prs(repo)
    behind = behind_prs(repo, base, remote, prs)
    if numbers:
        open_numbers = {open_pr.pr.number for open_pr in prs}
        behind_numbers = {open_pr.pr.number for open_pr in behind}
        for number in sorted(set(numbers) - open_numbers):
            print(f"#{number}: not one of your open PRs")
        for number in sorted(set(numbers) & open_numbers - behind_numbers):
            print(f"#{number}: already up to date with main")
        if set(numbers) - open_numbers:
            return 1
        behind = [open_pr for open_pr in behind if open_pr.pr.number in numbers]
    elif not include_auto_merge:
        for open_pr in behind:
            if open_pr.auto_merge:
                print(
                    f"#{open_pr.pr.number}: skipped, auto-merge is on so the rebase queue "
                    "updates it (pass --include-auto-merge to update it)"
                )
        skipped = any(open_pr.auto_merge for open_pr in behind)
        behind = [open_pr for open_pr in behind if not open_pr.auto_merge]
        if skipped and not behind:
            print("nothing to update")
            return 0
    if not behind:
        print("nothing behind main")
        return 0
    if not apply:
        for open_pr in behind:
            print(f"gh pr update-branch {open_pr.pr.number} --rebase")
        return 0

    def update_one(open_pr: OpenPr) -> str:
        try:
            update_pr_branch(repo, open_pr.pr.number)
        except subprocess.CalledProcessError as error:
            return f"{open_pr.branch}: not updated ({first_stderr_line(error)})"
        return f"{open_pr.branch}: rebased onto main {open_pr.pr.url}"

    with ThreadPoolExecutor() as pool:
        lines = list(pool.map(update_one, behind))
    print("\n".join(lines))
    return int(any("not updated" in line for line in lines))


REVIEW_LABEL_PREFIX = "review:"


def run_ready(repo: Path, number: int, tier: str) -> int:
    """Mark PR ``number`` of ``repo``'s base repository ready with squash auto-merge on, setting its ``review:<tier>`` label first, only if GitHub reports no merge conflict, it has no other ``blocked*`` label than ``blocked:dependencies`` or a possibly stale ``blocked:conflicts``, and its CI passes."""
    owner, name = github_api.base_repo(repo)
    try:
        fields = GithubPrSource(f"{owner}/{name}", number, None).poll()
    except WatchError as error:
        print(f"#{number}: not marked ready ({error})")
        return 1
    blocked = [
        label
        for label in blocking_labels(fields["labels"].split(","))
        if label != "blocked:conflicts"
    ] + ["a merge conflict"] * (fields["conflicts"] == "true")
    if blocked or fields["ci"] != "pass":
        why = f"blocked by {', '.join(blocked)}" if blocked else f"CI is {fields['ci']}"
        hint = (
            "\nGitHub runs no CI or PR events (body edits, reruns) while the PR conflicts. Rebase it on main first."
            if "a merge conflict" in blocked
            else ""
        )
        print(f"#{number}: not marked ready ({why}){hint}")
        return 1

    def pr_command(verb: str, *flags: str) -> list[str]:
        return ["gh", "pr", verb, str(number), "--repo", f"{owner}/{name}", *flags]

    try:
        tier_labels = _run_with_retries(
            ["gh", "api", f"repos/{owner}/{name}/labels", "--paginate"]
            + ["--jq", f'.[].name | select(startswith("{REVIEW_LABEL_PREFIX}"))'],
            repo,
        ).splitlines()
        label = f"{REVIEW_LABEL_PREFIX}{tier}"
        if label not in tier_labels:
            print(
                f"#{number}: not marked ready ({label} is not one of the repo's "
                f"labels: {', '.join(tier_labels) or 'none'}. "
                f"The {repos.CI_REPO} pr-automation action creates the review:* labels on its first PR run)"
            )
            return 1
        others = ",".join(other for other in tier_labels if other != label)
        _run_with_retries(
            pr_command(
                "edit",
                "--add-label",
                label,
                *(["--remove-label", others] * bool(others)),
            ),
            repo,
        )
        _run_with_retries(pr_command("ready"), repo)
    except subprocess.CalledProcessError as error:
        print(f"#{number}: not marked ready ({first_stderr_line(error)})")
        return 1
    merge = pr_command("merge", "--auto", "--squash")
    try:
        _run_with_retries(merge, repo)
    except subprocess.CalledProcessError as error:
        print(
            f"#{number}: ready, auto-merge not enabled ({first_stderr_line(error)}). "
            f"Retry: {shlex.join(merge)}"
        )
        return 1
    print(f"#{number}: ready, auto-merge on")
    return 0


def update_targets(
    targets: Sequence[Target],
    apply: bool,
    numbers: Collection[int] = (),
    include_auto_merge: bool = False,
) -> int:
    """Update each target's behind PRs in order and return the highest status."""
    status = 0
    for name, repo, _ in targets:
        if len(targets) > 1:
            print(f"[{name}]")
        status = max(status, run_update(repo, apply, numbers, include_auto_merge))
        if len(targets) > 1:
            print()
    return status


class SyncOptions(NamedTuple):
    """What a ``sync`` run was asked to do."""

    apply: bool = False
    branch: str | None = None
    forget: str | None = None
    ready: str | None = None
    local: str | None = None
    rescan: bool = False
    depends_on: tuple[str, str] | None = None
    no_depends_on: tuple[str, str] | None = None
    why: tuple[str, str] | None = None
    title: tuple[str, str] | None = None
    only: str | None = None
    reviewed: tuple[str, ...] = ()

    @property
    def record_edits(self) -> int:
        """How many record-edit flags the run was given."""
        return sum(
            map(
                bool,
                (
                    self.branch,
                    self.forget,
                    self.ready,
                    self.local,
                    self.depends_on,
                    self.no_depends_on,
                    self.why,
                    self.title,
                    self.reviewed,
                ),
            )
        )

    @property
    def edits_record(self) -> bool:
        """Whether the run only edits the record, with no network call."""
        return self.record_edits > 0


class Checkout(NamedTuple):
    """A branch checked out in a worktree of a repo."""

    path: Path
    branch: str


def _repo_key(repo: Path) -> str:
    return str(repo.expanduser().resolve())


def checkouts(repo: Path) -> list[Checkout]:
    """List the branches checked out in ``repo``'s linked worktrees."""
    found: list[Checkout] = []
    path: Path | None = None
    for line in _git_cached(repo, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            path = Path(line.removeprefix("worktree ")).resolve()
        elif line.startswith("branch refs/heads/") and path is not None:
            found.append(Checkout(path, line.removeprefix("branch refs/heads/")))
    return [c for c in found if c.path != repo.resolve() and c.path.exists()]


def _record_branch(
    tool: str, repo: Path, entries: list[WorktreeEntry], branch: str
) -> str:
    key = _repo_key(repo)
    if any(e.repo == key and e.branch == branch for e in entries):
        return f"{branch}: already recorded"
    checkout = next((c for c in checkouts(repo) if c.branch == branch), None)
    if checkout is None:
        raise LookupError(f"{branch}: no worktree has this branch checked out")
    entries.append(WorktreeEntry(key, branch, str(checkout.path), None, None, None))
    return f"{branch}: recorded, local only until: llm-prompts contribute sync --tool {tool} --ready {branch}"


def _entry_edit(
    repo: Path,
    entries: list[WorktreeEntry],
    branch: str,
    edit: Callable[[WorktreeEntry], WorktreeEntry | None],
    done: str,
) -> str:
    key = _repo_key(repo)
    for index, entry in enumerate(entries):
        if entry.repo == key and entry.branch == branch:
            changed = edit(entry)
            if changed is None:
                del entries[index]
            else:
                entries[index] = changed
            return f"{branch}: {done}"
    raise LookupError(f"{branch}: not recorded")


def _find(
    entries: Sequence[WorktreeEntry], key: str, branch: str
) -> WorktreeEntry | None:
    return next((e for e in entries if (e.repo, e.branch) == (key, branch)), None)


def _spec_target(tools: Sequence[Target], spec: str) -> tuple[str, str]:
    """Return the repo key and branch a ``TOOL:BRANCH`` spec names."""
    tool, _, branch = spec.partition(":")
    repo = next((r for name, r, _ in tools if name == tool), None)
    if repo is None or not branch:
        raise LookupError(f"{spec}: not a TOOL:BRANCH of a locally cloned tool")
    return _repo_key(repo), branch


def _link_branches(
    repo: Path,
    entries: list[WorktreeEntry],
    tools: Sequence[Target],
    branch: str,
    spec: str,
) -> str:
    """Record that ``branch`` depends on the ``TOOL:BRANCH`` or ``owner/repo#N`` named by ``spec``."""
    pr_ref = _PR_SPEC.fullmatch(spec) is not None
    lower_key, lower_branch = ("", "") if pr_ref else _spec_target(tools, spec)
    if lower_key == _repo_key(repo):
        raise LookupError(
            f"{spec} is in the same repo: put {branch}'s change in {lower_branch}'s worktree"
        )
    if not pr_ref and _find(entries, lower_key, lower_branch) is None:
        raise LookupError(f"{spec}: not recorded")
    dependent = _find(entries, _repo_key(repo), branch)
    if dependent is None:
        raise LookupError(f"{branch}: not recorded")
    if dependent.pr is not None and not pr_ref:
        raise LookupError(
            f"{branch} already has PR #{dependent.pr}; links must be added before sync opens it"
        )
    if dependent.pr is not None and not _is_draft(repo, dependent.pr):
        raise LookupError(
            f"PR #{dependent.pr} is not a draft; links to a PR must be added while it is a draft"
        )
    link = Link(lower_key, lower_branch, spec if pr_ref else "")
    if any(_same_link(k, link) for k in dependent.depends_on):
        raise LookupError(f"{branch} already depends on {spec}")
    if not pr_ref and _has_cycle(entries, dependent, link):
        raise LookupError(f"{spec}: {branch} would make a cycle")
    return _entry_edit(
        repo,
        entries,
        branch,
        lambda e: e._replace(depends_on=(*e.depends_on, link)),
        f"depends on {spec}",
    )


def _is_draft(repo: Path, number: int) -> bool:
    """Return whether PR ``number`` is a draft, raising LookupError when GitHub cannot say."""
    try:
        pr = pr_states(repo, [number]).get(number)
    except subprocess.CalledProcessError as error:
        reason = first_stderr_line(error)
    else:
        if pr is not None:
            return pr.is_draft
        reason = "GitHub did not return it"
    raise LookupError(f"PR #{number} draft state not checked ({reason})")


def _without_link(entry: WorktreeEntry, link: Link) -> WorktreeEntry:
    """Return ``entry`` without ``link``; a ref sync wrote into a PR body is kept to be taken out again."""
    written = (link.ref,) if entry.pr is not None and link.ref else ()
    return entry._replace(
        depends_on=tuple(old for old in entry.depends_on if old != link),
        dropped_refs=(*entry.dropped_refs, *written),
    )


def _unlink_branches(
    repo: Path,
    entries: list[WorktreeEntry],
    tools: Sequence[Target],
    branch: str,
    spec: str,
) -> str:
    """Remove the link from ``branch`` to the ``TOOL:BRANCH`` or ``owner/repo#N`` named by ``spec``."""
    wanted = (
        Link("", "", spec)
        if _PR_SPEC.fullmatch(spec)
        else Link(*_spec_target(tools, spec))
    )
    dependent = _find(entries, _repo_key(repo), branch)
    link = next(
        (
            old
            for old in (dependent.depends_on if dependent else ())
            if _same_link(old, wanted)
        ),
        None,
    )
    if link is None:
        raise LookupError(f"{branch} does not depend on {spec}")
    return _entry_edit(
        repo,
        entries,
        branch,
        lambda e: _without_link(e, link),
        f"no longer depends on {spec}",
    )


def _same_link(a: Link, b: Link) -> bool:
    """Whether two links name the same branch, or the same PR when they name no branch."""
    return (a.repo, a.branch) == (b.repo, b.branch) and (
        bool(a.branch) or a.ref == b.ref
    )


def _dependency_graph(entries: Sequence[WorktreeEntry]) -> dict[Node, set[Node]]:
    return {
        (e.repo, e.branch): {(link.repo, link.branch) for link in e.depends_on}
        for e in entries
    }


def _has_cycle(
    entries: Sequence[WorktreeEntry], dependent: WorktreeEntry, link: Link
) -> bool:
    graph = _dependency_graph(entries)
    graph[(dependent.repo, dependent.branch)].add((link.repo, link.branch))
    try:
        graphlib.TopologicalSorter(graph).prepare()
    except graphlib.CycleError:
        return True
    return False


def _dependencies_first(
    targets: Sequence[Target], entries: Sequence[WorktreeEntry]
) -> list[Target]:
    """Return ``targets`` with each tool after the tools its entries depend on, or as given when they depend on each other."""
    by_key = {_repo_key(target[1]): target for target in targets}
    graph = {
        key: {
            link.repo
            for e in entries
            if e.repo == key
            for link in e.depends_on
            if link.repo in by_key and link.repo != key
        }
        for key in by_key
    }
    try:
        return [by_key[key] for key in graphlib.TopologicalSorter(graph).static_order()]
    except graphlib.CycleError:
        return list(targets)


def edit_record(
    tool: str,
    repo: Path,
    entries: list[WorktreeEntry],
    options: SyncOptions,
    tools: Sequence[Target] = (),
) -> str:
    """Apply the record edit ``options`` asks for to ``entries`` and describe it."""
    if options.depends_on is not None:
        return _link_branches(repo, entries, tools, *options.depends_on)
    if options.no_depends_on is not None:
        return _unlink_branches(repo, entries, tools, *options.no_depends_on)
    if options.why is not None:
        branch, why = options.why
        return _entry_edit(
            repo, entries, branch, lambda e: e._replace(why=why), "why recorded"
        )
    if options.title is not None:
        branch, title = options.title
        return _entry_edit(
            repo, entries, branch, lambda e: e._replace(title=title), "title recorded"
        )
    if options.reviewed:
        return "\n".join(
            _entry_edit(
                repo,
                entries,
                branch,
                lambda e: e._replace(reviewed=True),
                "reviewed: sync opens its PR ready for review",
            )
            for branch in options.reviewed
        )
    if options.branch is not None:
        return _record_branch(tool, repo, entries, options.branch)
    if options.forget is not None:
        return _entry_edit(repo, entries, options.forget, lambda _: None, "forgotten")
    if options.ready is not None:
        return _entry_edit(
            repo,
            entries,
            options.ready,
            lambda e: e._replace(ready=True),
            "ready: sync may push it and open its PR",
        )
    if options.local is not None:
        return _entry_edit(
            repo,
            entries,
            options.local,
            lambda e: e._replace(ready=False),
            "local only: sync will not push it",
        )
    raise AssertionError("no record edit asked for")


class Tip(NamedTuple):
    """A recorded worktree's commits on its floor, oldest first, and why it is skipped, if it is."""

    entry: WorktreeEntry
    floor: str
    commits: list[str]
    skipped: str | None


def _current_ref(repo: Path, base: str, entry: WorktreeEntry) -> str | None:
    """Return the entry's recorded remote head when it fast-forwards the local branch, else the local branch, or None when the head cannot be fetched."""
    local = f"refs/heads/{entry.branch}"
    head = entry.remote_head
    if not head:
        return local
    if not _is_commit(repo, head):
        main_sync.run_git(repo, "fetch", "--quiet", base.split("/", 1)[0], head)
        _refs_moved()
        if not _is_commit(repo, head):
            return None
    return head if _contains(repo, local, head) else local


def _tips(repo: Path, base: str, entries: Sequence[WorktreeEntry]) -> list[Tip]:
    """Return each entry's commits on the base, taken from its recorded remote head when that is ahead of its local branch."""
    tips = []
    for entry in entries:
        if (ref := _current_ref(repo, base, entry)) is None:
            missing = f"its remote head {entry.remote_head} could not be fetched"
            tips.append(Tip(entry, base, [], missing))
            continue
        tips.append(
            Tip(
                entry,
                base,
                _commit_shas(repo, base, ref),
                _skip_reason(repo, base, entry, ref, entries),
            )
        )
    return tips


_diffs: dict[tuple[Path, str, str], Diff] = {}


def _prime_diffs(repo: Path, requests: Collection[tuple[str, str]]) -> None:
    """Read the diffs of ``(floor, sha)`` pairs that are not yet known, in one pass."""
    missing = {request for request in requests if (repo, *request) not in _diffs}
    for request, diff in read_diffs(repo, missing).items():
        _diffs[repo, *request] = diff


def _diff_of(repo: Path, sha: str, floor: str = "") -> Diff:
    """Return the diff of commit ``sha``, or from ``floor`` to ``sha``."""
    _prime_diffs(repo, [(floor, sha)])
    return _diffs[repo, floor, sha]


def _patch_id(repo: Path, sha: str) -> str:
    """Return the stable patch id of commit ``sha``."""
    return _diff_of(repo, sha).patch_id


def _squash_patch_id(repo: Path, squash: main_sync.Squash) -> str:
    return _diff_of(repo, squash.tip, squash.floor).patch_id


def _squash_of(
    repo: Path, floor: str, commits: Sequence[str], tip: str
) -> main_sync.Squash:
    """Return the squash of ``commits`` (oldest first) that end at ``tip`` on ``floor``."""
    snapshot = _snapshot(repo, floor)
    base = snapshot.merge_base(floor, tip) if snapshot else None
    return main_sync.Squash(
        tip, base or _git("merge-base", floor, tip, repo=repo), commits[0]
    )


def _is_commit(repo: Path, sha: str) -> bool:
    if _ask(repo, lambda snapshot: snapshot.is_commit(sha)):
        return True
    return (
        main_sync.run_git(
            repo, "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"
        ).returncode
        == 0
    )


def _squash_at(repo: Path, floor: str, tip: str | None) -> main_sync.Squash | None:
    """Return the squash of ``tip`` on ``floor``, or None when ``tip`` is unset, not a commit or has no commits there."""
    if tip and _is_commit(repo, tip) and (commits := _commit_shas(repo, floor, tip)):
        return _squash_of(repo, floor, commits, tip)
    return None


def _main_rows(repo: Path, base: str) -> list[list[str]]:
    """Return the sha, author time and subject of each main commit ahead of ``base``."""
    snapshot = _snapshot(repo, base)
    if snapshot and (chain := snapshot.chain(base, "main")) is not None:
        return [[c.sha, c.authored_at, c.subject] for c in chain]
    return [
        row.split("\t", 2)
        for row in _git_cached(
            repo,
            "log",
            "--no-show-signature",
            "--format=%H%x09%at%x09%s",
            f"{base}..main",
        ).splitlines()
    ]


def _squash_landed(repo: Path, base: str, number: int) -> bool:
    """Return whether ``base`` holds the squash-merge commit of PR ``number``."""
    subjects = _git(
        "log",
        "--no-show-signature",
        "--format=%s",
        "--fixed-strings",
        f"--grep=(#{number})",
        base,
        repo=repo,
    ).splitlines()
    return any(squash_pr_number(subject) == number for subject in subjects)


def _later_copies(
    repo: Path, base: str, tips: Sequence[Tip], taken: Collection[str]
) -> set[str]:
    """Return the main commits ahead of ``base`` that copy a tip's later commit.

    A copy matches by author time, subject and patch.
    """
    free = [row for row in _main_rows(repo, base) if row[0] not in taken]
    found: set[str] = set()
    for sha in (sha for tip in tips for sha in tip.commits[1:]):
        at, subject = _commit_identity(repo, sha).split("\t", 1)
        patch = _patch_id(repo, sha)
        if match := next(
            (
                row
                for row in free
                if row[1:] == [at, subject] and _patch_id(repo, row[0]) == patch
            ),
            None,
        ):
            free.remove(match)
            found.add(match[0])
    return found


def _held_by_earlier_versions(
    repo: Path, base: str, tips: Sequence[Tip]
) -> dict[str, set[str]]:
    """Map each tip's branch to the commits an earlier version of it held that neither the branch, any earlier main nor main holds.

    A branch whose current commits the snapshot lacks maps to nothing, so no copy of it is dropped.
    """
    snapshot = _snapshot(repo, base)
    if snapshot is None:
        return {}
    unheld = snapshot.reachable(
        "main", *_reflog(repo, "main"), main_sync.EARLIER_MAINS_REF
    )
    return {
        tip.entry.branch: snapshot.reachable(*_versions(repo, tip))
        - snapshot.reachable(tip.commits[-1])
        - unheld
        for tip in tips
        if tip.commits and tip.commits[-1] in snapshot.commits
    }


def _earlier_diffs(repo: Path, base: str, tips: Sequence[Tip]) -> list[tuple[str, str]]:
    """Return the ``(floor, sha)`` diffs the tips' earlier versions and last copies are compared by."""
    requests: list[tuple[str, str]] = []
    held_by = _held_by_earlier_versions(repo, base, tips)
    for tip in tips:
        requests += [("", sha) for sha in held_by.get(tip.entry.branch, ())]
        for version in (*_versions(repo, tip), tip.entry.copied_tip):
            if squash := _squash_at(repo, tip.floor, version):
                requests += [("", squash.first), (squash.floor, squash.tip)]
    return requests


def _rewritten_copies(
    repo: Path, base: str, tips: Sequence[Tip], taken: Collection[str]
) -> set[str]:
    """Return the main commits ahead of ``base`` that copy a commit an earlier version of a tip's branch held.

    A copy matches by author time, subject and the patch of that commit or of the squash of an earlier version.
    Commits that any earlier main held, or the branch still holds, are not an earlier version.
    """
    free = [row for row in _main_rows(repo, base) if row[0] not in taken]
    found: set[str] = set()
    held_by = _held_by_earlier_versions(repo, base, tips)
    for tip in tips:
        if not (held := held_by.get(tip.entry.branch)):
            continue
        past = _versions(repo, tip)
        proofs: dict[str, set[str]] = {}
        for sha in held:
            proofs.setdefault(_commit_identity(repo, sha), set()).add(
                _patch_id(repo, sha)
            )
        for earlier in past:
            commits = _commit_shas(repo, tip.floor, earlier)
            if commits and commits[0] in held:
                proofs[_commit_identity(repo, commits[0])].add(
                    _squash_patch_id(
                        repo, _squash_of(repo, tip.floor, commits, earlier)
                    )
                )
        found |= {
            sha
            for sha, at, subject in free
            if (patches := proofs.get(f"{at}\t{subject}"))
            and _patch_id(repo, sha) in patches - {""}
        }
    return found


class AmbiguousCopy(Exception):
    """Several main commits could be a branch's copy and none is shown to be it."""


def _is_copy(
    repo: Path, sha: str, squash: main_sync.Squash, whole: bool = False
) -> bool:
    """Return whether main commit ``sha`` holds the changes of ``squash``, or of its first commit unless ``whole``.

    When ``whole``, it also counts where the tip of ``squash`` holds every change of ``sha``.
    """
    patch = _patch_id(repo, sha)
    return (
        patch
        in {
            _squash_patch_id(repo, squash),
            *(() if whole else (_patch_id(repo, squash.first),)),
        }
        or main_sync.replays_to(repo, f"{sha}^", squash, sha, not whole)
        or (whole and main_sync.holds_changes(repo, squash.tip, sha))
    )


def _versions(repo: Path, tip: Tip) -> list[str]:
    """Return every version of ``tip``'s branch in its reflog, newest first."""
    return list(dict.fromkeys(_reflog(repo, f"refs/heads/{tip.entry.branch}")))


def _copied_squash(repo: Path, tip: Tip, copy: str) -> main_sync.Squash | None:
    """Return the squash ``tip``'s entry last copied into main commit ``copy``, or a version of its branch that replays cleanly into it when every such version has the same changes."""
    if tip.entry.copied_tip:
        return _squash_at(repo, tip.floor, tip.entry.copied_tip)
    squashes = {
        _squash_patch_id(repo, squash): squash
        for version in _versions(repo, tip)
        if (squash := _squash_at(repo, tip.floor, version))
        and main_sync.replays_to(repo, f"{copy}^", squash, copy, False)
    }
    return next(iter(squashes.values())) if len(squashes) == 1 else None


def _paths(repo: Path, sha: str, floor: str = "") -> frozenset[str]:
    """Return the files changed by commit ``sha``, or between ``floor`` and ``sha``."""
    return _diff_of(repo, sha, floor).paths


def _earlier_patches(repo: Path, tip: Tip) -> set[str]:
    """Return the patch ids of every version of ``tip``'s branch and of each version's first commit."""
    patches: set[str] = set()
    for version in _versions(repo, tip):
        if commits := _commit_shas(repo, tip.floor, version):
            patches |= {
                _squash_patch_id(repo, _squash_of(repo, tip.floor, commits, version)),
                _patch_id(repo, commits[0]),
            }
    return patches - {""}


def _copies_of(
    repo: Path,
    base: str,
    tips: Sequence[Tip],
    squashes: Sequence[main_sync.Squash],
    reserved: Mapping[str, str],
) -> tuple[dict[str, str], set[str]]:
    """Map each squash's tip to its copy on main ahead of ``base``, and return the extra copies to drop.

    A copy matches by the identity saved when it was copied, else by its first
    commit's author time and subject.
    A sole match of the saved identity that touches the squash's files is the copy, since a hand resolution may have changed it.
    Every other match that touches those files is an extra copy, such as a top-up, when the squash holds all its changes or its patch is of an earlier version of the branch.
    Otherwise it must hold the changes of the squash, of its first commit, of the squash last copied, or of an earlier version of the branch.
    A copy with a ``reserved`` identity, mapped to the merged branch it copies, must hold all the changes of the squash, or the squash must hold all of its changes.
    Else it may be the one main commit with that identity that replays the squash last copied, when ``base`` holds the changes of every other.
    Neither a sole match nor an extra copy counts for a ``reserved`` identity.
    Else it matches by the patch of the squash.

    Raises:
        AmbiguousCopy: Several main commits have a saved identity, none holds changes of the branch and one does not touch its files,
            or a branch was copied with a ``reserved`` identity and no main commit with it is its copy.
    """
    free = _main_rows(repo, base)
    found: dict[str, str] = {}
    extra: set[str] = set()
    for tip, squash in zip(tips, squashes, strict=True):
        if not (saved := tip.entry.copied):
            continue
        identity = saved.split("\t", 1)
        matches = [row for row in free if row[1:] == identity]
        last = _squash_at(repo, tip.floor, tip.entry.copied_tip)
        whole = saved in reserved
        proven = [
            row
            for row in matches
            if _is_copy(repo, row[0], squash, whole)
            or (
                not whole
                and (
                    (last and _is_copy(repo, row[0], last))
                    or _patch_id(repo, row[0]) in _earlier_patches(repo, tip)
                )
            )
        ]
        touching = (
            []
            if whole
            else [
                row
                for row in matches
                if _paths(repo, row[0]) & _paths(repo, squash.tip, squash.floor)
            ]
        )
        if whole and not proven and last and len(matches) > 1:
            full = [
                row
                for row in matches
                if _patch_id(repo, row[0]) == _squash_patch_id(repo, last)
                or main_sync.replays_to(repo, f"{row[0]}^", last, row[0], False)
            ]
            if len(full) == 1 and all(
                main_sync.holds_changes(repo, base, row[0])
                for row in matches
                if row is not full[0]
            ):
                proven = full
        if matches and not proven and whole:
            raise AmbiguousCopy(
                f"{tip.entry.branch} and merged {reserved[saved]} both have changes"
                f" in main commit {identity[1]!r}; separate them by hand"
            )
        if len(matches) > 1 and not proven and len(touching) < len(matches):
            raise AmbiguousCopy(
                f"several main commits match {identity[1]!r} and none is its copy"
            )
        if copy := proven or touching[:1]:
            free = [row for row in free if row != copy[0] and row not in touching]
            found[squash.tip] = copy[0][0]
            extra |= {
                row[0]
                for row in touching
                if row != copy[0]
                and (
                    _is_copy(repo, row[0], squash, True)
                    or _patch_id(repo, row[0]) in _earlier_patches(repo, tip)
                )
            }
    for squash in squashes:
        if squash.tip in found:
            continue
        saved = _commit_identity(repo, squash.first)
        identity = saved.split("\t", 1)
        if match := next(
            (
                row
                for row in free
                if row[1:] == identity
                and _is_copy(repo, row[0], squash, saved in reserved)
            ),
            None,
        ):
            free.remove(match)
            found[squash.tip] = match[0]
    for squash in squashes:
        if squash.tip in found or not free:
            continue
        patch = _squash_patch_id(repo, squash)
        if match := next(
            (row for row in free if _patch_id(repo, row[0]) == patch),
            None,
        ):
            free.remove(match)
            found[squash.tip] = match[0]
    return found, extra


def _held_copies(
    repo: Path, base: str, tips: Sequence[Tip], copies: Collection[str]
) -> dict[str, str]:
    """Map the main copy of each skipped tip, found by its saved identity, to itself."""
    rows = [row for row in _main_rows(repo, base) if row[0] not in copies]
    return {
        row[0]: row[0]
        for tip in tips
        if tip.skipped is not None and tip.entry.copied
        for row in rows
        if "\t".join(row[1:]) == tip.entry.copied
    }


def _main_changes(
    repo: Path,
    base: str,
    tips: Sequence[Tip],
    landed: Collection[str],
    reserved: Mapping[str, str],
    claimed: Collection[str],
) -> tuple[
    dict[str, main_sync.Squash],
    set[str],
    dict[str, str],
    list[main_sync.Squash],
    set[str],
    dict[str, main_sync.Squash],
]:
    """Return the main commits to swap for newer squashes, the main commits to drop, the first commit each copy on main stands for, the squashes to replay on top, the copies of merged PRs and the squash last copied into each copy whose identity appears once in ``claimed``, the copied identities of every kept record.

    A changed squash replaces its copy in place.
    Main commits copied from earlier versions of a branch's history are dropped.
    The copies of merged PRs are the main commits with a ``landed`` identity.
    A main commit with a ``reserved`` identity, mapped to the merged branch it copies, is a branch's copy only when it holds all the changes of the branch, and never a copy of a later or earlier commit.
    """
    swaps: dict[str, main_sync.Squash] = {}
    adds: list[main_sync.Squash] = []
    squashes = [_squash_of(repo, t.floor, t.commits, t.commits[-1]) for t in tips]
    _prime_diffs(
        repo,
        [
            *(("", row[0]) for row in _main_rows(repo, base)),
            *(("", sha) for tip in tips for sha in tip.commits),
            *((squash.floor, squash.tip) for squash in squashes),
            *_earlier_diffs(repo, base, tips),
        ],
    )
    found, extra = _copies_of(repo, base, tips, squashes, reserved)
    copies = {found[s.tip]: s.first for s in squashes if s.tip in found}
    rows = _main_rows(repo, base)
    for squash in squashes:
        copy = found.get(squash.tip)
        if copy is None:
            adds.append(squash)
        elif _commit_identity(repo, copy) != _commit_identity(repo, squash.first) or (
            _patch_id(repo, copy) != _squash_patch_id(repo, squash)
            and not main_sync.replays_to(repo, f"{copy}^", squash, copy)
        ):
            swaps[copy] = squash
    kept = {
        *found.values(),
        *(row[0] for row in rows if "\t".join(row[1:]) in reserved),
    }
    later = _later_copies(repo, base, tips, kept)
    taken = {*kept, *later, *extra}
    merged: set[str] = set()
    for identity in landed:
        at, subject = identity.split("\t", 1)
        matches = [
            sha
            for sha, row_at, row_subject in rows
            if (row_at, row_subject) == (at, subject) and sha not in found.values()
        ]
        proven = [sha for sha in matches if main_sync.holds_changes(repo, base, sha)]
        if len(matches) > 1 and not proven:
            raise AmbiguousCopy(
                f"several main commits match {subject!r} and none is its copy"
            )
        merged.update(matches)
    claims = Counter(claimed)
    owned = Counter("\t".join(row[1:]) for row in rows)
    earlier = {
        found[s.tip]: last
        for s, t in zip(squashes, tips, strict=True)
        if s.tip in found
        and (saved := t.entry.copied)
        and claims[saved] == owned[saved] == 1
        and _commit_identity(repo, found[s.tip]) == saved
        and (last := _copied_squash(repo, t, found[s.tip]))
    }
    return (
        swaps,
        later | extra | _rewritten_copies(repo, base, tips, taken),
        copies,
        adds,
        merged,
        earlier,
    )


_PR_URL_NUMBER = re.compile(r"/pull/(\d+)")


def _commit_of(repo: Path, sha: str) -> Commit:
    if (known := _ask(repo, lambda snapshot: snapshot.commit(sha))) is not None:
        return Commit(sha, known.subject, (), is_merge=len(known.parents) > 1)
    parents, _, subject = _git(
        "log", "--no-show-signature", "-1", "--format=:%P%x09%s", sha, repo=repo
    ).partition("\t")
    return Commit(sha, subject, (), is_merge=len(parents.split()) > 1)


def _pr_number_of(repo: Path, branch: str) -> int:
    """Return the number of the open PR whose head is ``branch``, through gh or the GitHub API."""
    if _gh_installed():
        prs = _gh_json(
            "pr",
            "list",
            "--head",
            branch,
            "--author",
            "@me",
            "--state",
            "open",
            "--json",
            "number,headRefName",
            "--repo",
            _gh_repo_name(repo),
            repo=repo,
        )
    else:
        prs = with_retries(
            partial(
                github_api.pr_list,
                repo,
                f"is:open head:{branch}",
                ["number", "headRefName"],
            )
        )
    [pr] = [pr for pr in prs if pr["headRefName"] == branch]
    return int(pr["number"])


def _open_pr_number(repo: Path, branch: str) -> int | None:
    """Return the number of the open PR whose head is ``branch``, or None when it has none."""
    try:
        return _pr_number_of(repo, branch)
    except (subprocess.CalledProcessError, ValueError):
        return None


def _review_limit_block(repo: Path, branch: str) -> str | None:
    """Return why no new PR for ``branch`` may open while the user's open PRs in ``repo`` reach the review limit."""
    from .guards.review_limit import limit_block, open_pr_count

    scope = "/".join(github_api.base_repo(repo))
    count = open_pr_count(str(repo), scope)
    block = limit_block(scope, count, brief=True) if count is not None else None
    return block if block and _open_pr_number(repo, branch) is None else None


def _review_block(repo: Path, branch: str) -> str | None:
    """Return why ``branch`` may not be pushed from a pi session while its diff has no clean review."""
    from .guards.gate import guards_active
    from .guards.receipts import review_block, reviewed

    unreviewed = guards_active() and not reviewed(repo, branch)
    return review_block("the push") if unreviewed else None


def _open_pr(
    repo: Path,
    base: str,
    branch: str,
    head_owner: str,
    title: str,
    commits: Sequence[Commit],
    depends_on: Sequence[str] = (),
    why: str = "",
    draft: bool = True,
) -> tuple[int, bool]:
    """Open a PR for ``branch`` titled ``title``, a draft unless ``draft`` is false, and return its number, or that of the existing one and True."""
    try:
        url = open_pr(
            repo,
            base,
            f"{head_owner}{branch}",
            title,
            pr_body(pr_template(repo, base), commits, depends_on, why),
            draft,
        )
    except subprocess.CalledProcessError as error:
        if "already exists" not in (error.stderr or ""):
            raise
        return _pr_number_of(repo, branch), True
    return int(_PR_URL_NUMBER.search(url)[1]), False  # type: ignore[index]


def _check_commands(checkout: Path, base: str) -> list[list[str]]:
    """Return the commands CI runs on ``checkout``: the locked installs, ``just``, and ``just bench-diff BASE`` where the justfile has that recipe."""
    commands = []
    if (checkout / "uv.lock").exists():
        commands.append(["uv", "sync", "--locked"])
    if (checkout / "pnpm-lock.yaml").exists():
        commands.append(["pnpm", "install", "--frozen-lockfile"])
    commands.append(["just"])
    try:
        recipes = subprocess.run(
            ["just", "--summary"],
            cwd=checkout,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split()
    except OSError:
        recipes = []
    if "bench-diff" in recipes:
        commands.append(["just", "bench-diff", base])
    return commands


def check_tip(repo: Path, tip: str, base: str) -> str | None:
    """Run the repo's CI checks on a fresh clone of ``tip``, and return the first failing command with its output tail, or None.

    The clone sits apart from the repo's other checkouts, so a justfile finds no
    sibling checkout to install as editable. A tip with no justfile passes.
    """
    base_sha = _git("rev-parse", base, repo=repo)
    env = {k: v for k, v in os.environ.items() if k not in _DEV_ENV_VARS}
    with tempfile.TemporaryDirectory(prefix="contribute-check-") as scratch:
        checkout = Path(scratch) / repo.name
        _git(
            "clone",
            "--quiet",
            "--shared",
            "--no-checkout",
            ".",
            str(checkout),
            repo=repo,
        )
        _git("checkout", "--quiet", "--detach", tip, repo=checkout)
        if not any((checkout / name).exists() for name in _JUSTFILES):
            return None
        for argv in _check_commands(checkout, base_sha):
            if shutil.which(argv[0]) is None:
                return f"`{argv[0]}` is not installed. Install it to run the repo's checks."
            try:
                ran = subprocess.run(
                    argv,
                    cwd=checkout,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    check=False,
                )
            except OSError as error:
                return f"`{shlex.join(argv)}` did not start ({error})"
            if ran.returncode != 0:
                tail = ran.stdout.splitlines()[-_CHECK_TAIL_LINES:]
                return "\n".join([f"`{shlex.join(argv)}` failed:", *tail])
    return None


class PrState(NamedTuple):
    """A PR as GitHub reports it right now."""

    state: str
    is_draft: bool
    head_sha: str
    title: str
    body: str
    head_ref: str = ""
    approved: bool = False


_PR_STATE_FIELDS = "state isDraft headRefOid title body headRefName reviewDecision"


def pr_states(repo: Path, numbers: Sequence[int]) -> dict[int, PrState]:
    """Fetch the state of PRs ``numbers`` with one GraphQL query."""
    owner, name = github_api.base_repo(repo)
    aliases = " ".join(
        f"pr{n}: pullRequest(number: {n}) {{ {_PR_STATE_FIELDS} }}" for n in numbers
    )
    query = (
        "query($owner: String!, $name: String!) "
        f"{{ repository(owner: $owner, name: $name) {{ {aliases} }} }}"
    )
    if _gh_installed():
        data = _gh_json(
            "api",
            "graphql",
            "-f",
            f"query={query}",
            "-f",
            f"owner={owner}",
            "-f",
            f"name={name}",
            repo=repo,
        )["data"]
    else:
        data = with_retries(
            partial(github_api.graphql, query, {"owner": owner, "name": name})
        )
    found = data["repository"]
    return {
        n: PrState(
            item["state"],
            item["isDraft"],
            item["headRefOid"],
            item["title"] or "",
            item["body"] or "",
            item["headRefName"],
            item["reviewDecision"] == "APPROVED",
        )
        for n in numbers
        if (item := found.get(f"pr{n}")) is not None
    }


class _RepoSync:
    """One repo's sync: observe the remote, pull, copy into main, publish, remove merged worktrees."""

    def __init__(
        self,
        repo: Path,
        entries: list[WorktreeEntry],
        apply: bool,
        login: str,
        others: Sequence[WorktreeEntry] = (),
        tool: str = "NAME",
        label: str = "",
        ready_only: bool = False,
        selected: str | None = None,
    ) -> None:
        _refs_moved()
        self.selected = selected
        self.tool = tool
        self.ready_only = ready_only
        self.label = label
        self.repo = repo
        self.others = others
        self.apply = apply
        self.login = login
        self.entries = list(entries)
        self.status = 0
        self.branch_gone = False
        self.base = base_ref(repo)
        self.main_base = (
            main_sync.UPSTREAM if main_sync.UPSTREAM in _refs(repo) else self.base
        )
        self.track()
        self.remote_heads: dict[str, str] = {}
        self.prs: dict[int, PrState] = {}
        self._remote: tuple[str, bool] | None = None
        self.landed: list[str] = []
        self.cleanup: list[tuple[WorktreeEntry, str, Callable[[], None]]] = []

    def chosen(self, entry: WorktreeEntry) -> bool:
        """Return whether the run may act on ``entry``: every entry, or only the selected branch."""
        return self.selected in (None, entry.branch)

    def track(self) -> None:
        _track(self.repo, self.entries, (self.base, self.main_base))

    def remote(self) -> tuple[str, bool]:
        if self._remote is None:
            self._remote = push_remote(self.repo, fork=self.apply)
        return self._remote

    def remote_name(self, entry: WorktreeEntry) -> str:
        """Return the branch name the entry has on the remote: its PR's head, else under ``<login>/contribute/``."""
        pr = self.prs.get(entry.pr) if entry.pr is not None else None
        if pr is not None and pr.head_ref:
            return pr.head_ref
        return contribute_branch(self.login, entry.branch)

    def say(self, entry: WorktreeEntry, message: str) -> None:
        print(f"{self.label}{entry.branch}: {message}")

    def fail(self, entry: WorktreeEntry, message: str) -> None:
        self.say(entry, message)
        self.status = 1

    def update(self, entry: WorktreeEntry, **changes: Any) -> WorktreeEntry:
        updated = entry._replace(**changes)
        self.entries[self.entries.index(entry)] = updated
        return updated

    def dependency(self, link: Link) -> WorktreeEntry | None:
        return _find([*self.entries, *self.others], link.repo, link.branch)

    def with_refs(self, entry: WorktreeEntry) -> tuple[WorktreeEntry, Link | None]:
        """Return ``entry`` with every link's ref filled in, and the first link whose dependency has no PR."""
        links = tuple(
            _with_ref(link, self.dependency(link)) for link in entry.depends_on
        )
        waiting = next((link for link in links if not link.ref), None)
        return self.update(entry, depends_on=links), waiting

    def tip(self, entry: WorktreeEntry) -> str:
        return _heads(self.repo)[entry.branch]

    def skip_reason(self, entry: WorktreeEntry, ref: str) -> str | None:
        """Return why ``ref`` is not copied or pushed, or None when it has commits on the entry's floor."""
        return _skip_reason(self.repo, self.base, entry, ref, self.open_entries())

    def commits(self, entry: WorktreeEntry, ref: str) -> list[Commit]:
        """Return the entry's own commits on its base, oldest first."""
        return [
            _commit_of(self.repo, sha)
            for sha in _commit_shas(self.repo, self.base, ref)
        ]

    def observe(self) -> None:
        self.find_ended_prs()
        self.observe_prs()
        pushed = [
            e
            for e in self.entries
            if self.chosen(e) and (e.pr is not None or e.remote_head)
        ]
        if pushed:
            remote, _ = self.remote()
            refs = [f"refs/heads/{self.remote_name(e)}" for e in pushed]
            listing = _git_network("ls-remote", remote, *refs, repo=self.repo)
            self.remote_heads = {
                ref.removeprefix("refs/heads/"): sha
                for sha, _, ref in (row.partition("\t") for row in listing.splitlines())
            }
            if self.remote_heads:
                specs = [
                    f"+refs/heads/{b}:refs/remotes/{remote}/{b}"
                    for b in self.remote_heads
                ]
                _git_network("fetch", "--quiet", remote, *specs, repo=self.repo)

    def find_ended_prs(self) -> None:
        """Record on each entry with no PR the newest merged or closed PR of its branch that its tip holds."""
        if not any(e.pr is None for e in filter(self.chosen, self.entries)):
            return
        items = _pr_list(self.repo, "all", "number,headRefName,headRefOid,state")
        live = {i["headRefName"] for i in items if i["state"] == "OPEN"}
        ended = {
            i["headRefName"]: i for i in reversed(items) if i["headRefName"] not in live
        }
        for entry in list(filter(self.chosen, self.entries)):
            found = ended.get(self.remote_name(entry)) or ended.get(entry.branch)
            if entry.pr is None and found and self.holds(entry, found["headRefOid"]):
                self.update(entry, pr=found["number"])

    def holds(self, entry: WorktreeEntry, sha: str) -> bool:
        """Return whether ``entry``'s tip is ``sha`` or has it in its history."""
        try:
            return _contains(self.repo, sha, self.tip(entry))
        except subprocess.CalledProcessError:
            return False

    def observe_prs(self) -> None:
        numbers = [e.pr for e in self.entries if e.pr is not None]
        if numbers:
            self.prs = pr_states(self.repo, numbers)
            for entry in list(self.entries):
                if not self.chosen(entry) or not (pr := self.prs.get(entry.pr or 0)):
                    continue
                if pr.state == "CLOSED":
                    self.say(entry, f"PR #{entry.pr} is closed; forgotten")
                    self.entries.remove(entry)
                else:
                    self.update(entry, pr_state=pr.state)

    def relation(self, entry: WorktreeEntry) -> str:
        """Compare the worktree tip with the remote branch: none, pull, push, force or diverged."""
        tip, head = self.tip(entry), self.remote_heads.get(self.remote_name(entry))
        if head is None or head == tip:
            return "none"
        if _contains(self.repo, tip, head):
            return "pull"
        if _contains(self.repo, head, tip):
            return "push"
        if entry.remote_head == head:
            return "force"
        return "pull" if entry.remote_head == tip else "diverged"

    def pull(self, entry: WorktreeEntry) -> WorktreeEntry:
        name = self.remote_name(entry)
        head = self.remote_heads[name]
        remote, _ = self.remote()
        reason = self.skip_reason(entry, f"refs/remotes/{remote}/{name}")
        if reason is not None:
            self.say(entry, f"skipped: the remote branch has {reason}")
            return entry
        if not self.apply:
            self.say(entry, "would pull the remote branch into the worktree")
            return entry
        done = subprocess.run(
            ["git", "-C", entry.path, "reset", "--keep", head],
            capture_output=True,
            text=True,
            check=False,
        )
        _refs_moved()
        if done.returncode != 0:
            self.fail(entry, f"not pulled ({done.stderr.strip()})")
            return entry
        self.say(entry, "pulled the remote branch into the worktree")
        return self.update(entry, remote_head=head)

    def blocker(self, entry: WorktreeEntry, tip: str) -> str | None:
        """Return why a merged worktree must stay, or None when it holds nothing the PR lacks."""
        pr = self.prs[entry.pr or 0]
        if tip != pr.head_sha:
            return "the branch has commits the PR lacks"
        if _git("status", "--porcelain", repo=Path(entry.path)):
            return "the worktree has uncommitted changes"
        own = set(_git("rev-list", f"{self.base}..{tip}", repo=self.repo).split())
        stashed_on = {
            line.split()[0]
            for line in _git(
                "stash", "list", "--format=%P", repo=self.repo
            ).splitlines()
        }
        if stashed_on & own:
            return "a stash is based on the branch"
        return None

    def remove_merged(self) -> None:
        for entry in list(filter(self.chosen, self.entries)):
            if not self.merged(entry) or not Path(entry.path).exists():
                continue
            if reason := self.blocker(entry, self.tip(entry)):
                self.say(entry, f"merged, but {reason}; kept")
                continue
            if not self.apply:
                self.say(entry, "merged: would remove the worktree and branch")
                continue
            self.cleanup.append(
                (
                    entry,
                    "merged: removed the worktree and branch",
                    partial(self.remove_worktree_and_branch, entry),
                )
            )

    def delete_branch(self, entry: WorktreeEntry) -> None:
        _git("branch", "-D", entry.branch, repo=self.repo)
        _refs_moved()

    def remove_worktree_and_branch(self, entry: WorktreeEntry) -> None:
        _remove_worktree(self.repo, Path(entry.path))
        self.delete_branch(entry)

    def finish_cleanup(self) -> None:
        """Remove the merged entries main no longer needs, once its rebuild has succeeded, keeping the record of each whose copy is still on main."""
        for entry, message, action in self.cleanup:
            action()
            if not self.copy_on_main(entry):
                self.entries.remove(entry)
            self.say(entry, message)
        self.cleanup = []

    def copy_on_main(self, entry: WorktreeEntry) -> bool:
        """Return whether a main commit ahead of the base main follows has the identity saved when ``entry`` was copied."""
        return any(
            f"{at}\t{subject}" == entry.copied
            for _, at, subject in _main_rows(self.repo, self.main_base)
        )

    def open_entries(self) -> list[WorktreeEntry]:
        """Return the unmerged entries whose branches exist."""
        return [
            e
            for e in self.entries
            if not self.merged(e) and _branch_exists(self.repo, e.branch)
        ]

    def merged(self, entry: WorktreeEntry) -> bool:
        pr = self.prs.get(entry.pr) if entry.pr is not None else None
        return pr is not None and pr.state == "MERGED"

    def forget_gone(self) -> None:
        """Drop entries with no worktree, deleting the branch of a merged one that holds nothing new.

        A merged entry with a branch to delete goes once main is rebuilt, and one with a copy on main stays.
        """
        checked_out = {c.branch: c.path for c in checkouts(self.repo)}
        for entry in list(filter(self.chosen, self.entries)):
            if entry.branch in checked_out:
                self.update(entry, path=str(checked_out[entry.branch]))
                continue
            exists = _branch_exists(self.repo, entry.branch)
            if (
                self.merged(entry)
                and exists
                and self.tip(entry) == self.prs[entry.pr or 0].head_sha
            ):
                message = "merged: worktree is gone; branch deleted"
                if self.apply:
                    self.cleanup.append(
                        (
                            entry,
                            message,
                            partial(self.delete_branch, entry),
                        )
                    )
                    continue
                self.say(entry, message)
            elif self.merged(entry) and self.copy_on_main(entry):
                self.say(
                    entry, "merged: worktree is gone; kept while its copy is on main"
                )
                continue
            else:
                self.say(entry, "worktree is gone; forgotten")
            self.entries.remove(entry)

    def prune(self, doomed: Mapping[str, tuple[str, str]]) -> None:
        """Delete each ref of ``doomed`` in one transaction, or only name them without ``apply``.

        ``doomed`` maps each full ref name to its tip and why it goes. git keeps a ref that moved off its tip.
        """
        if not doomed:
            return
        names = [ref.removeprefix("refs/heads/") for ref in doomed]
        if not self.apply:
            more = ", ..." if len(names) > UNRECORDED_NAMES else ""
            print(
                f"{self.label}would delete {len(names)} landed or stale ref(s):"
                f" {', '.join(names[:UNRECORDED_NAMES])}{more}"
            )
            return
        done = main_sync.run_git(
            self.repo,
            "update-ref",
            "--stdin",
            input="".join(f"delete {ref} {tip}\n" for ref, (tip, _) in doomed.items()),
        )
        _refs_moved()
        for (ref, (_, reason)), name in zip(doomed.items(), names):
            kind = "ref" if name == ref else "branch"
            if done.returncode:
                print(f"{self.label}kept {name}: {done.stderr.strip()}")
            else:
                print(f"{self.label}{name}: {reason}; {kind} deleted")

    def busy_branches(self) -> set[str]:
        """Return the branches a worktree has checked out or is rebasing or bisecting."""
        busy = {
            line.removeprefix("branch refs/heads/")
            for line in _git(
                "worktree", "list", "--porcelain", repo=self.repo
            ).splitlines()
            if line.startswith("branch refs/heads/")
        }
        common = Path(
            _git(
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
                repo=self.repo,
            )
        )
        for gitdir in [common, *(common / "worktrees").glob("*")]:
            for name in (
                "rebase-merge/head-name",
                "rebase-apply/head-name",
                "BISECT_START",
            ):
                with contextlib.suppress(OSError):
                    busy.add(
                        (gitdir / name)
                        .read_text(encoding="utf-8")
                        .strip()
                        .removeprefix("refs/heads/")
                    )
        return busy

    def remote_owns_pr_refs(self) -> bool:
        """Return whether a remote named ``pr`` exists or a fetch refspec writes ``refs/remotes/pr/``."""
        fetches = main_sync.run_git(
            self.repo, "config", "--get-regexp", r"^remote\..*\.(fetch|url)$"
        ).stdout.splitlines()
        return any(
            line.startswith("remote.pr.") or ":refs/remotes/pr/" in line
            for line in fetches
        )

    def prune_landed(self, recorded: Collection[str]) -> None:
        """Delete what no worktree or ``recorded`` branch needs: ``<login>/`` branches with own commits that landed on the base, ``backup/`` branches on it unmoved for ``BACKUP_DAYS``, and the ``refs/remotes/pr/`` refs no remote owns."""
        rows = _git(
            "for-each-ref",
            "--format=%(refname)%09%(objectname)",
            f"refs/heads/{self.login}/",
            "refs/heads/backup/",
            "refs/remotes/pr/",
            repo=self.repo,
        ).splitlines()
        if not rows:
            return
        kept = {*recorded, *self.busy_branches()}
        owned = any(row.startswith("refs/remotes/") for row in rows) and (
            self.remote_owns_pr_refs()
        )
        since = time.time() - BACKUP_DAYS * 86400
        doomed: dict[str, tuple[str, str]] = {}
        login: list[tuple[str, str]] = []
        for ref, tip in (row.split("\t", 1) for row in rows):
            branch = ref.removeprefix("refs/heads/")
            if ref.startswith("refs/remotes/"):
                if not owned:
                    doomed[ref] = (tip, "no remote owns it")
            elif branch in kept:
                continue
            elif not branch.startswith("backup/"):
                login.append((tip, branch))
            elif self.kept_on_error(self.old_backup, branch, branch, since):
                doomed[ref] = (tip, f"older than {BACKUP_DAYS} days and on {self.base}")
        if login:
            tips = {branch: tip for tip, branch in login}
            for branch in self.landed_login(login):
                doomed[f"refs/heads/{branch}"] = (
                    tips[branch],
                    f"landed on {self.base}",
                )
        self.prune(doomed)

    def landed_login(self, login: Sequence[tuple[str, str]]) -> list[str]:
        """Return the branches of ``login``'s ``(tip, branch)`` pairs with own commits whose content landed on the base."""
        base_sha = _git("rev-parse", self.base, repo=self.repo)
        known, missing = _known_landed_tips(self.repo, base_sha)
        _prime_reflogs(self.repo, [f"refs/heads/{branch}" for _, branch in login])
        # shortcut: an expired or disabled reflog keeps a fast-forward-landed branch, upgrade if old landed branches pile up.
        own = [
            (tip, branch)
            for tip, branch in login
            if len(_reflog(self.repo, f"refs/heads/{branch}")) > 1
            or not _contains(self.repo, tip, self.base)
        ]
        known |= {tip for tip, _ in own if _contains(self.repo, tip, self.base)}
        unknown = [(tip, branch) for tip, branch in own if tip not in known | missing]
        found: set[str] = set()
        if unknown:
            check = partial(
                _landed, self.repo, self.base, _squashes(self.repo, self.base)
            )
            names = [branch for _, branch in unknown]
            with ThreadPoolExecutor() as pool:
                hits = pool.map(partial(self.kept_on_error, check), names, names)
            done = list(hits)
            found = {tip for (tip, _), hit in zip(unknown, done) if hit}
            missing |= {tip for (tip, _), hit in zip(unknown, done) if hit is False}
        _save_landed_tips(self.repo, base_sha, known | found, missing)
        return [branch for tip, branch in own if tip in known | found]

    def kept_on_error(
        self, check: Callable[..., bool], branch: str, *args: Any
    ) -> bool | None:
        """Return ``check(*args)``, or say ``branch`` is kept and return None when git fails."""
        try:
            return check(*args)
        except subprocess.CalledProcessError as error:
            print(f"{self.label}kept {branch}: {first_stderr_line(error)}")
            return None

    def old_backup(self, branch: str, since: float) -> bool:
        """Return whether ``branch`` last moved before ``since`` and the base holds it."""
        moved = _git(
            "log", "-g", "-1", "--date=unix", "--format=%gd", branch, repo=self.repo
        )
        return bool(
            moved
            and int(moved[moved.rfind("{") + 1 : -1]) < since
            and _contains(self.repo, branch, self.base)
        )

    def run(self) -> tuple[int, list[WorktreeEntry]]:
        fetch_base(self.repo, self.base.split("/", 1)[0])
        self.refresh_upstream()
        if (stale := stale_main_warning(self.repo, self.main_base)) is not None:
            _print_warning(stale)
        for entry in list(filter(self.chosen, self.entries)):
            if entry.ready and entry.pr is None:
                adopted = self.adopt(entry)
                if self.apply and adopted.reviewed and adopted.pr is not None:
                    pr = pr_states(self.repo, [adopted.pr]).get(adopted.pr)
                    mark_ready_labelled(
                        self.repo, adopted.pr, "agent", pr is None or pr.is_draft
                    )
        self.observe()
        self.landed = self.landed_copies()
        recorded = {e.branch for e in self.entries}
        self.forget_gone()
        if self.selected is None:
            self.prune_landed(recorded)
        self.remove_merged()
        for entry in filter(self.chosen, self.open_entries()):
            if (
                self.skip_reason(entry, f"refs/heads/{entry.branch}") is None
                and self.relation(entry) == "pull"
            ):
                self.pull(entry)
        if self.copy_into_main(fail_stopped=True):
            self.finish_cleanup()
        self.publish()
        return self.status, self.entries

    def landed_copies(self) -> list[str]:
        """Return the identity of each copy whose PR merged and whose squash is on the base main follows."""
        return [
            entry.copied
            for entry in filter(self.chosen, self.entries)
            if entry.copied
            and entry.pr is not None
            and self.merged(entry)
            and _squash_landed(self.repo, self.main_base, entry.pr)
        ]

    def copy_only(self) -> tuple[int, list[WorktreeEntry]]:
        """Copy the recorded worktrees, or only the ready ones when ``ready_only``, into main without touching a remote, a PR or a worktree."""
        if self.copyable():
            self.landed = self.landed_copies()
            self.copy_into_main()
        return self.status, self.entries

    def copyable(self) -> bool:
        """Say whether every recorded worktree can be read, printing and counting each that cannot."""
        try:
            self.observe_prs()
            self.open_entries()
        except subprocess.CalledProcessError as error:
            print(f"{self.label}PR states not read ({first_stderr_line(error)})")
            self.status = 1
        except graphlib.CycleError:
            print(f"{self.label}the recorded worktrees depend on each other")
            self.status = 1
        else:
            for entry in self.entries:
                if entry.pr is not None and entry.pr not in self.prs:
                    self.fail(entry, f"PR #{entry.pr} was not found")
                elif not self.merged(entry) and not _branch_exists(
                    self.repo, entry.branch
                ):
                    self.branch_gone |= not self.restore_branch(entry)
        return self.status == 0

    def restore_branch(self, entry: WorktreeEntry) -> bool:
        """Recreate the gone branch of an entry with an open PR at its copied tip or PR head, else fail naming the recovery step, and return whether the branch is back."""
        pr = self.prs.get(entry.pr) if entry.pr is not None else None
        head = pr.head_sha if pr else ""
        tip = next(
            (
                t
                for t in (entry.copied_tip, head)
                if pr and t and _is_commit(self.repo, t)
            ),
            None,
        )
        forget = (
            f"`llm-prompts contribute sync --tool {self.tool} --forget {entry.branch}`"
        )
        if tip is None:
            if head:
                step = (
                    f"Run `git fetch {self.base.split('/', 1)[0]} {head}`, then rerun"
                )
            else:
                sha = entry.copied_tip or "<sha>"
                step = (
                    f"It has no PR. Recreate it with `git branch {entry.branch} {sha}`"
                )
            self.fail(
                entry, f"the branch is gone. {step}, or drop the entry with {forget}"
            )
            return False
        try:
            _git("branch", entry.branch, tip, repo=self.repo)
        except subprocess.CalledProcessError as error:
            self.fail(
                entry,
                f"the branch is gone and was not recreated at {tip[:12]} "
                f"({first_stderr_line(error)})",
            )
            return False
        finally:
            _refs_moved()
        self.say(
            entry,
            f"the branch was gone, so it was recreated at {tip[:12]}. It has no "
            "worktree, so a later sync may forget the entry",
        )
        return True

    def refresh_upstream(self) -> None:
        """Point ``UPSTREAM`` at the latest release, or at the configured ``ref``, when config lists this repo as a local source or ``UPSTREAM`` is already set."""
        from .setup import _expand, _is_local_path, read_config

        source = next(
            (
                tool
                for tool in read_config().get("tools", [])
                if _is_local_path(str(tool.get("source", "")))
                and _expand(str(tool["source"])).resolve() == self.repo.resolve()
            ),
            None,
        )
        if source is None and self.main_base != main_sync.UPSTREAM:
            return
        _git_network("fetch", "--quiet", "--tags", "--force", repo=self.repo)
        ref = str(source.get("ref", "")) if source else ""
        moved = main_sync.point_upstream(self.repo, ref)
        _refs_moved()
        if moved:
            self.main_base = main_sync.UPSTREAM
        self.track()

    def copy_into_main(self, fail_stopped: bool = False) -> bool:
        """Return whether main is up to date, so merged entries may go. A conflict waiting for its hand resolution counts as a failure when ``fail_stopped``."""
        tips = [
            tip if self.chosen(tip.entry) else tip._replace(skipped="not selected")
            for tip in _tips(
                self.repo,
                self.base,
                [e for e in self.open_entries() if e.ready or not self.ready_only],
            )
        ]
        for tip in filter(lambda tip: self.chosen(tip.entry), tips):
            if tip.skipped is not None:
                self.say(tip.entry, f"skipped: {tip.skipped}")
        usable = [tip for tip in tips if tip.skipped is None]
        recorded = {
            e.copied: e.branch for e in self.entries if e.copied and self.merged(e)
        }
        try:
            self.check_unselected_copies()
            swaps, drops, copies, adds, merged, earlier = _main_changes(
                self.repo,
                self.main_base,
                usable,
                self.landed,
                recorded,
                [
                    e.copied
                    for e in self.entries
                    if e.copied and e.repo == _repo_key(self.repo)
                ],
            )
        except AmbiguousCopy as ambiguous:
            print(f"{self.label}main not updated: {ambiguous}")
            self.status = 1
            return False
        copies |= _held_copies(self.repo, self.base, tips, copies)
        changed = {squash.tip for squash in [*swaps.values(), *adds]}
        drops = {
            *drops,
            *main_sync.empty_merged_copies(
                self.repo,
                self.main_base,
                {
                    e.copied
                    for e in self.entries
                    if e.copied and e.repo == _repo_key(self.repo) and self.chosen(e)
                },
            ),
        }
        result = None
        if self.apply and (
            swaps
            or drops
            or adds
            or merged
            or not _contains(self.repo, self.main_base, "refs/heads/main")
        ):
            result = main_sync.rebuild_local(
                self.repo,
                self.main_base,
                swaps,
                drops,
                copies,
                adds,
                merged,
                {
                    sha
                    for sha, at, subject in _main_rows(self.repo, self.main_base)
                    if f"{at}\t{subject}" in recorded
                },
                earlier,
            )
            _refs_moved()
            if result.mode in ("failed", "stopped"):
                print(f"{self.label}main not updated: {result.detail}")
                if result.mode == "failed" or fail_stopped:
                    self.status = 1
                return False
        for tip in usable:
            if tip.commits[-1] in changed:
                verb = "copied" if self.apply else "would copy"
                self.say(tip.entry, f"{verb} into main")
        if self.apply:
            placed = set(result.copied) if result else set()
            for tip in usable:
                if (
                    tip.entry.copied
                    and tip.commits[-1] in changed
                    and tip.commits[0] not in placed
                ):
                    continue
                self.update(
                    tip.entry,
                    copied=_commit_identity(self.repo, tip.commits[0]),
                    copied_tip=tip.commits[-1],
                )
        return True

    def check_unselected_copies(self) -> None:
        """Raise AmbiguousCopy when an open unselected entry's saved identity matches several main commits.

        Raises:
            AmbiguousCopy: Several main commits have an open unselected entry's saved identity.
        """
        owned = Counter(
            "\t".join(row[1:]) for row in _main_rows(self.repo, self.main_base)
        )
        for entry in self.open_entries():
            if not self.chosen(entry) and entry.copied and owned[entry.copied] > 1:
                raise AmbiguousCopy(
                    f"cannot tell which main commit is {entry.branch}'s copy;"
                    " run sync without --only"
                )

    def publish(self) -> None:
        for entry in filter(self.chosen, self.open_entries()):
            tip = self.tip(entry)
            if entry.ready and self.skip_reason(entry, tip) is None:
                try:
                    self.publish_one(entry, tip)
                except PrBodyCheckError as error:
                    self.fail(entry, str(error))

    def publish_one(self, entry: WorktreeEntry, tip: str) -> None:
        entry, waiting = self.with_refs(entry)
        if entry.pr is None and waiting is not None:
            self.say(entry, f"waiting: {waiting.branch} has no PR yet")
            return
        if entry.pr is None and self.unfilled(entry, self.commits(entry, tip)):
            return
        relation = self.relation(entry)
        pr = self.prs.get(entry.pr) if entry.pr is not None else None
        if relation == "diverged":
            self.say(entry, "diverged from the remote branch; left alone")
            return
        if pr is not None and pr.state != "OPEN":
            self.say(entry, f"PR #{entry.pr} is {pr.state.lower()}; left alone")
            return
        name = self.remote_name(entry)
        block = _review_limit_block(self.repo, name) if entry.pr is None else None
        if block:
            self.fail(entry, f"not opened, {block}")
            return
        kind = "PR ready for review" if self.opens_ready(entry) else "draft PR"
        if entry.pr is None and name not in self.remote_heads:
            action = f"push and open a {kind}"
        elif relation in ("push", "force"):
            action = "push"
        else:
            action = ""
        unreviewed = action and _review_block(self.repo, entry.branch)
        if unreviewed:
            self.fail(entry, f"not pushed, {unreviewed}")
            return
        approved = pr is not None and pr.approved
        behind = (
            bool(action) and not approved and not _contains(self.repo, self.base, tip)
        )
        if not self.apply:
            if action:
                rebase = f"rebase onto {self.base} and " if behind else ""
                self.say(entry, f"would {rebase}{action}")
            return
        remote, forked = self.remote()
        number = entry.pr
        try:
            if behind:
                tip = self.rebase(entry)
                if not tip:
                    return
                if name in self.remote_heads:
                    relation = "force"
            if action and (failure := check_tip(self.repo, tip, self.base)):
                self.fail(entry, f"not pushed, {failure}")
                return
            if action:
                lease = (
                    (f"--force-with-lease={name}:{self.remote_heads[name]}",)
                    if relation == "force"
                    else ()
                )
                _git_network(
                    "push",
                    *lease,
                    remote,
                    f"refs/heads/{entry.branch}:refs/heads/{name}",
                    repo=self.repo,
                )
                entry = self.update(entry, remote_head=tip)
            if number is None:
                head_owner = f"{self.login}:" if forked else ""
                commits = self.commits(entry, tip)
                title = _wanted_title(entry, commits)
                number, adopted = _open_pr(
                    self.repo,
                    self.base,
                    name,
                    head_owner,
                    title,
                    commits,
                    [link.ref for link in entry.depends_on],
                    entry.why,
                )
                entry = self.update(
                    entry,
                    pr=number,
                    pr_state="OPEN",
                    synced_title="" if adopted else title,
                )
                opened = f"PR #{number} ready for review"
                if not self.opens_ready(entry):
                    opened = f"draft PR #{number}"
                self.say(entry, f"pushed, opened {opened}")
                if adopted:
                    pr = pr_states(self.repo, [number]).get(number)
                if self.opens_ready(entry):
                    mark_ready_labelled(
                        self.repo, number, "agent", pr is None or pr.is_draft
                    )
            elif action:
                self.say(entry, "pushed")
            if pr is not None:
                self.settle_body(entry, pr, tip)
        except subprocess.CalledProcessError as error:
            reason = first_stderr_line(error)
            failed = (
                f"pushed {remote}/{name}, but no PR opened ({reason}). Retry with `llm-prompts contribute sync --tool {self.tool} --apply --only {entry.branch}`, or delete the branch with `git push {remote} --delete {name}`"
                if number is None and entry.remote_head == tip
                else f"not pushed ({reason})"
            )
            self.fail(entry, failed)

    def opens_ready(self, entry: WorktreeEntry) -> bool:
        """Return whether ``entry``'s new PR opens ready for review: ``--reviewed`` recorded a clean review of its diff."""
        return entry.reviewed

    def rebase(self, entry: WorktreeEntry) -> str:
        """Rebase ``entry``'s branch onto the base in a scratch worktree, move its worktree there keeping uncommitted edits, and return the new tip, or "" after a step that stopped."""
        step = f"the rebase onto {self.base}"
        with tempfile.TemporaryDirectory(prefix="contribute-rebase-") as scratch:
            work = Path(scratch) / "rebase"
            _git(
                "worktree",
                "add",
                "--quiet",
                "--detach",
                str(work),
                self.tip(entry),
                repo=self.repo,
            )
            try:
                done = subprocess.run(
                    ["git", "-C", str(work), "rebase", "--quiet", self.base],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if done.returncode == 0:
                    step = f"moving {entry.path} to the rebased tip"
                    done = subprocess.run(
                        ["git", "-C", entry.path, "reset", "--quiet", "--keep"]
                        + [_git("rev-parse", "HEAD", repo=work)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
            finally:
                _git("worktree", "remove", "--force", str(work), repo=self.repo)
        _refs_moved()
        if done.returncode == 0:
            return self.tip(entry)
        reason = (done.stderr or done.stdout).strip().splitlines()
        self.fail(
            entry,
            f"not pushed, {step} stopped ({reason[0] if reason else 'no output'})",
        )
        return ""

    def adopt(self, entry: WorktreeEntry) -> WorktreeEntry:
        """Record the open PR already on ``entry``'s branch, if any."""
        number = _open_pr_number(self.repo, self.remote_name(entry))
        if number is None:
            number = _open_pr_number(self.repo, entry.branch)
        if number is None:
            return entry
        return self.update(entry, pr=number, pr_state="OPEN", synced_title="")

    def unfilled(self, entry: WorktreeEntry, commits: Sequence[Commit]) -> bool:
        """Say which required PR sections ``entry``'s PR would leave empty, and return whether any."""
        template = pr_template(self.repo, self.base)
        report = self.check_body(template, pr_body(template, commits, (), entry.why))
        if report.unfilled:
            self.fail(
                entry, f"not opened, {self.empty_message(entry, report.unfilled)}"
            )
        elif report.leftover_comment:
            self.fail(entry, f"not opened, PR body has a {_LEFTOVER_COMMENT}")
        return bool(report.problems)

    def check_body(self, template: str, body: str) -> BodyReport:
        return check_pr_body(_base_reader(self.repo, self.base), template, body)

    def empty_message(self, entry: WorktreeEntry, missing: Sequence[str]) -> str:
        return empty_sections_message(missing, self.tool, entry.branch)

    def settle_body(self, entry: WorktreeEntry, pr: PrState, tip: str) -> None:
        """Refresh a draft PR's title and body, or name a non-draft one whose Depends on lines are out of date."""
        if pr.is_draft:
            self.refresh(entry, pr, tip)
            return
        refs = [link.ref for link in entry.depends_on]
        if _with_depends(pr.body, refs, entry.dropped_refs) != pr.body:
            self.say(
                entry,
                f"PR #{entry.pr} is not a draft; Depends on lines left as they are",
            )

    def refresh(self, entry: WorktreeEntry, pr: PrState, tip: str) -> None:
        retitle = bool(entry.synced_title) and pr.title == entry.synced_title
        commits = self.commits(entry, tip)
        refreshed = refreshed_pr(
            pr.title,
            pr.body,
            commits,
            [link.ref for link in entry.depends_on],
            entry.dropped_refs,
            new_title=_wanted_title(entry, commits) if retitle else None,
            why=entry.why,
        )
        report = self.check_body(
            pr_template(self.repo, self.base), refreshed[1] if refreshed else pr.body
        )
        problem = (
            self.empty_message(entry, report.unfilled)
            if report.unfilled
            else f"it has a {_LEFTOVER_COMMENT}"
        )
        if report.problems:
            self.fail(entry, f"PR #{entry.pr} body left as it is, {problem}")
            return
        if refreshed is not None:
            edit_pr(self.repo, int(entry.pr or 0), *refreshed)
            self.say(entry, f"updated PR #{entry.pr} title and What")
            if retitle:
                entry = self.update(entry, synced_title=refreshed[0])
        self.update(entry, dropped_refs=())


def _branch_exists(repo: Path, branch: str) -> bool:
    return branch in _heads(repo)


def _remove_worktree(repo: Path, path: Path) -> None:
    """Remove the worktree at ``path`` through Herdr when it has a workspace there, else through git."""
    if shutil.which("herdr"):
        listing = subprocess.run(
            ["herdr", "worktree", "list", "--cwd", str(repo)],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            found = json.loads(listing.stdout)["result"]["worktrees"]
        except (ValueError, KeyError):
            found = []
        workspace = next(
            (w.get("open_workspace_id") for w in found if Path(w["path"]) == path), None
        )
        if (
            workspace
            and subprocess.run(
                ["herdr", "worktree", "remove", "--workspace", workspace],
                capture_output=True,
                check=False,
            ).returncode
            == 0
        ):
            return
    _git("worktree", "remove", str(path), repo=repo)


def _with_ref(link: Link, dependency: WorktreeEntry | None) -> Link:
    """Return ``link`` with the ``owner/repo#N`` of its dependency's PR once there is one; a ref never changes."""
    if link.ref or dependency is None or dependency.pr is None:
        return link
    owner, name = github_api.base_repo(Path(dependency.repo))
    return link._replace(ref=f"{owner}/{name}#{dependency.pr}")


def _cached_refs(entries: Sequence[WorktreeEntry]) -> list[WorktreeEntry]:
    """Return ``entries`` with every link's ref filled in where its dependency has a PR."""
    return [
        e._replace(
            depends_on=tuple(
                _with_ref(link, _find(entries, link.repo, link.branch))
                for link in e.depends_on
            )
        )
        for e in entries
    ]


def _sync_repo(
    repo: Path,
    entries: list[WorktreeEntry],
    apply: bool,
    login: str,
    others: Sequence[WorktreeEntry] = (),
    tool: str = "NAME",
    selected: str | None = None,
) -> tuple[int, list[WorktreeEntry]]:
    """Sync one repo's recorded worktrees, or only the ``selected`` branch, and return the status and the updated entries."""
    return _RepoSync(repo, entries, apply, login, others, tool, selected=selected).run()


def copy_recorded(
    repo: Path, entries: list[WorktreeEntry], others: Sequence[WorktreeEntry], tool: str
) -> tuple[int, list[WorktreeEntry], bool]:
    """Copy one repo's ready worktrees into its local main and return the status, the updated entries and whether a recorded branch is gone.

    Every line it prints starts with ``[tool]``. A conflict waiting for its hand resolution leaves main as it is and the status 0.
    """
    sync = _RepoSync(
        repo, entries, True, "", others, tool, label=f"[{tool}] ", ready_only=True
    )
    status, updated = sync.copy_only()
    return status, updated, sync.branch_gone


def rescan_record(repo: Path, entries: list[WorktreeEntry], login: str) -> list[str]:
    """Record each open PR of mine whose branch is checked out in a worktree; return what was added."""
    key = _repo_key(repo)
    open_by_branch = {
        item["headRefName"]: item
        for item in _pr_list(repo, "open", "number,headRefName,headRefOid,body")
    }
    lines: list[str] = []
    for checkout in checkouts(repo):
        item = open_by_branch.get(
            contribute_branch(login, checkout.branch)
        ) or open_by_branch.get(checkout.branch)
        if item is None:
            continue
        found = WorktreeEntry(
            key,
            checkout.branch,
            str(checkout.path),
            item["number"],
            "OPEN",
            item["headRefOid"],
            why=_sections(item["body"] or "").get("Why", ""),
        )
        old = next(
            (e for e in entries if (e.repo, e.branch) == (key, checkout.branch)), None
        )
        if old is None:
            entries.append(found)
        else:
            entries[entries.index(old)] = old._replace(
                path=found.path,
                pr=found.pr,
                pr_state=found.pr_state,
                remote_head=old.remote_head or found.remote_head,
            )
        lines.append(f"{checkout.branch}: recorded with PR #{item['number']}")
    return lines


class YappyLimits(NamedTuple):
    """The slightly-yappy line limit and the lockfiles it leaves out."""

    lines: int
    lockfiles: frozenset[str]


def yappy_limits(repo: Path, base: str) -> YappyLimits:
    """Read the slightly-yappy limits from the PR body limits committed on ``base``."""
    try:
        limits = json.loads(_git_cached(repo, "show", f"{base}:{_PR_LIMITS_PATH}"))
    except subprocess.CalledProcessError as error:
        raise _missing_on_base(_PR_LIMITS_PATH) from error
    return YappyLimits(limits["yappyTiers"][0]["lines"], frozenset(limits["lockfiles"]))


def _count_numstat(numstat: str, lockfiles: Collection[str]) -> tuple[int, bool]:
    """Return the lines a numstat changes outside ``lockfiles``, and whether it has a binary file."""
    total, binary = 0, False
    for row in numstat.splitlines():
        added, deleted, path = row.split("\t", 2)
        if added == "-":
            binary = True
        elif path.rsplit("/", 1)[-1] not in lockfiles:
            total += int(added) + int(deleted)
    return total, binary


def _diff_lines(repo: Path, floor: str, ref: str) -> tuple[int, bool]:
    """Count the lines ``ref`` changes on ``floor`` outside lockfiles, and say whether it has a binary file."""
    return _count_numstat(
        _git("diff", "--numstat", "--no-renames", f"{floor}...{ref}", repo=repo),
        yappy_limits(repo, floor).lockfiles,
    )


def _commit_shas(repo: Path, floor: str, ref: str) -> list[str]:
    """Return the commits ``ref`` has on ``floor``, oldest first."""
    snapshot = _snapshot(repo, floor)
    if snapshot and (known := snapshot.shas(floor, ref)) is not None:
        return known
    return _git_cached(repo, "rev-list", "--reverse", f"{floor}..{ref}").splitlines()


def _commit_identity(repo: Path, sha: str) -> str:
    known = _ask(repo, lambda snapshot: snapshot.identity(sha))
    return _logged_identity(repo, sha) if known is None else known


@cache
def _logged_identity(repo: Path, sha: str) -> str:
    """Return the author time and subject of ``sha``, which never change."""
    return _git(
        "log", "--no-show-signature", "-1", "--format=%at%x09%s", sha, repo=repo
    )


def _on_main_only(repo: Path, base: str, entry: WorktreeEntry, sha: str) -> bool:
    """Return whether ``sha`` is on local main but not on ``base`` and is not the entry's own copy."""
    return (
        _contains(repo, sha, "main")
        and not _contains(repo, sha, base)
        and _commit_identity(repo, sha) != entry.copied
    )


def _held_branch(
    repo: Path,
    base: str,
    entry: WorktreeEntry,
    commits: Sequence[str],
    entries: Sequence[WorktreeEntry],
) -> str | None:
    """Return a branch whose first commit, in any version, is among ``commits``.

    A branch sharing its first commit with another holds it only when it has more commits.
    """
    identities = [_commit_identity(repo, sha) for sha in commits]
    for other in entries:
        if other.branch == entry.branch or not _branch_exists(repo, other.branch):
            continue
        theirs = _commit_shas(repo, base, f"refs/heads/{other.branch}")
        first = _commit_identity(repo, theirs[0]) if theirs else None
        if first in identities and (
            first != identities[0] or len(theirs) < len(commits)
        ):
            return other.branch
    return None


def _skip_reason(
    repo: Path,
    base: str,
    entry: WorktreeEntry,
    ref: str,
    entries: Sequence[WorktreeEntry],
) -> str | None:
    """Return why ``ref`` is not copied or pushed, or None when it has commits of its own on its floor."""
    commits = _commit_shas(repo, base, ref)
    if not commits:
        return "no commits"
    local_main = [sha for sha in commits if _on_main_only(repo, base, entry, sha)]
    if held := _held_branch(repo, base, entry, commits, entries):
        return f"holds commits of {held}"
    return "holds local main commits" if local_main else None


def _list_line(
    repo: Path, base: str, entry: WorktreeEntry, entries: Sequence[WorktreeEntry]
) -> str:
    floor, ref = base, f"refs/heads/{entry.branch}"
    pr = f"PR #{entry.pr} ({entry.pr_state or 'unknown'})" if entry.pr else "no PR"
    if not _branch_exists(repo, entry.branch):
        detail = "skipped: branch is gone"
    elif (reason := _skip_reason(repo, base, entry, ref, entries)) is not None:
        detail = f"skipped: {reason}"
    else:
        count = len(_commit_shas(repo, floor, ref))
        lines = _diff_lines(repo, floor, ref)[0]
        detail = f"{count} commits, " if count > 1 else ""
        detail += f"{lines} lines"
        if lines > (limit := yappy_limits(repo, base).lines):
            detail += f" (over the {limit}-line guideline)"
    return f"{entry.branch}  {'ready' if entry.ready else 'local only'}  {pr}  {detail}"


def list_targets(targets: Sequence[Target]) -> int:
    """Print every recorded worktree from the record and local git, with no network calls."""
    path = worktrees.record_path()
    try:
        with worktrees.locked(path):
            entries = worktrees.load_entries(path)
    except (worktrees.LockHeld, worktrees.CorruptRecord) as error:
        print(error)
        return 1
    _refs_moved()
    status = 0
    for name, repo, _ in targets:
        key = _repo_key(repo)
        if len(targets) > 1:
            print(f"[{name}]")
        base = base_ref(repo)
        mine = [e for e in entries if e.repo == key]
        _track(repo, mine, (base,))
        unmerged = [e for e in mine if e.pr_state != "MERGED"]
        try:
            for entry in mine:
                print(_list_line(repo, base, entry, unmerged))
        except PrBodyCheckError as error:
            print(f"{name}: {error}")
            status = 1
    return status


def _sync_locked(
    targets: Sequence[Target],
    login: str,
    options: SyncOptions,
    tools: Sequence[Target],
) -> int:
    path = worktrees.record_path()
    try:
        entries = worktrees.load_entries(path)
    except worktrees.CorruptRecord as error:
        print(error)
        if not options.rescan:
            return 1
        entries = []
    editing = options.edits_record
    status = 0
    if options.only:
        targets = [t for t in targets if _find(entries, _repo_key(t[1]), options.only)]
        if len(targets) != 1:
            print(
                f"{options.only}: recorded in several tools; name the tool with --tool"
                if targets
                else f"{options.only}: not recorded"
            )
            return 1
    if not (editing or options.rescan):
        targets = _dependencies_first(targets, entries)
    for tool, repo, _ in targets:
        key = _repo_key(repo)
        if options.rescan:
            for line in rescan_record(repo, entries, login):
                print(line)
            continue
        if editing:
            try:
                print(edit_record(tool, repo, entries, options, tools))
            except LookupError as error:
                print(error)
                status = 1
            continue
        entries = _cached_refs(entries)
        mine = [e for e in entries if e.repo == key]
        others = [e for e in entries if e.repo != key]
        repo_status, updated = _sync_repo(
            repo, mine, options.apply, login, others, tool, options.only
        )
        status = max(status, repo_status)
        entries = [e for e in entries if e.repo != key] + updated
    if editing or options.rescan or options.apply:
        worktrees.save_entries(path, entries)
    return status


def sync_targets(
    targets: Sequence[Target],
    login: str,
    options: SyncOptions,
    tools: Sequence[Target] = (),
) -> int:
    """Edit the record or sync each target's recorded worktrees; return the highest status.

    ``tools`` are the tools a link may name, ``targets`` when empty.
    """
    _refs_moved()
    try:
        with worktrees.locked(worktrees.record_path()):
            return _sync_locked(targets, login, options, tools or targets)
    except worktrees.LockHeld as error:
        print(error)
        return 1
