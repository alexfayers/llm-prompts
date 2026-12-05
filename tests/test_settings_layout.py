"""Tests for the settings editor's inline layout."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from textual.geometry import Size
from textual.widgets import Footer, Static

from llm_prompts.config.edit import load_doc
from llm_prompts.config.settings_app import ReviewScreen, SettingsApp

SIZE = Size(100, 40)


def test_the_editor_and_review_are_inline_without_a_footer(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(SettingsApp, "is_inline", True)

    async def check() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test(size=SIZE) as pilot:
            help = app.query_one("#help", Static)
            assert not app.query(Footer)
            assert app.screen._get_inline_height(SIZE) <= app.INLINE_ROWS
            assert str(help.render()) == app.KEYS_HELP
            await pilot.press("down", "down", "down", "down", "down", "enter")
            assert "esc cancels" in str(help.render())
            await pilot.press("escape", "ctrl+s")
            assert str(help.render()).endswith(app.KEYS_HELP)
            assert isinstance(app.screen, ReviewScreen)
            assert not app.screen.query(Footer)
            assert app.screen._get_inline_height(SIZE) < app.INLINE_ROWS

    asyncio.run(check())
