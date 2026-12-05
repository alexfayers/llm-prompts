"""Tests for the code-quality note after a file edit."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import pytest
from cline_hooks.core.plugin import HookResult
from cline_hooks.core.vocabulary import CanonicalHook, CanonicalTool

from llm_prompts.guards.quality_gate import MAX_LISTED
from llm_prompts.guards.quality_notes import QualityNotes

pytestmark = pytest.mark.real_io


def _hook(path: Path) -> HookResult | None:
    return QualityNotes().on_hook(
        CanonicalHook.POST_TOOL_USE,
        logger=logging.getLogger("test"),
        tool_name=CanonicalTool.EDIT,
        success=True,
        parameters={"path": str(path)},
    )


def test_a_note_lists_findings_of_the_edited_file_only(
    isolated_config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")
    (isolated_config_dir / "config.toml").write_text(
        "[quality]\nenabled = true\n", encoding="utf-8"
    )
    subprocess.run(["git", "-C", str(tmp_path), "init", "-q"], check=True)
    (tmp_path / "ruff.toml").write_text('[lint]\nselect = ["F401"]\n', encoding="utf-8")
    (tmp_path / "a.py").write_text(
        "".join(f"import m{n}\n" for n in range(12)), encoding="utf-8"
    )
    (tmp_path / "b.py").write_text("import sys\n", encoding="utf-8")

    result = _hook(tmp_path / "a.py")

    assert result is not None
    assert len(result.notes) == MAX_LISTED + 1
    assert result.notes[-1].endswith("more")
    assert not any("b.py" in note for note in result.notes)
