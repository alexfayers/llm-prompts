"""Reads the AFK state files that pi sessions write in ``pi-context/afk`` of the pi agent directory."""

from __future__ import annotations

import math
import os
from pathlib import Path


def afk_limit(limit: int, factor: float) -> int:
    """Return ``limit`` scaled by ``factor`` and rounded down, at least 1."""
    return max(1, math.floor(limit * factor))


def afk_factor() -> float:
    """Return the ``[afk] limit_factor`` setting, or 1 where it is not a positive number."""
    from ..config.settings import configured

    factor = configured("afk.limit_factor")
    valid = isinstance(factor, (int, float)) and not isinstance(factor, bool)
    return factor if valid and factor > 0 else 1


def process_start(pid: int) -> int | None:
    """Return the start time of process ``pid`` in clock ticks, or None where /proc has none."""
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _live(file: Path) -> bool:
    """Return whether ``file`` names a live process, deleting it when the process is dead or the file is invalid."""
    try:
        pid, *start = (int(word) for word in file.read_text().split())
        live = pid > 0 and len(start) <= 1 and all(tick > 0 for tick in start)
        if live:
            try:
                os.kill(pid, 0)
            except PermissionError:
                pass
            live = not start or process_start(pid) in (None, start[0])
    except (OSError, ValueError):
        live = False
    if not live:
        file.unlink(missing_ok=True)
    return live


def afk_active(agent_dir: Path) -> bool:
    """Return whether a live pi session has an AFK state file under ``agent_dir``."""
    files = (agent_dir / "pi-context" / "afk").glob("*.pid")
    return max(map(_live, files), default=False)
