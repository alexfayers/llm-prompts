"""Read the settings each installed tool exports, with their values from the tool's own config file."""

from __future__ import annotations

import tomllib
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, distribution, entry_points
from pathlib import Path
from typing import Any, NamedTuple

import tomlkit

from .setup import redact_credentials
from .telemetry_core import DEPENDENCIES

GROUP = "llm_prompts.settings"
_TYPES = ("boolean", "integer", "number", "string")


class ToolSetting(NamedTuple):
    """One scalar setting of a tool's schema."""

    key: str
    kind: str
    default: Any
    description: str
    rules: dict[str, Any]

    def parse(self, text: str) -> Any:
        """Return ``text`` as this setting's type.

        Raises:
            ValueError: When the schema does not allow the value.
        """
        parsers: dict[str, Callable[[str], Any]] = {
            "integer": int,
            "number": lambda t: int(t) if t.lstrip("-").isdigit() else float(t),
            "boolean": {"true": True, "false": False}.__getitem__,
        }
        try:
            value = parsers.get(self.kind, str)(text)
        except (KeyError, ValueError):
            raise ValueError(f"{self.key} must be {self.kind}") from None
        rules = self.rules
        if (
            ("enum" in rules and value not in rules["enum"])
            or ("minimum" in rules and value < rules["minimum"])
            or ("maximum" in rules and value > rules["maximum"])
            or ("exclusiveMinimum" in rules and value <= rules["exclusiveMinimum"])
            or ("exclusiveMaximum" in rules and value >= rules["exclusiveMaximum"])
        ):
            raise ValueError(f"{self.key} is out of range")
        return value


class Tool(NamedTuple):
    """A tool's config file and its scalar settings."""

    name: str
    config_file: Path
    settings: tuple[ToolSetting, ...]


def scalar_settings(schema: dict[str, Any]) -> tuple[ToolSetting, ...]:
    """Return the top-level settings of ``schema`` that hold one boolean, number or string, or null."""
    # shortcut: nested tables and lists are left out. Add them once a tool's schema has one worth editing here.
    found = []
    for key, prop in schema.get("properties", {}).items():
        options = prop.get("anyOf", [prop])
        scalars = [o for o in options if o.get("type") in _TYPES]
        if len(scalars) == 1 and all(
            o is scalars[0] or o.get("type") == "null" for o in options
        ):
            found.append(
                ToolSetting(
                    key,
                    scalars[0]["type"],
                    prop.get("default"),
                    prop.get("description", ""),
                    {**scalars[0], **prop},
                )
            )
    return tuple(found)


def _installed(name: str) -> bool:
    try:
        distribution(name)
    except PackageNotFoundError:
        return False
    return True


def load_tools() -> list[Tool | str]:
    """Return each installed tool's settings, or a line asking to update a tool that exports none."""
    points = {point.name: point for point in entry_points(group=GROUP)}
    tools: list[Tool | str] = []
    for name in sorted(set(points) | {n for n in DEPENDENCIES if _installed(n)}):
        try:
            export = points[name].load()()
            tools.append(
                Tool(
                    name, Path(export["config_file"]), scalar_settings(export["schema"])
                )
            )
        except Exception:
            tools.append(f"{name}: update it to show its settings")
    return tools


def read_values(tool: Tool) -> dict[str, Any]:
    """Return the tool's config file as a dict, or an empty one when it does not exist.

    Raises:
        ValueError: When the file cannot be read or is not valid TOML.
    """
    try:
        return tomllib.loads(tool.config_file.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError:
        raise ValueError(f"{tool.name}: {tool.config_file} is not valid TOML") from None
    except (OSError, UnicodeDecodeError):
        raise ValueError(f"{tool.name}: {tool.config_file} cannot be read") from None


def shown(value: Any) -> str:
    """Return ``value`` as TOML text with credentials hidden, or ``unset`` for None."""
    return (
        "unset"
        if value is None
        else redact_credentials(tomlkit.item(value).as_string())
    )


def report(tools: list[Tool | str]) -> list[str]:
    """Return the lines that show each tool's settings, marking defaults."""
    lines: list[str] = []
    for tool in tools:
        lines.append("")
        if isinstance(tool, str):
            lines.append(tool)
            continue
        try:
            values = read_values(tool)
        except ValueError as error:
            lines.append(str(error))
            continue
        lines.append(f"{tool.name}: {tool.config_file}")
        for setting in tool.settings:
            text = (
                shown(values[setting.key])
                if setting.key in values
                else f"{shown(setting.default)} (default)"
            )
            note = f"  # {setting.description}" if setting.description else ""
            lines.append(f"  {setting.key} = {text}{note}")
    return lines
