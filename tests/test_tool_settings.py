"""Tests for reading the settings each installed tool exports."""

from __future__ import annotations

from enum import Enum
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from pydantic import BaseModel, Field, PositiveInt

from llm_prompts.config import tool_settings


class _Settings(BaseModel):
    max_memory_mb: PositiveInt = Field(default=640, description="Memory cap")
    frontend: str = Field(default="pi", description="Hook frontend")
    data_dir: Path | None = Field(default=None, description="State folder")
    enabled: bool = Field(default=False, description="Turn it on")
    markers: list[str] = Field(default=[], description="Markers")
    limits: dict[str, int] = Field(default={}, description="Per repo")


class _EntryPoint(NamedTuple):
    name: str
    export: Any

    def load(self) -> Any:
        return self.export


def _install(
    monkeypatch: pytest.MonkeyPatch, points: list[_EntryPoint], installed: set[str]
) -> None:
    monkeypatch.setattr(
        tool_settings,
        "entry_points",
        lambda group: points if group == "llm_prompts.settings" else [],
    )

    def distribution(name: str) -> object:
        if name not in installed:
            raise PackageNotFoundError(name)
        return object()

    monkeypatch.setattr(tool_settings, "distribution", distribution)


def _export(path: Path, model: type[BaseModel] = _Settings) -> _EntryPoint:
    return _EntryPoint(
        "cline-hooks",
        lambda: {"config_file": str(path), "schema": model.model_json_schema()},
    )


def test_report_shows_each_scalar_setting_from_the_tools_own_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    path.write_text('frontend = "claude"\n', encoding="utf-8")
    _install(monkeypatch, [_export(path)], {"cline-hooks"})

    assert tool_settings.report(tool_settings.load_tools()) == [
        "",
        f"cline-hooks: {path}",
        "  max_memory_mb = 640 (default)  # Memory cap",
        '  frontend = "claude"  # Hook frontend',
        "  data_dir = unset (default)  # State folder",
        "  enabled = false (default)  # Turn it on",
        "  markers = [] (default)  # Markers",
        "  limits = {} (default), not editable here  # Per repo",
    ]


