"""Tests for the interactive settings editor."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path

import pytest
from textual.pilot import Pilot
from textual.widgets import Input, Static, Tree

from llm_prompts.common.jsonfile import write_text_atomic
from llm_prompts.config import edit as config_edit
from llm_prompts.config.edit import load_doc
from llm_prompts.config.settings_app import SettingsApp
from llm_prompts.config.tool_settings import Tool, scalar_settings

_TOOL = '[[tools]]\nname = "a"\nsource = "https://github.com/example/a.git"\n'


async def _at(pilot: Pilot[bool], *keys: str) -> None:
    """Move the cursor to the line found by following ``keys`` down the tree, opening each group on the way."""
    tree = pilot.app.query_one(Tree)
    node = tree.root
    for key in keys:
        node.expand()
        await pilot.pause()
        node = next(
            child for child in node.children if child.data and child.data.key == key
        )
    tree.move_cursor(node)
    await pilot.pause()


async def _type(pilot: Pilot[bool], text: str) -> None:
    """Open the editor on the line under the cursor if it is closed, enter ``text`` and submit it."""
    editor = pilot.app.query_one("#editor", Input)
    if not editor.display:
        await pilot.press("enter")
    editor.value = text
    await pilot.press("enter")


def _screen(app: SettingsApp) -> str:
    return "\n".join(str(static.render()) for static in app.screen.query(Static))


def _labels(app: SettingsApp) -> list[str]:
    """Return the label of every line in the tree, opened or not."""
    stack = list(app.query_one(Tree).root.children)
    labels = []
    while stack:
        node = stack.pop(0)
        labels.append(str(node.label))
        stack.extend(node.children)
    return labels


def _run(
    *steps: tuple[str, ...], tools: Sequence[Tool | str] = (), save: bool = True
) -> tuple[str, SettingsApp]:
    """Run the editor, apply ``steps``, press ctrl+s, and press it again to save when ``save``.

    Each step names the keys of the lines down to one, then an action:
    "=<text>" types the text, anything else is the keys to press.
    Returns the screen's text after the first ctrl+s, and the app.
    """

    async def edit() -> str:
        async with app.run_test(size=(120, 60)) as pilot:
            for *path, action in steps:
                if path:
                    await _at(pilot, *path)
                if action.startswith("="):
                    await _type(pilot, action[1:])
                else:
                    await pilot.press(*action.split())
            await pilot.press("ctrl+s")
            await pilot.pause()
            text = _screen(app)
            if save:
                await pilot.press("ctrl+s")
                await pilot.pause()
        return text

    app = SettingsApp(load_doc(), tools)
    return asyncio.run(edit()), app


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

    _, app = _run(("llm-prompts", "update.auto", "enter"))

    assert app.return_value is True
    assert path.read_text(encoding="utf-8") == (
        f'# my tools\n{_TOOL}\n[update]\nauto = false  # keep me\n\n[pi]\nruntime = "node"\n'
    )
    assert len(list(isolated_config_dir.glob("config.toml.bak-*"))) == 1


@pytest.mark.parametrize(
    ("key", "changed"), [("output.no_yap", {"output"}), ("update.auto", set())]
)
def test_saving_a_setting_the_prompts_read_marks_it_for_a_reinstall(
    isolated_config_dir: Path, key: str, changed: set[str]
) -> None:
    _, app = _run(("llm-prompts", key, "enter"))

    assert app.changed_tables == changed


def test_an_invalid_value_blocks_the_save(isolated_config_dir: Path) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    screen, _ = _run(("llm-prompts", "benchmark.jobs", "=0"))

    assert "benchmark.jobs must be at least 1\n" in screen
    assert "got 0" not in screen
    assert screen.endswith("Fix these in the editor to save.")
    assert path.read_text(encoding="utf-8") == _TOOL


def test_the_review_shows_only_the_edited_settings(
    isolated_config_dir: Path,
) -> None:
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "a"\nsource = "https://example.com/a.git"\n'
        'token = "hunter2"\n[update]\nauto = 1\n[reviews]\nmax_in_flight = 3\n',
    )

    screen, _ = _run(
        ("llm-prompts", "reviews.max_in_flight", "="),
        ("llm-prompts", "benchmark.jobs", "=2"),
        save=False,
    )

    assert screen.startswith(
        "reviews.max_in_flight = 5 (default)\nbenchmark.jobs = 2\n"
    )
    assert "hunter2" not in screen
    assert "update.auto" not in screen
    assert screen.endswith("ctrl+s saves. esc goes back.")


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

    screen, _ = _run(("llm-prompts", "reviews.max_in_flight", "=4"), save=False)

    assert screen == (
        "reviews.max_in_flight = 4\n"
        "[[tools]] entry 1: source is invalid\n"
        "[[tools]] entry 2: source is invalid\n"
        "[[tools]] entry 3: source is invalid\n"
        "[[plugins]] entry 1: source is invalid\n"
        "[[plugins]] entry 2: name is invalid\n"
        "[[plugins]] entry 3: frontmatter_overrides is invalid\n"
        "benchmark.jobs must be at least 1\n"
        "Fix these in the editor to save."
    )


@pytest.mark.parametrize("text", ["-", "--1"])
def test_a_number_field_that_is_not_a_number_stays_on_the_editor(
    isolated_config_dir: Path, text: str
) -> None:
    _write_config(isolated_config_dir, f"{_TOOL}[benchmark]\njobs = 3\n")

    screen, _ = _run(("llm-prompts", "benchmark.jobs", f"={text}"), save=False)

    assert screen == "benchmark.jobs must be a whole number"


def test_a_failed_write_keeps_the_editor_open(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    def fail(*_: object) -> None:
        raise PermissionError(13, "Permission denied", "/secret/path")

    monkeypatch.setattr("llm_prompts.config.edit.write_text_atomic", fail)

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await _at(pilot, "llm-prompts", "telemetry.enabled")
            await pilot.press("enter", "ctrl+s", "ctrl+s")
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
            await _at(pilot, "llm-prompts", "telemetry.enabled")
            await pilot.press("enter", "ctrl+s")
            path.write_text(newer, encoding="utf-8")
            await pilot.press("ctrl+s")
            await pilot.pause()
            assert "changed since it was loaded" in str(
                app.screen.query_one("#errors", Static).render()
            )

    asyncio.run(edit())

    assert path.read_text(encoding="utf-8") == newer


def test_keys_open_the_review_and_save(isolated_config_dir: Path) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    _, app = _run(("llm-prompts", "telemetry.enabled", "enter"))

    assert app.return_value is True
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
            await _at(pilot, "llm-prompts", "benchmark.jobs")
            node = app.query_one(Tree).cursor_node
            assert node is not None and node.parent is not None
            for value in ("8", ""):
                await _type(pilot, value)
                seen.append((str(node.label)[0], str(node.parent.label)))
        return seen

    assert asyncio.run(marks()) == [
        ("*", "llm-prompts - 1 unsaved"),
        (" ", "llm-prompts"),
    ]


def test_the_save_key_with_an_open_editor_keeps_its_edit(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    async def edit() -> None:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await _at(pilot, "llm-prompts", "tools", "a", "ref")
            await pilot.press("enter")
            app.query_one("#editor", Input).value = "v1"
            await pilot.press("ctrl+s", "ctrl+s")
        assert app.return_value is True

    asyncio.run(edit())

    assert path.read_text(encoding="utf-8") == f'{_TOOL}ref = "v1"\n'


def test_each_repo_review_limit_is_its_own_editable_line(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(
        isolated_config_dir,
        f'{_TOOL}[reviews]\nmax_in_flight = 3\n[reviews.repos]\n"o/a" = 1\n"o/b" = 2\n',
    )

    screen, app = _run(
        ("llm-prompts", "reviews.repos", "o/a", "=4"),
        ("llm-prompts", "reviews.repos", "o/b", "d a"),
        ("=o/c",),
    )

    assert "reviews.repos = o/a=4, o/c=3" in screen
    assert app.return_value is True
    assert path.read_text(encoding="utf-8") == (
        f'{_TOOL}[reviews]\nmax_in_flight = 3\n[reviews.repos]\n"o/a" = 4\n"o/c" = 3\n'
    )


def test_a_per_repo_limit_that_is_not_a_number_stays_on_the_editor(
    isolated_config_dir: Path,
) -> None:
    _write_config(isolated_config_dir, f'{_TOOL}[reviews.repos]\n"o/a" = 1\n')

    screen, _ = _run(("llm-prompts", "reviews.repos", "o/a", "=x"), save=False)

    assert screen == "o/a must be a whole number"


_TWO_TOOLS = (
    '[[tools]]\nname = "a"  # first\nsource = "https://github.com/example/a.git"\n\n'
    '[[tools]]\nname = "b"\nsource = "https://github.com/example/b.git"\n'
    'token = "hunter2"\n\n[update]\nauto = true\n'
)


def test_tools_can_be_edited_added_moved_and_removed(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TWO_TOOLS)

    screen, _ = _run(
        ("llm-prompts", "tools", "b", "ref", "=v1.2.0"),
        ("llm-prompts", "tools", "b", "shift+up"),
        ("llm-prompts", "tools", "b", "a"),
        ("=c",),
        ("llm-prompts", "tools", "c", "source", "=https://github.com/example/c.git"),
        ("llm-prompts", "tools", "a", "d"),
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


def test_moving_an_entry_keeps_open_entries_open(isolated_config_dir: Path) -> None:
    _write_config(isolated_config_dir, _TWO_TOOLS)

    async def move() -> list[tuple[str, bool]]:
        app = SettingsApp(load_doc())
        async with app.run_test() as pilot:
            await _at(pilot, "llm-prompts", "tools", "a", "ref")
            await _at(pilot, "llm-prompts", "tools", "b", "ref")
            await _at(pilot, "llm-prompts", "tools", "b")
            await pilot.press("shift+up")
            await _at(pilot, "llm-prompts", "tools")
            table = app.query_one(Tree).cursor_node
            assert table is not None
            return [(e.data.key, e.is_expanded) for e in table.children if e.data]

    assert asyncio.run(move()) == [("b", True), ("a", True)]


_PLUGIN = (
    '[[plugins]]\nname = "p"\nsource = "https://github.com/example/p.git"\n'
    '[plugins.frontmatter_overrides.s]\nkey = "v"\n'
)


def test_plugin_skills_are_saved_as_a_list_and_overrides_are_kept(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, f"{_TOOL}\n{_PLUGIN}")

    screen, _ = _run(("llm-prompts", "plugins", "p", "skills", "=s, t"))

    assert "[[plugins]] = p\np: skills changed" in screen
    assert path.read_text(encoding="utf-8") == (
        f'{_TOOL}\n[[plugins]]\nname = "p"\nsource = "https://github.com/example/p.git"\n'
        'skills = ["s", "t"]\n\n[plugins.frontmatter_overrides.s]\nkey = "v"\n'
    )


def test_plugin_overrides_are_edited_as_toml_pairs_without_showing_values(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, f"{_TOOL}\n{_PLUGIN}")

    screen, _ = _run(
        (
            "llm-prompts",
            "plugins",
            "p",
            "frontmatter_overrides",
            '=s = {key = "hunter2, x", n = 1}',
        )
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

    screen, _ = _run(
        ("llm-prompts", "plugins", "p", "frontmatter_overrides", f"={text}")
    )

    assert screen == "frontmatter_overrides must be TOML key = value pairs"
    assert path.read_text(encoding="utf-8") == f"{_TOOL}\n{_PLUGIN}"


def test_a_new_entry_without_a_source_blocks_the_save(
    isolated_config_dir: Path,
) -> None:
    path = _write_config(isolated_config_dir, _TOOL)

    screen, _ = _run(("llm-prompts", "plugins", "a"), ("=p",))

    assert "[[plugins]] entry 1: source is invalid" in screen
    assert path.read_text(encoding="utf-8") == _TOOL


def test_an_inline_tools_array_is_saved_as_tables(isolated_config_dir: Path) -> None:
    path = _write_config(
        isolated_config_dir,
        'tools = [{name = "a", source = "https://github.com/example/a.git"}]\n',
    )

    _run(("llm-prompts", "tools", "a", "ref", "=main"))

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


def _edit_tool(tool_file: Path, *steps: tuple[str, str]) -> str:
    """Run ``steps`` of (tool setting, action) on the tool's lines, review, save and return the review text."""
    return _run(*(("cline-hooks", *step) for step in steps), tools=[_tool(tool_file)])[
        0
    ]


