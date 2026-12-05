"""Read the settings each installed tool exports, with their values from the tool's own config file."""

from __future__ import annotations

import math
import re
import tomllib
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, distribution, entry_points
from pathlib import Path
from typing import Any, NamedTuple

import tomlkit

from ..telemetry_core import DEPENDENCIES
from ..tools.setup import redact_credentials

GROUP = "llm_prompts.settings"
_TYPES = ("boolean", "integer", "number", "string")


class ToolSetting(NamedTuple):
    """One top-level setting of a tool's schema.

    ``kind`` is a JSON schema scalar type, or ``array`` of ``item_kind`` scalars. An empty ``kind`` marks a setting
    this editor cannot edit, such as a table or a field of several types.
    """

    key: str
    kind: str
    default: Any
    description: str
    rules: dict[str, Any]
    item_kind: str = ""

    @property
    def editable(self) -> bool:
        """Whether the editor can edit this setting."""
        return bool(self.kind)

    def _scalar(self, text: str, kind: str, rules: dict[str, Any]) -> Any:
        parsers: dict[str, Callable[[str], Any]] = {
            "integer": int,
            "number": lambda t: int(t) if t.lstrip("-").isdigit() else float(t),
            "boolean": {"true": True, "false": False}.__getitem__,
        }
        try:
            value = parsers.get(kind, str)(text)
        except (KeyError, ValueError):
            raise ValueError(f"{self.key} must be {kind}") from None
        self._check(value, rules)
        return value

    def _check(self, value: Any, rules: dict[str, Any]) -> None:
        if (
            ("enum" in rules and value not in rules["enum"])
            or ("minimum" in rules and value < rules["minimum"])
            or ("maximum" in rules and value > rules["maximum"])
            or ("exclusiveMinimum" in rules and value <= rules["exclusiveMinimum"])
            or ("exclusiveMaximum" in rules and value >= rules["exclusiveMaximum"])
            or ("multipleOf" in rules and not _multiple(value, rules["multipleOf"]))
            or ("minLength" in rules and len(value) < rules["minLength"])
            or ("maxLength" in rules and len(value) > rules["maxLength"])
            or ("pattern" in rules and not _matches(rules["pattern"], value))
            or ("minItems" in rules and len(value) < rules["minItems"])
            or ("maxItems" in rules and len(value) > rules["maxItems"])
            or (rules.get("uniqueItems") and len(set(value)) < len(value))
        ):
            raise ValueError(f"{self.key} is out of range")

    def parse(self, text: str) -> Any:
        """Return ``text`` as this setting's type, with an array given as a TOML array or comma-separated items.

        Raises:
            ValueError: When the schema does not allow the value.
        """
        if self.kind != "array":
            return self._scalar(text, self.kind, self.rules)
        if text.startswith("["):
            try:
                value = tomllib.loads(f"value = {text}")["value"]
            except tomllib.TOMLDecodeError:
                raise ValueError(f"{self.key} must be a TOML array") from None
            if problem := self.problem(value):
                raise ValueError(problem)
            return value
        items = self.rules.get("items", {})
        value = [
            self._scalar(item.strip(), self.item_kind, items)
            for item in text.split(",")
            if item.strip()
        ]
        self._check(value, self.rules)
        return value

    def problem(self, value: Any) -> str | None:
        """Return why the schema rejects ``value`` read from the tool's file, or None when it allows it."""
        if not self.editable:
            return None
        kind, rules = self.kind, self.rules
        values = [value]
        if kind == "array":
            if not isinstance(value, list):
                return f"{self.key} must be array"
            kind, rules, values = self.item_kind, self.rules.get("items", {}), value
        for item in values:
            if not isinstance(item, _PYTHON_TYPES[kind]) or (
                kind != "boolean" and isinstance(item, bool)
            ):
                return f"{self.key} must be {kind}"
            try:
                self._check(item, rules)
            except ValueError as error:
                return str(error)
        try:
            if self.kind == "array":
                self._check(value, self.rules)
        except ValueError as error:
            return str(error)
        return None


def _multiple(value: float, step: float) -> bool:
    ratio = value / step
    return math.isclose(ratio, round(ratio))


