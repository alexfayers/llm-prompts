"""Retry cells whose agent dies at startup, and space out agent launches."""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass

from llm_prompts.benchmark.runner import process
from llm_prompts.benchmark.types import Trace

MAX_RETRIES = 3
BACKOFF_S = (30.0, 60.0)
STAGGER_S = 3.0
STARTUP_ERROR = "startup error: "


def is_startup_error(error: str | None) -> bool:
    """Return whether a row error is a transient startup error, also when it is carried by a follow-up."""
    return error is not None and STARTUP_ERROR in error


def is_transient(trace: Trace) -> bool:
    """Return whether the agent exited before any model output or tool call."""
    return bool(trace.exit_code and not trace.tokens.total and not trace.tool_calls)


def backoff() -> float:
    """Return a random wait in seconds before the next attempt."""
    return random.uniform(*BACKOFF_S)


def _sum(total: float | None, cost: float | None) -> float | None:
    """Return ``total`` plus ``cost``, or None while neither is known."""
    return cost if total is None else total + (cost or 0.0)


@dataclass(frozen=True)
class Retries:
    """The attempts of a cell that failed at startup before its last one."""

    count: int = 0
    cost_usd: float | None = None
    user_cost_usd: float | None = None

    @property
    def exhausted(self) -> bool:
        """Return whether the cell has no retries left."""
        return self.count >= MAX_RETRIES

    def after(self, failed: Trace | None) -> Retries:
        """Return these retries plus one for the ``failed`` attempt and its cost, with its user model part only when that cost is known."""
        cost = failed.cost_usd if failed else None
        user = failed.user_cost_usd if failed and cost is not None else None
        return Retries(
            self.count + 1, _sum(self.cost_usd, cost), _sum(self.user_cost_usd, user)
        )


NO_RETRIES = Retries()


class Stagger:
    """Spaces agent launches at least ``gap_s`` apart across threads."""

    def __init__(self, gap_s: float) -> None:
        self._gap_s = gap_s
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        """Wait for this launch's turn."""
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self._gap_s
        if start > now:
            process.pause(start - now)
