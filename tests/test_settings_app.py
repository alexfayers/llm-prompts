"""Tests for the interactive settings editor."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from textual.widgets import Button, Collapsible, Input, Label, Select, Static

from llm_prompts import config_edit
from llm_prompts.config_edit import load_doc
from llm_prompts.jsonfile import write_text_atomic
from llm_prompts.settings_app import SettingsApp
from llm_prompts.tool_settings import Tool, scalar_settings

_TOOL = '[[tools]]\nname = "a"\nsource = "https://github.com/example/a.git"\n'


def _write_config(config_dir: Path, text: str) -> Path:
    path = config_dir / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_switching_a_setting_and_saving_keeps_the_rest_of_the_file(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(
        isolated_config_dir,
        f'# my tools\n{_TOOL}\n[update]\nauto = true  # keep me\n\n[pi]\nruntime = "node"\n',
    )

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await pilot.click("#update-auto")
            await pilot.click("#review")
            await pilot.click("#save")
        assert app.return_value is True

    asyncio.run(edit())

    assert path.read_text(encoding="utf-8") == (
        f'# my tools\n{_TOOL}\n[update]\nauto = false  # keep me\n\n[pi]\nruntime = "node"\n'
    )
    assert len(list(isolated_config_dir.glob("config.toml.bak-*"))) == 1


@pytest.mark.parametrize(
    ("widget_id", "changed"), [("#output-no_yap", {"output"}), ("#update-auto", set())]
)
def test_saving_a_setting_the_prompts_read_marks_it_for_a_reinstall(
    isolated_config_dir: Path, widget_id: str, changed: set[str]
) -> None:
    async def edit() -> set[str]:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await pilot.click(widget_id)
            await pilot.click("#review")
            await pilot.click("#save")
        return app.changed_tables

    assert asyncio.run(edit()) == changed


def _review(*steps: tuple[str, str]) -> str:
    """Run the editor, apply ``steps`` of (widget id, typed text), open the review and return its text."""

    async def edit() -> str:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            for widget_id, text in steps:
                app.query_one(widget_id, Input).value = text
            await pilot.click("#review")
            await pilot.pause()
            saves = app.screen.query("#save").results(Button)
            return "\n".join(
                [str(static.render()) for static in app.screen.query(Static)]
                + [f"save disabled: {save.disabled}" for save in saves]
            )

    return asyncio.run(edit())


def test_an_invalid_value_blocks_the_save(isolated_config_dir: Path) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    screen = _review(("#benchmark-jobs", "0"))

    assert "benchmark.jobs must be at least 1\n" in screen
    assert "got 0" not in screen
    assert screen.endswith("save disabled: True")
    assert path.read_text(encoding="utf-8") == _TOOL


def test_the_review_shows_only_the_edited_settings(
    isolated_config_dir: Path,
) -> None:
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "a"\nsource = "https://example.com/a.git"\n'
        'token = "hunter2"\n[update]\nauto = 1\n[reviews]\nmax_in_flight = 3\n',
    )

    screen = _review(("#reviews-max_in_flight", ""), ("#benchmark-jobs", "2"))

    assert screen.startswith(
        "reviews.max_in_flight = 5 (default)\nbenchmark.jobs = 2\n"
    )
    assert "hunter2" not in screen
    assert "update.auto" not in screen
    assert screen.endswith("save disabled: False")


def test_other_config_errors_block_the_save_without_their_values(
    isolated_config_dir: Path,
) -> None:
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "a"\nsource = "./no-such-dir-hunter2"\n'
        '[[tools]]\nname = "b"\nsource = "pypi/hunter2"\n'
        '[[tools]]\nname = "c"\nsource = 5\n'
        '[[plugins]]\nname = "p"\nsource = "plain/hunter2"\n'
        '[[plugins]]\nsource = "https://example.com/hunter2.git"\n'
        '[[plugins]]\nname = "q"\nsource = "https://example.com/q.git"\n'
        '[plugins.frontmatter_overrides.s]\nkey = ["hunter2"]\n'
        '[reviews]\nmax_in_flight = 3\n[benchmark]\njobs = "hunter2"\n',
    )

    screen = _review(("#reviews-max_in_flight", "4"))

    assert screen == (
        "reviews.max_in_flight = 4\n"
        "[[tools]] entry 1: source is invalid\n"
        "[[tools]] entry 2: source is invalid\n"
        "[[tools]] entry 3: source is invalid\n"
        "[[plugins]] entry 1: source is invalid\n"
        "[[plugins]] entry 2: name is invalid\n"
        "[[plugins]] entry 3: frontmatter_overrides is invalid\n"
        "benchmark.jobs must be at least 1\n"
        "save disabled: True"
    )


@pytest.mark.parametrize("text", ["-", "--1"])
def test_a_number_field_that_is_not_a_number_stays_on_the_editor(
    isolated_config_dir: Path, text: str
) -> None:
    _write_config(isolated_config_dir, f"{_TOOL}[benchmark]\njobs = 3\n")

    screen = _review(("#benchmark-jobs", text))

    assert "benchmark.jobs must be a whole number" in screen
    assert "save disabled" not in screen


def test_a_failed_write_keeps_the_editor_open(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    def fail(*_: object) -> None:
        raise PermissionError(13, "Permission denied", "/secret/path")

    monkeypatch.setattr("llm_prompts.config_edit.write_text_atomic", fail)

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await pilot.click("#telemetry-enabled")
            await pilot.press("ctrl+s", "ctrl+s")
            await pilot.pause()
            assert app.is_running
            assert str(app.screen.query_one("#errors", Static).render()) == (
                f"Could not save {path}: Permission denied"
            )

    asyncio.run(edit())

    assert path.read_text(encoding="utf-8") == _TOOL


def test_a_save_after_the_file_changed_keeps_the_newer_file(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)
    newer = f"{_TOOL}[update]\nauto = true\n"

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await pilot.click("#telemetry-enabled")
            await pilot.click("#review")
            path.write_text(newer, encoding="utf-8")
            await pilot.click("#save")
            await pilot.pause()
            assert "changed since it was loaded" in str(
                app.screen.query_one("#errors", Static).render()
            )

    asyncio.run(edit())

    assert path.read_text(encoding="utf-8") == newer


def test_keys_open_the_review_and_save(isolated_config_dir: Path) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await pilot.click("#telemetry-enabled")
            await pilot.press("ctrl+s", "ctrl+s")
        assert app.return_value is True

    asyncio.run(edit())

    assert (
        path.read_text(encoding="utf-8") == f"{_TOOL}\n[telemetry]\nenabled = false\n"
    )


def test_an_edit_is_marked_and_counted_in_its_group(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)

    async def marks() -> list[tuple[str, str]]:
        app = SettingsApp(load_doc(), [_tool(tmp_path / "config.toml")])
        seen = []
        async with app.run_test() as pilot:
            for value in ("8", ""):
                app.query_one("#benchmark-jobs", Input).value = value
                await pilot.pause()
                own = app.query_one("#group-own", Collapsible)
                seen.append(
                    (
                        str(app.query_one("#mark-benchmark-jobs", Static).render()),
                        own.title,
                    )
                )
        return seen

    assert asyncio.run(marks()) == [
        ("*", "llm-prompts - 1 unsaved"),
        (" ", "llm-prompts"),
    ]


def test_the_save_key_on_the_entries_screen_keeps_its_edits(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test(size=(160, 60)) as pilot:
            await pilot.click("#tools")
            app.screen.query_one("#tools-0-ref", Input).value = "v1"
            await pilot.press("ctrl+s", "ctrl+s", "ctrl+s")
        assert app.return_value is True

    asyncio.run(edit())

    assert path.read_text(encoding="utf-8") == f'{_TOOL}ref = "v1"\n'


def _save(*steps: tuple[str, str]) -> None:
    """Run the editor, type ``steps`` of (widget id, text), then review and save."""

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            for widget_id, text in steps:
                app.query_one(widget_id, Input).value = text
            await pilot.press("ctrl+s", "ctrl+s")
        assert app.return_value is True

    asyncio.run(edit())


def test_editing_the_per_repo_review_limits_keeps_the_other_keys(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(
        isolated_config_dir,
        f'{_TOOL}[reviews]\nmax_in_flight = 3\n[reviews.repos]\n"o/a" = 1\n"o/b" = 2\n',
    )

    assert "reviews.repos = o/a=4, o/c=2" in _review(("#reviews-repos", "o/a=4, o/c=2"))
    _save(("#reviews-repos", "o/a=4, o/c=2"))

    assert path.read_text(encoding="utf-8") == (
        f'{_TOOL}[reviews]\nmax_in_flight = 3\n[reviews.repos]\n"o/a" = 4\n"o/c" = 2\n'
    )


def test_a_per_repo_limit_that_is_not_a_number_stays_on_the_editor(
    isolated_config_dir: Path,
) -> None:
    _write_config(isolated_config_dir, _TOOL)

    screen = _review(("#reviews-repos", "o/a=x"))

    assert "reviews.repos must be scope=number pairs" in screen
    assert "save disabled" not in screen


_TWO_TOOLS = (
    '[[tools]]\nname = "a"  # first\nsource = "https://github.com/example/a.git"\n\n'
    '[[tools]]\nname = "b"\nsource = "https://github.com/example/b.git"\n'
    'token = "hunter2"\n\n[update]\nauto = true\n'
)


def _edit_entries(table: str, *steps: tuple[str, str]) -> str:
    """Open the ``table`` screen, run ``steps`` and open the review.

    Each step is ("type", "<widget id>=<text>") or ("click", "<widget id>").
    Returns the review's text.
    """

    async def edit() -> str:
        app = SettingsApp(load_doc())
        async with app.run_test(size=(160, 60)) as pilot:
            await pilot.click(f"#{table}")
            for action, arg in steps:
                if action == "click":
                    await pilot.click(arg)
                else:
                    widget_id, _, text = arg.partition("=")
                    app.screen.query_one(widget_id, Input).value = text
                await pilot.pause()
            await pilot.press("escape")
            await pilot.click("#review")
            await pilot.pause()
            text = "\n".join(str(s.render()) for s in app.screen.query(Static))
            await pilot.press("ctrl+s")
        return text

    return asyncio.run(edit())


def test_tools_can_be_edited_added_moved_and_removed(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TWO_TOOLS)

    screen = _edit_entries(
        "tools",
        ("type", "#tools-1-ref=v1.2.0"),
        ("click", "#up-1"),
        ("click", "#add"),
        ("type", "#tools-2-name=c"),
        ("type", "#tools-2-source=https://github.com/example/c.git"),
        ("click", "#remove-1"),
    )

    assert "[[tools]] = b, c\nb: ref changed\nc: added" in screen
    assert "hunter2" not in screen
    assert "github.com" not in screen
    assert path.read_text(encoding="utf-8") == (
        '[[tools]]\nname = "b"\nsource = "https://github.com/example/b.git"\n'
        'token = "hunter2"\nref = "v1.2.0"\n\n\n'
        '[[tools]]\nname = "c"\nsource = "https://github.com/example/c.git"\n\n'
        "[update]\nauto = true\n"
    )


_PLUGIN = (
    '[[plugins]]\nname = "p"\nsource = "https://github.com/example/p.git"\n'
    '[plugins.frontmatter_overrides.s]\nkey = "v"\n'
)


def test_plugin_skills_are_saved_as_a_list_and_overrides_are_kept(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, f"{_TOOL}\n{_PLUGIN}")

    screen = _edit_entries("plugins", ("type", "#plugins-0-skills=s, t"))

    assert "[[plugins]] = p\np: skills changed" in screen
    assert path.read_text(encoding="utf-8") == (
        f'{_TOOL}\n[[plugins]]\nname = "p"\nsource = "https://github.com/example/p.git"\n'
        'skills = ["s", "t"]\n\n[plugins.frontmatter_overrides.s]\nkey = "v"\n'
    )


def test_plugin_overrides_are_edited_as_toml_pairs_without_showing_values(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, f"{_TOOL}\n{_PLUGIN}")

    screen = _edit_entries(
        "plugins",
        ("type", '#plugins-0-frontmatter_overrides=s = {key = "hunter2, x", n = 1}'),
    )

    assert "[[plugins]] = p\np: frontmatter_overrides changed" in screen
    assert "hunter2" not in screen
    assert path.read_text(encoding="utf-8") == (
        f'{_TOOL}\n[[plugins]]\nname = "p"\nsource = "https://github.com/example/p.git"\n'
        '[plugins.frontmatter_overrides.s]\nkey = "hunter2, x"\nn = 1\n'
    )


@pytest.mark.parametrize("text", ["s = hunter2", 's = {k = "hunter2"}, s = {}'])
def test_plugin_overrides_that_are_not_toml_stay_on_the_editor(
    isolated_config_dir: Path, text: str
) -> None:
    path = _write_config(isolated_config_dir, f"{_TOOL}\n{_PLUGIN}")

    screen = _edit_entries(
        "plugins", ("type", f"#plugins-0-frontmatter_overrides={text}")
    )

    assert "frontmatter_overrides must be TOML key = value pairs" in screen
    assert "hunter2" not in screen
    assert path.read_text(encoding="utf-8") == f"{_TOOL}\n{_PLUGIN}"


def test_a_new_entry_without_a_source_blocks_the_save(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    screen = _edit_entries("plugins", ("click", "#add"), ("type", "#plugins-0-name=p"))

    assert "[[plugins]] entry 1: source is invalid" in screen
    assert path.read_text(encoding="utf-8") == _TOOL


def test_an_inline_tools_array_is_saved_as_tables(isolated_config_dir: Path) -> None:
    path = _write_config(
        isolated_config_dir,
        'tools = [{name = "a", source = "https://github.com/example/a.git"}]\n',
    )

    _edit_entries("tools", ("type", "#tools-0-ref=main"))

    assert path.read_text(encoding="utf-8") == f'\n{_TOOL}ref = "main"\n'


def _tool(path: Path) -> Tool:
    schema = {
        "properties": {
            "max_memory_mb": {
                "default": 640,
                "description": "Memory cap",
                "exclusiveMinimum": 0,
                "type": "integer",
            },
            "enabled": {"default": False, "type": "boolean"},
            "markers": {"default": [], "items": {"type": "string"}, "type": "array"},
            "limits": {"additionalProperties": {"type": "integer"}, "type": "object"},
            "flags": {"default": [], "items": {"type": "boolean"}, "type": "array"},
        }
    }
    return Tool("cline-hooks", path, scalar_settings(schema))


def _edit_tool(
    config_dir: Path,
    tool_file: Path,
    text: str | None,
    *,
    enabled: object = None,
    markers: str | None = None,
) -> str:
    """Type ``text`` into the tool's first setting (and pick ``enabled``, type ``markers``), review, save and return the review text."""

    async def edit() -> str:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        async with app.run_test() as pilot:
            if text is not None:
                app.query_one("#tool-0-0", Input).value = text
            if enabled is not None:
                app.query_one("#tool-0-1", Select).value = enabled
            if markers is not None:
                app.query_one("#tool-0-2", Input).value = markers
            await pilot.click("#review")
            await pilot.pause()
            review = "\n".join(str(s.render()) for s in app.screen.query(Static))
            if app.screen.query("#save"):
                await pilot.click("#save")
            return review

    return asyncio.run(edit())


