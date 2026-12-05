"""Mark the skill directories llm-prompts installs, and remove the marked ones it no longer installs."""

import shutil
from collections.abc import Callable
from pathlib import Path

from ..common.console import log

MARKER = ".llm-prompts"
OWN_FILES = ("SKILL.md", MARKER)
# shortcut: installs before MARKER left these unmarked, drop them once no install predates it.
LEGACY_SKILLS = frozenset(
    {
        "git-tidy",
        "llm-prompts-contribute",
        "llm-prompts-edit",
        "llm-prompts-report-issue",
        "llm-prompts-request",
    }
)


def claim(dest: Path, managed: set[str]) -> None:
    """Mark ``dest`` as a skill directory llm-prompts installed, and add it to ``managed``.

    The marker holds the directory name, so a copy under another name is not claimed.
    """
    marker = dest / MARKER
    if not marker.is_file() or marker.read_text(encoding="utf-8") != dest.name:
        marker.write_text(dest.name, encoding="utf-8")
    managed.add(dest.name)


def prune(
    skills_dir: Path,
    managed: set[str],
    record_change: Callable[[str, str, str], None],
    enabled: bool,
) -> None:
    """Remove each skill directory in ``skills_dir`` llm-prompts installed but no longer manages.

    Args:
        skills_dir: Directory holding the installed skills.
        managed: Names of the skills installed this run.
        record_change: Records a removal for the end-of-run summary.
        enabled: Whether this run may remove files.
    """
    if not enabled or not skills_dir.is_dir():
        return
    for entry in sorted(skills_dir.iterdir()):
        if entry.name in managed or entry.is_symlink() or not entry.is_dir():
            continue
        marker = entry / MARKER
        owned = marker.is_file() and marker.read_text(encoding="utf-8") == entry.name
        if owned or entry.name in LEGACY_SKILLS:
            shutil.rmtree(entry)
            log("debug", f"Removed stale directory: {entry.name}")
            record_change("Removed", "stale files", entry.name)
