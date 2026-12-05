"""Test-run receipts bound to a fingerprint of a repo's working tree."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import subprocess
import uuid
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

from .. import home
from ..jsonfile import write_json_atomic

PROBE_TIMEOUT_SECONDS = 5
REVIEWED = "\0reviewed"
REVIEW_SCOPED = "\0review scoped"
REVIEW_RECEIPTS = {"scope": REVIEW_SCOPED, "clean": REVIEWED}
_REVIEWS_KEPT = 64


def _git(toplevel: Path, *args: str) -> str | None:
    """Return the output of a git command in `toplevel`, or None when it fails."""
    ran = subprocess.run(
        ["git", "-C", str(toplevel), *args], capture_output=True, check=False
    )
    return os.fsdecode(ran.stdout) if ran.returncode == 0 else None


def _tool_version(tool: str, toplevel: Path) -> bytes | None:
    """Return the output of `<tool> --version` run in the repo, or None where it fails or takes over the probe timeout."""
    try:
        ran = subprocess.run(
            [tool, "--version"],
            capture_output=True,
            check=False,
            cwd=toplevel,
            timeout=PROBE_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return ran.stdout + ran.stderr if ran.returncode == 0 else None


def tree_fingerprint(toplevel: Path, tools: Iterable[str] = ()) -> str:
    """Hash the path, kind, executable bit and content of every tracked and untracked file that is not ignored, and the version of each tool.

    A submodule counts by the commit its checkout is on. A failed git call or tool
    version probe gives a random hash, so no receipt ever matches it.
    """
    staged = _git(toplevel, "ls-files", "-z", "--stage")
    others = _git(toplevel, "ls-files", "-z", "--others", "--exclude-standard")
    if staged is None or others is None:
        return uuid.uuid4().hex
    names = {name for name in others.split("\0") if name}
    submodules = set()
    for line in filter(None, staged.split("\0")):
        meta, name = line.split("\t", 1)
        names.add(name)
        if meta.startswith("160000"):
            submodules.add(name)
    digest = hashlib.sha256()
    for tool in sorted(set(tools)):
        version = _tool_version(tool, toplevel)
        if version is None:
            return uuid.uuid4().hex
        digest.update(b"tool\0" + tool.encode() + b"\0" + version + b"\0")
    for name in sorted(names):
        path = toplevel / name
        if name in submodules:
            head = _git(path, "rev-parse", "HEAD")
            if head is None:
                return uuid.uuid4().hex
            content = b"commit\0" + head.encode()
        elif path.is_symlink():
            content = b"link\0" + os.fsencode(os.readlink(path))
        elif path.is_file():
            executable = b"x" if os.access(path, os.X_OK) else b"-"
            content = b"file" + executable + b"\0" + path.read_bytes()
        else:
            continue
        digest.update(os.fsencode(name) + b"\0" + hashlib.sha256(content).digest())
    return digest.hexdigest()


def review_key(toplevel: Path, rev: str = "HEAD") -> str:
    """Return the stable patch-id of the diff from the merge-base of `origin/HEAD` and the revision to it, "" for an empty diff, or a random value where git fails."""
    base = _git(toplevel, "merge-base", "origin/HEAD", rev)
    diff = base and subprocess.run(
        ["git", "-C", str(toplevel), "diff", base.strip(), rev],
        capture_output=True,
        check=False,
    )
    if not diff or diff.returncode:
        return uuid.uuid4().hex
    if not diff.stdout:
        return ""
    patch = subprocess.run(
        ["git", "-C", str(toplevel), "patch-id", "--stable"],
        input=diff.stdout,
        capture_output=True,
        check=False,
    )
    ids = os.fsdecode(patch.stdout).split()
    return ids[0] if patch.returncode == 0 and ids else uuid.uuid4().hex


def review_store(toplevel: Path) -> Path:
    """Return the git common dir of the repo, which keys its reviews so its worktrees share them."""
    common = _git(toplevel, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(common.strip()) if common else toplevel


def _add_id(key: str, old: str | None) -> str:
    """Return the stored list of review keys with ``key`` added last, keeping the latest ones."""
    ids = [id_ for id_ in json.loads(old or "[]") if id_ != key]
    return json.dumps([*ids, key][-_REVIEWS_KEPT:])


def add_review(
    toplevel: Path, key: str, commands: Iterable[str] = REVIEW_RECEIPTS.values()
) -> None:
    """Store the review key under each command for the repo and its worktrees."""
    for command in commands:
        ReceiptStore().update(review_store(toplevel), command, partial(_add_id, key))


def record_review(directory: Path, command: str) -> None:
    """Store the review key of the repo holding the directory under the command."""
    toplevel = _git(directory, "rev-parse", "--show-toplevel")
    if toplevel:
        top = Path(toplevel.strip())
        add_review(top, review_key(top), [command])


def reviewed(toplevel: Path, rev: str = "HEAD") -> bool:
    """Report whether the revision's diff against `origin/HEAD` is empty or has both a scope and a clean review receipt.

    shortcut: a repo without `origin/HEAD` counts as reviewed, upgrade when such a repo pushes PRs unreviewed.
    """
    if _git(toplevel, "rev-parse", "--verify", "-q", "origin/HEAD") is None:
        return True
    key = review_key(toplevel, rev)
    store, receipts = review_store(toplevel), ReceiptStore()
    return not key or all(
        key in json.loads(receipts.stored(store, command) or "[]")
        for command in REVIEW_RECEIPTS.values()
    )


def review_block(action: str) -> str:
    """Return the block for an action on a diff without a clean review."""
    return f"MUST run the pr-review skill on the current diff before {action}. It needs both receipts: filter_findings.py --scope, then filter_findings.py printing []. A change to the diff voids them. A receipt from a call that runs alongside this one does not count yet: run {action} in a later call. Ask the user if the loop stopped without CLEAN."


def _key(toplevel: Path, command: str) -> str:
    """Return the receipt key of a repo, or of one command run in it."""
    return f"{toplevel}\0{command}" if command else str(toplevel)


class ReceiptStore:
    """Remembers the tree fingerprint at each repo's last passing test run."""

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or home.data_dir("receipts.json")

    def _read(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        try:
            receipts: dict[str, str] = json.loads(
                self._path.read_text(encoding="utf-8")
            )
        except json.JSONDecodeError:
            return {}
        return receipts

    def record(self, toplevel: Path, fingerprint: str, command: str = "") -> None:
        """Store the fingerprint of a passing test run in the repo, or of its run of the command."""
        self.update(toplevel, command, lambda _: fingerprint)

    def update(
        self, toplevel: Path, command: str, change: Callable[[str | None], str]
    ) -> str | None:
        """Replace the value stored for the repo, or for the command run in it, with ``change`` of it, holding a lock so parallel sessions keep each other's values, and return the old value."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.with_name(f"{self._path.name}.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            receipts = self._read()
            old = receipts.get(_key(toplevel, command))
            write_json_atomic(
                self._path, {**receipts, _key(toplevel, command): change(old)}
            )
            return old

    def stored(self, toplevel: Path, command: str = "") -> str | None:
        """Return the value stored for the repo, or for the command run in it, or None."""
        return self._read().get(_key(toplevel, command))

    def fresh(self, toplevel: Path, fingerprint: str, command: str = "") -> bool:
        """Report whether the last passing test run in the repo, or of the command, saw this fingerprint."""
        return self.stored(toplevel, command) == fingerprint
