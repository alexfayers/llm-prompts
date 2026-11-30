"""Where the mcp-memory background service keeps its unit file and databases."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import NamedTuple

from llm_prompts import tool_paths

SYSTEMD_UNIT = Path("/etc/systemd/system/mcp-memory.service")
DATABASE_NAME = "memory.db"


class Services(NamedTuple):
    """The mcp-memory service files, newest layout first."""

    memory_unit: Path
    memory_databases: tuple[Path, ...]


def services() -> Services:
    """Return the mcp-memory unit (systemd, or the macOS launch agent) and its database paths."""
    unit = (
        Path.home() / "Library" / "LaunchAgents" / "com.mcp-memory.plist"
        if sys.platform == "darwin"
        else SYSTEMD_UNIT
    )
    legacy = Path.home() / ".local" / "share" / "mcp-memory" / DATABASE_NAME
    return Services(
        unit, (tool_paths.tool_dir("mcp-memory", "data") / DATABASE_NAME, legacy)
    )