def test_a_tool_setting_is_saved_to_the_tools_own_file(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    config = _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "hooks" / "config.toml"
    tool_file.parent.mkdir()
    tool_file.write_text("# mine\nmax_memory_mb = 100\n", encoding="utf-8")

    review = _edit_tool(tool_file, ("max_memory_mb", "=700"), ("enabled", "enter"))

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

    _edit_tool(tool_file, ("max_memory_mb", "=8"))

    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 8\n"


def test_a_tool_value_its_schema_rejects_stays_on_the_editor(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"

    review = _edit_tool(tool_file, ("max_memory_mb", "=0"))

    assert "max_memory_mb is out of range" in review
    assert not tool_file.exists()


def test_a_tool_without_an_export_shows_its_update_line(
    isolated_config_dir: Path,
) -> None:
    _write_config(isolated_config_dir, _TOOL)

    async def labels() -> list[str]:
        app = SettingsApp(load_doc(), ["mcp-memory: update it to show its settings"])
        async with app.run_test():
            return _labels(app)

    assert "mcp-memory: update it to show its settings" in asyncio.run(labels())


def test_a_list_setting_is_saved_as_a_toml_array(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"

    review = _edit_tool(tool_file, ("markers", "=a, b"))

    assert 'cline-hooks markers = ["a", "b"]' in review
    assert tool_file.read_text(encoding="utf-8") == 'markers = ["a", "b"]\n'


def test_a_bool_set_back_to_its_default_is_removed_from_the_file(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text("enabled = true\nmax_memory_mb = 5\n", encoding="utf-8")

    _edit_tool(tool_file, ("enabled", "d"))

    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 5\n"


def test_a_setting_it_cannot_edit_is_shown_read_only(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text('enabled = "yes"\n', encoding="utf-8")

    async def shown() -> tuple[list[str], str]:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        async with app.run_test() as pilot:
            await _at(pilot, "cline-hooks", "enabled")
            return _labels(app), _screen(app)

    labels, help = asyncio.run(shown())
    assert "  limits = unset (default), not editable here" in labels
    assert "Invalid in the file: enabled must be boolean" in help


def test_a_failed_tool_save_leaves_the_own_config_unsaved(
    isolated_config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _write_config(isolated_config_dir, _TOOL)

    def fail(path: Path, text: str) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(config_edit, "write_text_atomic", fail)

    review, _ = _run(
        ("llm-prompts", "update.auto", "enter"),
        ("cline-hooks", "max_memory_mb", "=7"),
        ("ctrl+s",),
        tools=[_tool(tmp_path / "config.toml")],
        save=False,
    )

    assert "Could not save" in review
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

    _, app = _run(
        ("llm-prompts", "update.auto", "enter"),
        ("cline-hooks", "max_memory_mb", "=7"),
        ("ctrl+s ctrl+s escape",),
        tools=[_tool(tool_file)],
    )

    assert app.return_value is True
    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 7\n"
    assert config.read_text(encoding="utf-8") != _TOOL


def _editor_texts(tool_file: Path, *keys: str) -> list[str]:
    """Return the editor's text when each of the tool's ``keys`` lines is opened."""

    async def texts() -> list[str]:
        app = SettingsApp(load_doc(), [_tool(tool_file)])
        seen = []
        async with app.run_test() as pilot:
            for key in keys:
                await _at(pilot, "cline-hooks", key)
                await pilot.press("enter")
                seen.append(app.query_one("#editor", Input).value)
                await pilot.press("escape")
        return seen

    return asyncio.run(texts())


def test_a_list_input_shows_its_items_as_toml(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text(
        'flags = [true, false]\nmarkers = ["a,b", "c"]\n', encoding="utf-8"
    )

    assert _editor_texts(tool_file, "flags", "markers") == [
        "true, false",
        '["a,b", "c"]',
    ]


def test_a_list_input_keeps_its_credentials(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, _TOOL)
    tool_file = tmp_path / "config.toml"
    tool_file.write_text(
        'markers = ["https://h/x?token=abc", "a,b"]\n', encoding="utf-8"
    )

    assert _editor_texts(tool_file, "markers") == ['["https://h/x?token=abc", "a,b"]']


def test_an_own_config_problem_does_not_block_a_tool_save(
    isolated_config_dir: Path, tmp_path: Path
) -> None:
    _write_config(isolated_config_dir, f"{_TOOL}[benchmark]\njobs = 0\n")
    tool_file = tmp_path / "config.toml"

    _edit_tool(tool_file, ("max_memory_mb", "=9"))

    assert tool_file.read_text(encoding="utf-8") == "max_memory_mb = 9\n"
