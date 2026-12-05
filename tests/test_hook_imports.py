"""Tests for the modules each hook process loads with the llm-prompts plugins."""

from __future__ import annotations

import subprocess
import sys

import pytest

SLOW_MODULES = (
    "jinja2",
    "llm_prompts.benchmark.command",
    "llm_prompts.install",
    "urllib.request",
)


@pytest.mark.real_io
def test_loading_the_hook_plugins_skips_the_slow_modules() -> None:
    check = (
        "import sys\n"
        "from importlib.metadata import entry_points\n"
        "for ep in entry_points(group='cline_hooks'):\n"
        "    if ep.value.startswith('llm_prompts.'):\n"
        "        ep.load()\n"
        f"print(sorted(set({SLOW_MODULES!r}) & set(sys.modules)))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", check], capture_output=True, text=True, check=True
    )
    assert completed.stdout.strip() == "[]"
