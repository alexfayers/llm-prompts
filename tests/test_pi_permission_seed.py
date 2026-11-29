"""Tests for the gh rules in the pi-permission-system seed."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

SEED = (
    Path(__file__).parents[1]
    / "src/llm_prompts/prompts/pi/seed/extensions/pi-permission-system/config.json"
)


def _action(command: str) -> str:
    """Return the action of the last rule matching ``command``, as pi-permission-system picks it."""
    rules = json.loads(SEED.read_text())["permission"]["bash"]
    action = rules["*"]
    for pattern, rule_action in rules.items():
        optional_arguments = pattern.endswith(" *")
        body = pattern[:-2] if optional_arguments else pattern
        regex = ".*".join(
            re.escape(part).replace(r"\?", ".") for part in body.split("*")
        )
        if re.fullmatch(
            f"{regex}{'( .*)?' if optional_arguments else ''}", command, re.DOTALL
        ):
            action = rule_action
    return str(action)


@pytest.mark.parametrize(
    "command",
    [
        "gh api -X POST repos/o/r/issues/1/comments -f body=x",
        "gh api --method PATCH repos/o/r/issues/1",
        "gh api --method=PUT repos/o/r/pulls/1/merge",
        "gh api repos/o/r/issues/1/labels -X DELETE",
        "gh api repos/o/r/labels -f name=x",
        "gh api repos/o/r/issues -F title=x",
        "gh api repos/o/r/pulls/1/reviews --input body.json",
        "gh api repos/o/r/pulls/1/requested_reviewers --raw-field a=b",
        "gh api graphql -f query=x",
        "gh api graphql",
        "gh auth token",
        "gh auth token --hostname github.com",
        "gh auth status --show-token",
        "gh auth status -t",
    ],
)
def test_gh_writes_and_token_reads_ask(command: str) -> None:
    assert _action(command) == "ask"


@pytest.mark.parametrize(
    "command",
    [
        "gh api repos/o/r/pulls/5/comments --jq .[].body",
        "gh api --paginate repos/o/r/pulls/5/reviews",
        "gh api repos/o/my-foo/pulls/5",
        "gh auth status",
    ],
)
def test_gh_reads_are_allowed(command: str) -> None:
    assert _action(command) == "allow"
