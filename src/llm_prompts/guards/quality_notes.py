"""Cline-hooks plugin that notes code-quality findings in a file the agent just edited."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, cast

from cline_hooks.core.plugin import HookResult, HooksPlugin
from cline_hooks.core.vocabulary import CanonicalHook, CanonicalTool

from .gate import guards_active
from .quality_gate import all_findings, capped

if TYPE_CHECKING:
    import logging

_EDIT_TOOLS = (CanonicalTool.EDIT, CanonicalTool.WRITE)


def quality_notes(path: str | Path) -> list[str]:
    """Return the findings in ``path``, capped at ``MAX_LISTED`` plus a count of the rest."""
    parent = Path(path).parent
    if not parent.is_dir():
        return []
    return capped(all_findings(parent, path))


# Update prompts/shared/rules/hooks-llm-prompts.md if this note's behavior changes.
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
