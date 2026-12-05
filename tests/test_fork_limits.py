"""Tests for the pi-context forks.json content."""

import json
from pathlib import Path

import pytest

from llm_prompts.pi.fork_limits import fork_limits_json


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ("", {"maxWork": 3}),
        ("[maintenance]\nenabled = true\n", {"maxWork": 3, "maintenance": True}),
        ("[forks]\nmax_live = 2\n", {"maxLive": 2, "maxWork": 3}),
    ],
)
def test_fork_limits_hold_only_the_values_that_are_set(
    isolated_config_dir: Path, config: str, expected: dict[str, object]
) -> None:
    (isolated_config_dir / "config.toml").write_text(config, encoding="utf-8")

    assert json.loads(fork_limits_json()) == expected | {"afkFactor": 1.0}
