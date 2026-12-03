"""Tests for reading the settings each installed tool exports."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from pathlib import Path
from typing import Any, NamedTuple

import pytest
from pydantic import BaseModel, Field, PositiveInt

from llm_prompts import tool_settings


class _Settings(BaseModel):
    max_memory_mb: PositiveInt = Field(default=640, description="Memory cap")
    frontend: str = Field(default="pi", description="Hook frontend")
    data_dir: Path | None = Field(default=None, description="State folder")
    enabled: bool = Field(default=False, description="Turn it on")
    markers: list[str] = Field(default=[], description="Not a scalar")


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


@pytest.mark.parametrize("points", [[], [_EntryPoint("cline-hooks", _broken)]])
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
