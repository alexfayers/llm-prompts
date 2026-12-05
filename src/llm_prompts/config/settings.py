"""The settings command: show and check the config file."""

from __future__ import annotations

import subprocess
import sys
from typing import Any, NamedTuple

from .. import telemetry_core
from ..common.exit_reason import ExitReason
from ..guards.review_limit import DEFAULT_LIMIT
from ..tools.setup import (
    config_errors,
    config_path,
    read_config,
    redact_credentials,
)

DEFAULT_JOBS = 4


def at_least_one(name: str, value: int) -> int:
    """Return ``value``, or raise ValueError naming ``name`` when it is not an int of at least 1."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be at least 1, got {value}")
    return value


class Setting(NamedTuple):
    """One scalar config key, the value used when the file leaves it out, what it does, and whether installed prompts read it."""

    table: str
    key: str
    default: bool | int | float
    description: str
    rendered: bool = False


SETTINGS = (
    Setting(
        "update",
        "auto",
        True,
        "Run llm-prompts update in the background at session start.",
    ),
    Setting("telemetry", "enabled", True, "Send anonymous usage events."),
    Setting(
        "reviews",
        "max_in_flight",
        DEFAULT_LIMIT,
        "Block gh pr create once you have this many open PRs in a repo.",
    ),
    Setting("benchmark", "jobs", DEFAULT_JOBS, "Benchmark cells to run in parallel."),
    Setting(
        "output",
        "no_yap",
        False,
        "Turn on the no-yap skill in every session.",
        rendered=True,
    ),
    Setting(
        "quality",
        "enabled",
        False,
        "Check LLM-written code against the code rules in repos created after you turn this on, and in repos listed true under [quality.repos].",
    ),
    Setting(
        "quality",
        "agent_gate",
        False,
        "Block git push while the branch's changes have code-quality findings.",
    ),
    Setting(
        "quality",
        "max_file_lines",
        400,
        "Longest file the code-quality checks allow in changed code.",
    ),
    Setting(
        "quality",
        "max_function_size",
        50,
        "Largest function the code-quality checks allow where the repo sets no limit. Lines for JavaScript and TypeScript, statements for Python.",
    ),
    Setting(
        "quality",
        "max_complexity",
        10,
        "Highest cyclomatic complexity the code-quality checks allow where the repo sets no limit.",
    ),
    Setting(
        "quality",
        "max_test_ratio",
        3,
        "Most changed test lines the code-quality checks allow for each changed source line.",
    ),
    Setting(
        "quality",
        "min_test_ratio_lines",
        10,
        "Fewest source lines a change must add before the code-quality checks apply max_test_ratio.",
    ),
    Setting(
        "work",
        "max_in_flight",
        3,
        "Asks a pi session works on at once. It queues the rest.",
        rendered=True,
    ),
    Setting(
        "afk",
        "limit_factor",
        1.0,
        "Number to multiply the fork and review limits by while a pi session is AFK, rounded down to at least 1. Above 1 raises the limits and below 1 lowers them.",
        rendered=True,
    ),
    Setting(
        "maintenance",
        "enabled",
        False,
        "Turn on maintenance mode for the lead of every session: handle every PR watch, run retrospectives and look for improvements to the agent setup.",
        rendered=True,
    ),
    Setting(
        "pi",
        "claude_plugin_skills",
        True,
        "Add the skills of enabled Claude Code plugins to pi's skills setting. Turn it off when an extension adds them only where they apply.",
    ),
    Setting(
        "claude",
        "mods",
        False,
        "Install the fai mods plugin into Claude Code. Needs Claude Code 2.1.287 or newer.",
        rendered=True,
    ),
)


def configured(name: str) -> bool | int | float:
    """Return a setting's value from the config file, or its default when the file leaves it out.

    Args:
        name: The setting as ``table.key``.

    Raises:
        KeyError: When no setting has that name.
    """
    setting = {f"{s.table}.{s.key}": s for s in SETTINGS}[name]
    table = read_config().get(setting.table)
    return (
        table.get(setting.key, setting.default)
        if isinstance(table, dict)
        else setting.default
    )


def parse_value(setting: Setting, text: str) -> int | float:
    """Return ``text`` as the number ``setting`` takes.

    Raises:
        ValueError: When the text is not that kind of number.
    """
    whole = type(setting.default) is int
    try:
        return int(text) if whole else float(text)
    except ValueError:
        kind = "whole number" if whole else "number"
        raise ValueError(f"{setting.table}.{setting.key} must be a {kind}") from None


def _toml_value(value: Any) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def _entries(title: str, entries: Any) -> list[str]:
    if not isinstance(entries, list) or not entries:
        return [f"{title}: none"]
    return [f"{title}:"] + [
        redact_credentials(
            f"  {entry.get('name')}  {entry.get('source')}"
            if isinstance(entry, dict)
            else f"  {entry!r}"
        )
        for entry in entries
    ]


def report(config: dict[str, Any]) -> list[str]:
    """Return the lines that show a parsed config's tools, plugins and settings, and the telemetry install id."""
    lines = [
        f"Config: {config_path()}",
        "",
        *_entries("Tools", config.get("tools")),
        *_entries("Plugins", config.get("plugins")),
        "",
    ]
    for setting in SETTINGS:
        table = config.get(setting.table)
        table = table if isinstance(table, dict) else {}
        name = f"{setting.table}.{setting.key}"
        if setting.key in table:
            lines.append(f"{name} = {_toml_value(table[setting.key])}")
        else:
            lines.append(f"{name} = {_toml_value(setting.default)} (default)")
        if name == "reviews.max_in_flight" and isinstance(table.get("repos"), dict):
            lines.extend(
                f"reviews.repos.{scope} = {_toml_value(limit)}"
                for scope, limit in table["repos"].items()
            )
    return [
        *lines,
        "",
        f"Telemetry install id: {telemetry_core.install_id() or 'none'}",
    ]