def test_a_tool_setting_is_saved_to_the_tools_own_file(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    config = _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "hooks" / "config.toml"
    tool_file.parent.mkdir()
    tool_file.write_text("# mine\nmax_memory_mb = 100\n", encoding="utf-8")

    review = _edit_tool(isolated_config_dir, tool_file, "700", enabled="true")

    assert "cline-hooks max_memory_mb = 700\ncline-hooks enabled = true" in review
    assert tool_file.read_text(encoding="utf-8") == (
        "# mine\nmax_memory_mb = 700\nenabled = true\n"
    )
    assert len(list(tool_file.parent.glob("config.toml.bak-*"))) == 1
    assert config.read_text(encoding="utf-8") == _TOOL


def test_a_missing_tool_file_is_created_with_only_the_edit(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"

    _edit_tool(isolated_config_dir, tool_file, "8")

    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 8\n"


def test_a_tool_value_its_schema_rejects_stays_on_the_editor(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"

    review = _edit_tool(isolated_config_dir, tool_file, "0")

    assert "max_memory_mb is out of range" in review
    assert not tool_file.exists()


def test_a_tool_without_an_export_shows_its_update_line(
    isolated_config_dir: Path,
) -> None:
    _write_config(isolated_config_dir, _TOOL)

    async def labels() -> list[str]:
        app = SettingsApp(load_doc(), ["mcp-memory: update it to show its settings"])
        async with app.run_test():
            return [str(label.render()) for label in app.query(Label)]

    assert "mcp-memory: update it to show its settings" in asyncio.run(labels())


def test_a_list_setting_is_saved_as_a_toml_array(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"

    review = _edit_tool(isolated_config_dir, tool_file, None, markers="a, b")

    assert 'cline-hooks markers = ["a", "b"]' in review
    assert tool_file.read_text(encoding="utf-8") == 'markers = ["a", "b"]\n'


def test_a_bool_set_back_to_its_default_is_removed_from_the_file(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text("enabled = true\nmax_memory_mb = 5\n", encoding="utf-8")

    _edit_tool(isolated_config_dir, tool_file, None, enabled=Select.NULL)

    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 5\n"


def test_a_setting_it_cannot_edit_is_shown_read_only(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text('enabled = "yes"\n', encoding="utf-8")

    async def lines() -> list[str]:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        async with app.run_test():
            return [str(static.render()) for static in app.query(Static)]

    shown = asyncio.run(lines())
    assert "limits = unset (default), not editable here" in shown
    assert "Invalid in the file: enabled must be boolean" in shown


def test_a_failed_tool_save_leaves_the_own_config_unsaved(
    isolated_config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(isolated_config_dir, _TOOL)

    def fail(path: Path, text: str) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(config_edit, "write_text_atomic", fail)

    async def edit() -> str:
        app = SettingsApp(load_doc(), [_tool(tmp_path / "config.toml")])
        async with app.run_test() as pilot:
            await pilot.click("#update-auto")
            app.query_one("#tool-0-0", Input).value = "7"
            await pilot.click("#review")
            await pilot.click("#save")
            await pilot.pause()
            return str(app.screen.query_one("#errors", Static).render())

    assert "Could not save" in asyncio.run(edit())
    assert config.read_text(encoding="utf-8") == _TOOL


def test_a_saved_tool_file_saves_again_after_back(
    isolated_config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    write = write_text_atomic
    failures = [config]

    def fail_once(path: Path, text: str) -> None:
        if path in failures:
            failures.remove(path)
            raise PermissionError(13, "Permission denied")
        write(path, text)

    monkeypatch.setattr(config_edit, "write_text_atomic", fail_once)

    async def edit() -> bool | None:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        async with app.run_test() as pilot:
            await pilot.click("#update-auto")
            app.query_one("#tool-0-0", Input).value = "7"
            for _ in range(2):
                await pilot.click("#review")
                await pilot.click("#save")
                await pilot.pause()
                if app.return_value is None:
                    await pilot.click("#back")
        return app.return_value

    assert asyncio.run(edit()) is True
    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 7\n"
    assert config.read_text(encoding="utf-8") != _TOOL


def test_a_list_input_shows_its_items_as_toml(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text(
        'flags = [true, false]\nmarkers = ["a,b", "c"]\n', encoding="utf-8"
    )

    async def values() -> list[str]:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        async with app.run_test():
            return [app.query_one(f"#tool-0-{i}", Input).value for i in (4, 2)]

    assert asyncio.run(values()) == ["true, false", '["a,b", "c"]']


def test_a_list_input_keeps_its_credentials(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text(
        'markers = ["https://h/x?token=abc", "a,b"]\n', encoding="utf-8"
    )

    async def value() -> str:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        async with app.run_test():
            return app.query_one("#tool-0-2", Input).value

    assert asyncio.run(value()) == '["https://h/x?token=abc", "a,b"]'


def test_an_own_config_problem_does_not_block_a_tool_save(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, f"{_TOOL}[benchmark]\njobs = 0\n")
    tool_file = tmp_path / "config.toml"

    _edit_tool(isolated_config_dir, tool_file, "9")

    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 9\n"
