"""The ``claude.mods`` setting installs the ``fai`` mods plugin into Claude Code."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from llm_prompts.install import main as install_main

pytestmark = pytest.mark.usefixtures("bare_tree")


def _install(
    home: Path, manifest: Path, version: tuple[int, ...] | None = (2, 1, 336)
) -> None:
    """Install for claude-code into a fake home, with ``claude --version`` reporting ``version``."""
    with (
        patch("llm_prompts.install.Path.home", return_value=home),
        patch("llm_prompts.install._claude_version", return_value=version),
        patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        patch("llm_prompts.render.manifest.manifest_path", return_value=manifest),
        patch("llm_prompts.install._running_as_installed_tool", return_value=True),
    ):
        install_main(["claude-code"])


def test_mods_setting_installs_and_removes_the_fai_plugin(
    tmp_path: Path,
    isolated_config_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    home = tmp_path / "home"
    manifest = tmp_path / "installed.json"
    plugin = home / ".claude" / "skills" / "fai"
    config = isolated_config_dir / "config.toml"

    _install(home, manifest)
    assert not plugin.exists()

    config.write_text("[claude]\nmods = true\n")
    _install(home, manifest, version=(2, 1, 286))
    assert not plugin.exists()
    assert (
        "Skipped mods: Claude Code 2.1.287 or newer is required, found 2.1.286"
        in capsys.readouterr().err
    )

    _install(home, manifest)
    assert (
        json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())["name"]
        == "fai"
    )
    core = Path(__file__).parents[1] / "src/llm_prompts/prompts/pi/extensions/core"
    assert (plugin / "core" / "asks.js").read_bytes() == (core / "asks.js").read_bytes()
    assert (
        str(plugin)
        in json.loads(manifest.read_text())["agents"]["claude-code"]["files"]
    )

    config.write_text("[claude]\nmods = false\n")
    _install(home, manifest)
    assert not plugin.exists()