def _matches(pattern: str, value: str) -> bool:
    """Return whether ``value`` matches ``pattern``, or True when Python cannot compile the pattern."""
    try:
        return re.search(pattern, value) is not None
    except re.error:
        return True


_PYTHON_TYPES: dict[str, type | tuple[type, ...]] = {
    "boolean": bool,
    "integer": int,
    "number": (int, float),
    "string": str,
}


class Tool(NamedTuple):
    """A tool's config file and its settings."""

    name: str
    config_file: Path
    settings: tuple[ToolSetting, ...]


def _resolved(schema: dict[str, Any], prop: dict[str, Any]) -> dict[str, Any]:
    """Return ``prop`` with a local ``$ref`` or a one-item ``allOf`` merged in."""
    if len(prop.get("allOf", [])) == 1:
        prop = {**prop["allOf"][0], **{k: v for k, v in prop.items() if k != "allOf"}}
    ref = prop.get("$ref", "")
    if ref.startswith("#/$defs/"):
        target = schema.get("$defs", {}).get(ref.removeprefix("#/$defs/"))
        if isinstance(target, dict):
            prop = {**target, **{k: v for k, v in prop.items() if k != "$ref"}}
    return prop


def _scalar_options(
    schema: dict[str, Any], prop: dict[str, Any]
) -> dict[str, Any] | None:
    """Return the one non-null option of ``prop`` when it is a scalar or an array of scalars, else None."""
    options = [_resolved(schema, o) for o in prop.get("anyOf", [prop])]
    kept = [o for o in options if o.get("type") != "null"]
    if len(kept) != 1 or "$ref" in kept[0] or "const" in kept[0]:
        return None
    option = kept[0]
    if option.get("type") in _TYPES:
        return option
    items = _resolved(schema, option.get("items", {}))
    if option.get("type") == "array" and items.get("type") in _TYPES:
        return {**option, "items": items}
    return None


def scalar_settings(schema: dict[str, Any]) -> tuple[ToolSetting, ...]:
    """Return every top-level setting of ``schema``, marking those that are not a scalar or an array of scalars."""
    found = []
    for key, raw in schema.get("properties", {}).items():
        prop = _resolved(schema, raw)
        option = _scalar_options(schema, prop)
        rules = (
            {}
            if option is None
            else {**option, **prop, "items": option.get("items", {})}
        )
        found.append(
            ToolSetting(
                key,
                "" if option is None else option["type"],
                prop.get("default"),
                prop.get("description", ""),
                rules,
                "" if option is None else option.get("items", {}).get("type", ""),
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
            config_file = Path(export["config_file"])
            if not config_file.is_absolute():
                raise ValueError(config_file)
            tools.append(Tool(name, config_file, scalar_settings(export["schema"])))
        except KeyboardInterrupt:
            raise
        except BaseException:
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
    if value is None:
        return "unset"
    return redact_credentials(toml_text(value))


def toml_text(value: Any) -> str:
    """Return ``value`` as one-line TOML text, credentials included."""
    return str(tomlkit.item(_inline(value)).as_string())


def _inline(value: Any) -> Any:
    """Return ``value`` with every table and array as its one-line TOML form."""
    if isinstance(value, dict):
        table = tomlkit.inline_table()
        table.update({key: _inline(item) for key, item in value.items()})
        return table
    if isinstance(value, list):
        array = tomlkit.array()
        array.extend(_inline(item) for item in value)
        return array
    return value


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
            lines.append(
                f"  {setting.key} = {value_text(setting, values)}{_note(setting)}"
            )
    return lines


def value_text(setting: ToolSetting, values: dict[str, Any]) -> str:
    """Return the setting's value in ``values`` or its default, marked invalid or not editable where so."""
    if setting.key not in values:
        text = f"{shown(setting.default)} (default)"
    else:
        problem = setting.problem(values[setting.key])
        text = shown(values[setting.key]) + (
            f" (invalid: {problem})" if problem else ""
        )
    return text if setting.editable else f"{text}, not editable here"


def _note(setting: ToolSetting) -> str:
    return f"  # {setting.description}" if setting.description else ""
