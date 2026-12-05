"""Retry git and gh calls that fail on a transient network error."""

from __future__ import annotations

import os
import re
import subprocess
import time
from collections.abc import Callable
from typing import Any

TRANSIENT_FAILURE = re.compile(
    r"could not resolve host|failed to connect|couldn't connect|connection reset|connection refused"
    r"|connection timed out|operation timed out|early eof|rpc failed|tls handshake"
    r"|(?:returned error|HTTP):? 50[234]\b",
    re.IGNORECASE,
)
NETWORK_ATTEMPTS = 3
PR_CREATE_ATTEMPTS = 5
UNINDEXED_HEAD = re.compile(r"(?i)head sha can't be blank|no commits between")
RETRY_DELAY_SECONDS = 1.0


def stderr_text(error: subprocess.CalledProcessError) -> str:
    """Return a failed call's stderr as text, whether captured as str or bytes."""
    stderr = error.stderr or ""
    return stderr.decode(errors="replace") if isinstance(stderr, bytes) else stderr


def with_retries[T](
    call: Callable[[], T],
    *,
    attempts: int = NETWORK_ATTEMPTS,
    also: re.Pattern[str] | None = None,
) -> T:
    """Run a network call and return its result, retrying timeouts, transient failures and failures ``also`` matches with backoff."""
    for attempt in range(1, attempts):
        try:
            return call()
        except subprocess.TimeoutExpired:
            pass
        except subprocess.CalledProcessError as error:
            stderr = stderr_text(error)
            if not (TRANSIENT_FAILURE.search(stderr) or also and also.search(stderr)):
                raise
        time.sleep(RETRY_DELAY_SECONDS * attempt)
    return call()


def with_pr_create_retries(create: Callable[[], str]) -> str:
    """Run a PR create and return its result, also retrying while GitHub has not yet indexed the pushed head."""
    return with_retries(create, attempts=PR_CREATE_ATTEMPTS, also=UNINDEXED_HEAD)


def run_with_retries(
    argv: list[str],
    *,
    check: bool = False,
    attempts: int = NETWORK_ATTEMPTS,
    **kwargs: Any,
) -> subprocess.CompletedProcess[str]:
    """Run a network command like ``subprocess.run``, retrying transient failures with backoff.

    The command never waits on a terminal credential prompt: git gets ``GIT_TERMINAL_PROMPT=0``, and stdin is
    ``/dev/null`` unless ``input`` is given.
    """
    kwargs["env"] = {**(kwargs.get("env") or os.environ), "GIT_TERMINAL_PROMPT": "0"}
    if kwargs.get("input") is None:
        kwargs.setdefault("stdin", subprocess.DEVNULL)

    def call() -> subprocess.CompletedProcess[str]:
        return subprocess.run(argv, check=True, **kwargs)

    try:
        return with_retries(call, attempts=attempts)
    except subprocess.CalledProcessError as error:
        if check:
            raise
        return subprocess.CompletedProcess(
            argv, error.returncode, error.stdout, error.stderr
        )
