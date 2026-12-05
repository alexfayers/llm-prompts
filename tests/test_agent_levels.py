from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from llm_prompts.install import main as install_main
from llm_prompts.render_template import parse_frontmatter


@pytest.mark.usefixtures("core_tree")
def test_brain_level_alias_copies_its_variant(tmp_path: Path) -> None:
    with (
        patch("llm_prompts.install.Path.home", return_value=tmp_path),
        patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
    ):
        install_main(["claude-code"])

    agents = tmp_path / ".claude" / "agents"
    path = agents / "coordinator-deep.md"
    _, frontmatter = parse_frontmatter(path.read_text("utf-8"))
    assert frontmatter["name"] == "coordinator-deep"
    assert (frontmatter["model"], frontmatter["effort"]) == ("opus", "high")
    assert frontmatter["description"].startswith("Same role as coordinator-opus-high.")
