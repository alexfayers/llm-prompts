"""Conditional GitHub REST requests through the gh CLI."""

from __future__ import annotations

import argparse
import json
import re
import time
from collections.abc import Mapping
from typing import Any, NamedTuple

from ...git.network import run_with_retries
from ..core.source import WatchError

PAGE = "?per_page=100"
GH_DEFAULT_REPO = "{owner}/{repo}"
BOOLEAN = ["true", "false"]


def now() -> str:
    """Return the current UTC time in GitHub's timestamp format."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def parse_target(text: str, kind: str = "PR", path: str = "pull") -> tuple[str, int]:
    """Parse a number, owner/repo#number or a URL whose number follows /path/."""
    match = re.fullmatch(
        rf"(?:https://github\.com/)?(?:([\w.-]+/[\w.-]+)(?:#|/{path}/))?(\d+)", text
    )
    if not match:
        raise argparse.ArgumentTypeError(f"invalid {kind} target '{text}'")
    return match.group(1) or GH_DEFAULT_REPO, int(match.group(2))


def resolve_bare(
    targets: list[tuple[str, int]], repos: list[str]
) -> list[tuple[str, int]]:
    """Put bare-number targets in the only --repo, refusing them with several."""
    if len(repos) > 1 and any(repo == GH_DEFAULT_REPO for repo, _ in targets):
        raise SystemExit("watch: with several --repo, give owner/repo#N.")
    bare = repos[0] if len(repos) == 1 else GH_DEFAULT_REPO
    return [(bare if repo == GH_DEFAULT_REPO else repo, n) for repo, n in targets]


class Response(NamedTuple):
    """A response's status code, lowercase header names and body."""

    code: int
    headers: dict[str, str]
    body: str


def conditional_get(path: str, etag: str | None) -> Response:
    """GET path, asking for a 304 when etag still matches."""
    conditional = ["-H", f"If-None-Match: {etag}"] if etag else []
    try:
        result = run_with_retries(
            ["gh", "api", "-i", path, *conditional], capture_output=True, text=True
        )
    except OSError:
        raise WatchError("gh is not installed.") from None
    head, _, body = result.stdout.partition("\n\n")
    status_line, *header_lines = head.splitlines() or [""]
    status = re.match(r"HTTP/\S+ (\d+)", status_line)
    headers = {
        name.lower(): value.strip()
        for name, _, value in (line.partition(":") for line in header_lines)
    }
    return Response(int(status[1]) if status else 0, headers, body)


class CachedRest:
    """Conditional GETs whose ETags, bodies and next-page links a watch stores between runs."""

    def __init__(self) -> None:
        """Start with an empty cache."""
        self._cache: dict[str, tuple[str, Any, str | None]] = {}
        self._used: set[str] = set()
        self._missing: set[str] = set()

    def describe(self) -> str:
        """Return the short label printed with the result."""
        raise NotImplementedError

    def load_state(self, state: Mapping[str, Any]) -> None:
        """Restore the cached responses a previous run stored."""
        self._cache = {
            path: (etag, data, link) for path, (etag, data, link) in state.items()
        }

    def dump_state(self) -> dict[str, Any]:
        """Return the cached responses this run used."""
        return {path: self._cache[path] for path in self._used if path in self._cache}

    def _get(self, path: str, optional: bool = False) -> tuple[Any, str | None]:
        self._used.add(path)
        if path in self._missing:
            return None, None
        cached = self._cache.get(path)
        response = conditional_get(path, cached[0] if cached else None)
        if response.code == 304 and cached:
            return cached[1], cached[2]
        if response.code == 404 and optional:
            self._missing.add(path)
            return None, None
        if response.code != 200:
            raise WatchError(f"GitHub request failed for {self.describe()}.")
        data = json.loads(response.body)
        link = re.search(r'<([^>]+)>;\s*rel="next"', response.headers.get("link", ""))
        following = link[1] if link else None
        self._cache[path] = (response.headers["etag"], data, following)
        return data, following

    def _get_all(self, path: str, key: str | None = None) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        next_path: str | None = path
        while next_path:
            data, next_path = self._get(next_path)
            items += data[key] if key else data
        return items

    def _cached_all(self, path: str) -> list[dict[str, Any]] | None:
        """Every cached page from path on, or None where one is not cached."""
        items: list[dict[str, Any]] = []
        next_path: str | None = path
        while next_path:
            if next_path not in self._cache:
                return None
            self._used.add(next_path)
            _, data, next_path = self._cache[next_path]
            items += data
        return items

    def _comments(self, path: str, count: int) -> list[dict[str, Any]]:
        """The comments at path, requested only when count differs from the cached list."""
        if not count:
            return []
        # shortcut: a deleted comment and a new one in one poll gap go unseen, compare ids if that matters.
        cached = self._cached_all(path)
        return (
            cached
            if cached is not None and len(cached) == count
            else self._get_all(path)
        )
