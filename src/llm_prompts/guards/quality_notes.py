"""Cline-hooks plugin that notes code-quality findings in a file the agent just edited."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from cline_hooks.core.plugin import HookResult, HooksPlugin
from cline_hooks.core.vocabulary import CanonicalHook, CanonicalTool

from .gate import guards_active
from .quality_eslint import eslint_findings
from .quality_limits import limit_findings
from .quality_ruff import ruff_findings

if TYPE_CHECKING:
    import logging

MAX_NOTE_LINES = 10
_EDIT_TOOLS = (CanonicalTool.EDIT, CanonicalTool.WRITE)


def quality_notes(path: str | Path) -> list[str]:
    """Return the findings in ``path``, capped at ``MAX_NOTE_LINES`` plus a count of the rest."""
    parent = Path(path).parent
    if not parent.is_dir():
        return []
    findings = [
        line
        for check in (ruff_findings, eslint_findings, limit_findings)
        for line in check(parent, path)
    ]
    rest = len(findings) - MAX_NOTE_LINES
    return [*findings[:MAX_NOTE_LINES], *([f"{rest} more"] if rest > 0 else [])]


class QualityNotes(HooksPlugin):
    """Adds a note, never a block, when a file the agent edited fails the code-quality checks."""

    def on_hook(
        self, hook_name: str, *, logger: logging.Logger, **kwargs: object
    ) -> HookResult | None:
        """Check the edited file after an edit or write tool call succeeds."""
        parameters = cast("dict[str, str]", kwargs.get("parameters") or {})
        path = parameters.get("path") or parameters.get("file_path")
        if (
            hook_name != CanonicalHook.POST_TOOL_USE
            or kwargs.get("tool_name") not in _EDIT_TOOLS
            or not kwargs.get("success")
            or not path
            or not guards_active()
        ):
            return None
        notes = quality_notes(path)
        return HookResult(notes=notes) if notes else None
