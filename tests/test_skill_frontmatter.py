"""Tests that rendered skills and agents keep their frontmatter closed."""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_prompts.render_template import (
    resolve_frontmatter,
    split_frontmatter,
    substitute_template,
)
from llm_prompts.size_guard import _resolve_content_frontmatter

PROMPTS = Path(__file__).parent.parent / "src/llm_prompts/prompts"
TARGETS = sorted(
    p.parent.name for p in PROMPTS.glob("*/vars.json") if p.parent.name != "shared"
)
SOURCES = sorted([*PROMPTS.glob("*/skills/*/SKILL.md"), *PROMPTS.glob("*/agents/*.md")])


@pytest.mark.real_prompts
@pytest.mark.parametrize("target", TARGETS)
def test_every_skill_and_agent_closes_frontmatter_with_name_and_description(
    target: str,
) -> None:
    for source in SOURCES:
        rendered = substitute_template(str(source), str(PROMPTS / target / "vars.json"))
        split = split_frontmatter(rendered)
        assert split, source
        resolved = resolve_frontmatter(split[0])
        assert resolved, source
        assert resolved.get("name") and resolved.get("description"), source


def test_unclosed_frontmatter_is_invalid() -> None:
    assert not _resolve_content_frontmatter(
        "---\nname: x\ndescription: y.---\n\n# t\n"
    )[2]