COUNTS = ("benchmark.jobs", "work.max_in_flight")


def _count_errors(config: dict[str, Any]) -> list[str]:
    errors = []
    for name in COUNTS:
        table_name, key = name.split(".")
        if table_name not in config:
            continue
        table = config[table_name]
        if not isinstance(table, dict):
            errors.append(f"[{table_name}] must be a table")
        elif key in table:
            try:
                at_least_one(name, table[key])
            except ValueError as error:
                errors.append(str(error))
    return errors


def _afk_factor_errors(config: dict[str, Any]) -> list[str]:
    table = config.get("afk")
    if not isinstance(table, dict) or "limit_factor" not in table:
        return []
    factor = table["limit_factor"]
    if isinstance(factor, bool) or not isinstance(factor, (int, float)) or factor <= 0:
        return [f"afk.limit_factor must be a number above 0, got {factor}"]
    return []


def config_problems(config: dict[str, Any]) -> list[str]:
    """Return every problem in a parsed config that the settings command reports."""
    return config_errors(config) + _count_errors(config) + _afk_factor_errors(config)


def _has_terminal() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _apply(changed_tables: set[str]) -> None:
    """Run ``setup`` for changed tools, then ``update`` for changed tools or plugins.

    Raises:
        ExitReason: ``other`` when a command fails.
    """
    commands = ["setup"] if "tools" in changed_tables else []
    if changed_tables:
        commands.append("update")
    for command in commands:
        if subprocess.run([sys.argv[0], command], check=False).returncode:
            raise ExitReason("other", f"`llm-prompts {command}` failed.")
        print(f"Ran `llm-prompts {command}`.")


def run(*, check: bool) -> None:
    """Open the settings editor in a terminal, or print the config, each tool's settings and the config's errors.

    Args:
        check: Print the config even in a terminal.

    Raises:
        ExitReason: ``config_invalid`` when the config has errors or is not
            valid TOML.
    """
    from . import tool_settings

    if not check and _has_terminal():
        from .edit import load_doc
        from .settings_app import SettingsApp

        app = SettingsApp(load_doc(), tool_settings.load_tools())
        if app.run(inline=True):
            _apply(app.changed_tables)
        return
    config = read_config()
    print("\n".join(report(config) + tool_settings.report(tool_settings.load_tools())))
    errors = config_problems(config)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        raise ExitReason("config_invalid")