def test_a_new_schema_field_shows_without_a_change_here(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Newer(_Settings):
        retries: int = Field(default=3, description="Retry count")

    _install(monkeypatch, [_export(tmp_path / "config.toml", Newer)], {"cline-hooks"})

    assert "  retries = 3 (default)  # Retry count" in tool_settings.report(
        tool_settings.load_tools()
    )


def _broken() -> Any:
    raise RuntimeError("old export")


def _exits() -> Any:
    raise SystemExit(2)


def _relative() -> Any:
    return {"config_file": "config.toml", "schema": _Settings.model_json_schema()}


@pytest.mark.parametrize(
    "points",
    [
        [],
        [_EntryPoint("cline-hooks", _broken)],
        [_EntryPoint("cline-hooks", _exits)],
        [_EntryPoint("cline-hooks", _relative)],
    ],
)
def test_a_tool_without_a_working_export_asks_for_an_update(
    monkeypatch: pytest.MonkeyPatch, points: list[_EntryPoint]
) -> None:
    _install(monkeypatch, points, {"cline-hooks"})

    assert tool_settings.report(tool_settings.load_tools()) == [
        "",
        "cline-hooks: update it to show its settings",
    ]


def test_a_tool_that_is_not_installed_is_left_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install(monkeypatch, [], set())

    assert tool_settings.load_tools() == []


def test_an_unreadable_tool_file_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[oops", encoding="utf-8")
    _install(monkeypatch, [_export(path)], {"cline-hooks"})

    assert tool_settings.report(tool_settings.load_tools()) == [
        "",
        f"cline-hooks: {path} is not valid TOML",
    ]


def _setting(key: str) -> tool_settings.ToolSetting:
    return next(
        s
        for s in tool_settings.scalar_settings(_Settings.model_json_schema())
        if s.key == key
    )


@pytest.mark.parametrize(
    ("key", "text", "value"),
    [
        ("max_memory_mb", "700", 700),
        ("frontend", "codex", "codex"),
        ("data_dir", "/x", "/x"),
    ],
)
def test_a_typed_value_is_parsed_to_its_schema_type(
    key: str, text: str, value: object
) -> None:
    assert _setting(key).parse(text) == value


@pytest.mark.parametrize("text", ["lots", "0", "1.5"])
def test_a_value_the_schema_rejects_raises(text: str) -> None:
    with pytest.raises(ValueError, match="max_memory_mb"):
        _setting("max_memory_mb").parse(text)


def test_a_credential_in_a_tool_value_is_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    path.write_text('frontend = "https://user:hunter2@example.com"\n', encoding="utf-8")
    _install(monkeypatch, [_export(path)], {"cline-hooks"})

    assert "hunter2" not in "\n".join(tool_settings.report(tool_settings.load_tools()))


def test_a_tool_file_that_cannot_be_read_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install(monkeypatch, [_export(tmp_path)], {"cline-hooks"})

    assert tool_settings.report(tool_settings.load_tools()) == [
        "",
        f"cline-hooks: {tmp_path} cannot be read",
    ]


class _Color(Enum):
    RED = "red"
    BLUE = "blue"


class _Rich(BaseModel):
    color: _Color = Field(default=_Color.RED, description="Colour")
    shade: _Color | None = None
    name: str = Field(default="a", pattern="^[a-z]+$", min_length=1, max_length=3)
    step: int = Field(default=2, multiple_of=2)
    ports: list[int] = Field(default=[1])
    tags: list[str] = Field(default=["a"], min_length=1, max_length=2)
    unique: set[str] = set()
    ratio: float = Field(default=0.1, multiple_of=0.1)
    mixed: int | str = 1


def _rich(key: str) -> tool_settings.ToolSetting:
    return next(
        s
        for s in tool_settings.scalar_settings(_Rich.model_json_schema())
        if s.key == key
    )


@pytest.mark.parametrize(
    ("key", "text", "value"),
    [
        ("color", "blue", "blue"),
        ("shade", "red", "red"),
        ("name", "abc", "abc"),
        ("step", "4", 4),
        ("ports", "1, 2,3", [1, 2, 3]),
        ("ports", "", []),
        ("ports", "[1, 2]", [1, 2]),
        ("tags", '["a,b", "c"]', ["a,b", "c"]),
        ("ratio", "0.3", 0.3),
        ("enabled", "true", True),
    ],
)
def test_an_enum_list_or_bool_value_is_parsed(
    key: str, text: str, value: object
) -> None:
    setting = _setting(key) if key == "enabled" else _rich(key)
    assert setting.parse(text) == value


@pytest.mark.parametrize(
    ("key", "text"),
    [
        ("color", "green"),
        ("name", "ABC"),
        ("name", "abcd"),
        ("step", "3"),
        ("ports", "1,x"),
        ("ports", "[1, x]"),
        ("tags", "[]"),
        ("tags", "a, b, c"),
        ("unique", "a, a"),
        ("ratio", "0.25"),
        ("enabled", "yes"),
    ],
)
def test_a_value_outside_the_schema_rules_raises(key: str, text: str) -> None:
    setting = _setting(key) if key == "enabled" else _rich(key)
    with pytest.raises(ValueError, match=key):
        setting.parse(text)


def test_a_field_of_several_types_is_shown_but_not_editable() -> None:
    assert not _rich("mixed").editable
    assert _rich("ports").editable


@pytest.mark.parametrize(
    ("key", "value", "problem"),
    [
        ("enabled", "false", "enabled must be boolean"),
        ("enabled", 1, "enabled must be boolean"),
        ("max_memory_mb", True, "max_memory_mb must be integer"),
        ("max_memory_mb", 0, "max_memory_mb is out of range"),
        ("enabled", False, None),
        ("markers", ["a"], None),
    ],
)
def test_a_file_value_is_checked_strictly(
    key: str, value: object, problem: str | None
) -> None:
    assert _setting(key).problem(value) == problem


def test_a_file_list_longer_than_its_schema_allows_is_invalid() -> None:
    assert _rich("tags").problem(["a", "b", "c"]) == "tags is out of range"


def test_a_pattern_python_cannot_compile_is_left_unchecked() -> None:
    setting = tool_settings.ToolSetting("k", "string", None, "", {"pattern": "(?<x"})
    assert setting.parse("y") == "y"


def test_a_list_of_tables_is_shown_on_one_line() -> None:
    assert tool_settings.shown([{"a": 1, "b": "x"}]) == '[{a = 1, b = "x"}]'


def test_the_report_marks_a_file_value_its_schema_rejects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    path.write_text('enabled = "false"\n', encoding="utf-8")
    _install(monkeypatch, [_export(path)], {"cline-hooks"})

    assert (
        '  enabled = "false" (invalid: enabled must be boolean)  # Turn it on'
        in tool_settings.report(tool_settings.load_tools())
    )
