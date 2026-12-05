"""Tests for the settings command."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from conftest import FakeSubprocess, run_capturing_exit

from llm_prompts import telemetry_core
from llm_prompts.cli import main
from llm_prompts.config import tool_settings


@pytest.fixture(autouse=True)
def _no_tool_exports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool_settings, "load_tools", list)


def _run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int | str | None:
    monkeypatch.setattr(sys, "argv", ["llm-prompts", "settings", *args])
    return run_capturing_exit(main)


def _write_config(config_dir: Path, text: str) -> None:
    (config_dir / "config.toml").write_text(text, encoding="utf-8")


def test_check_prints_values_with_defaults(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "llm-prompts"\nsource = "https://github.com/example/a.git"\n'
        '[update]\nauto = false\n[reviews.repos]\n"example/a" = 2\n'
        '[pi]\nruntime = "node"\n[work.repos]\n"example/b" = 9\n',
    )

    assert _run(monkeypatch, "--check") in (None, 0)

    out = capsys.readouterr().out
    assert out == (
        f"Config: {isolated_config_dir / 'config.toml'}\n"
        "\n"
        "Tools:\n"
        "  llm-prompts  https://github.com/example/a.git\n"
        "Plugins: none\n"
        "\n"
        "update.auto = false\n"
        "telemetry.enabled = true (default)\n"
        "reviews.max_in_flight = 5 (default)\n"
        "reviews.repos.example/a = 2\n"
        "benchmark.jobs = 4 (default)\n"
        "output.no_yap = false (default)\n"
        "quality.enabled = false (default)\n"
        "quality.agent_gate = false (default)\n"
        "quality.max_file_lines = 400 (default)\n"
        "quality.max_function_size = 50 (default)\n"
        "quality.max_complexity = 10 (default)\n"
        "quality.max_test_ratio = 3 (default)\n"
        "quality.min_test_ratio_lines = 10 (default)\n"
        "work.max_in_flight = 3 (default)\n"
        "afk.limit_factor = 1.0 (default)\n"
        "maintenance.enabled = false (default)\n"
        "pi.claude_plugin_skills = true (default)\n"
        "claude.mods = false (default)\n"
        "\n"
        "Telemetry install id: none\n"
    )


def test_check_prints_each_tools_settings_after_its_own(
    isolated_config_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, "[update]\nauto = true\n")
    tool_file = tmp_path / "config.toml"
    tool_file.write_text("port = 9000\n", encoding="utf-8")
    schema = {"properties": {"port": {"default": 8000, "type": "integer"}}}
    monkeypatch.setattr(
        tool_settings,
        "load_tools",
        lambda: [
            tool_settings.Tool(
                "mcp-memory", tool_file, tool_settings.scalar_settings(schema)
            ),
            "cline-hooks: update it to show its settings",
        ],
    )

    _run(monkeypatch, "--check")

    assert capsys.readouterr().out.endswith(
        "\nTelemetry install id: none\n"
        f"\nmcp-memory: {tool_file}\n  port = 9000\n"
        "\ncline-hooks: update it to show its settings\n"
    )


def test_check_prints_the_telemetry_install_id(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, "[update]\nauto = true\n")
    telemetry_core.update_state(install_id="example-install-id")

    _run(monkeypatch, "--check")

    assert capsys.readouterr().out.endswith(
        "\nTelemetry install id: example-install-id\n"
    )


def test_check_lists_errors_and_exits_nonzero(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, "[update]\nauto = true\n")

    assert _run(monkeypatch, "--check") == 1

    captured = capsys.readouterr()
    assert "Tools: none\n" in captured.out
    assert captured.err == "Config must contain at least one [[tools]] entry.\n"


def test_check_reports_a_missing_config(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _run(monkeypatch, "--check") == 1

    assert capsys.readouterr().err == (
        "Config must contain at least one [[tools]] entry.\n"
    )


def test_check_reports_invalid_toml(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, "[tools")

    result = _run(monkeypatch, "--check")

    assert isinstance(result, str)
    assert "is not valid TOML" in result


def test_without_a_terminal_it_prints_the_report(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, "[update]\nauto = true\n")

    assert _run(monkeypatch) == 1

    assert capsys.readouterr().out.startswith("Config: ")


def test_check_redacts_credentials_in_sources_and_errors(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "a"\nsource = "https://user:hunter2@example.com/a.git"\n'
        '[[tools]]\nname = "b"\nsource = "ssh://git@example.com/b.git"\n'
        '[[tools]]\nname = "c"\nsource = "https://example.com/c.git?access_token=s3cret"\n'
        '[[plugins]]\nname = "p"\nsource = "ftp://tok3n@example.com/p"\n',
    )

    assert _run(monkeypatch, "--check") == 1

    captured = capsys.readouterr()
    assert "  a  https://<redacted>@example.com/a.git\n" in captured.out
    assert "  b  ssh://git@example.com/b.git\n" in captured.out
    assert "hunter2" not in captured.out + captured.err
    assert "tok3n" not in captured.out + captured.err
    assert "  c  https://example.com/c.git?<redacted>\n" in captured.out
    assert "s3cret" not in captured.out + captured.err
    assert "ftp://<redacted>@example.com/p" in captured.err


def test_check_rejects_a_benchmark_value_that_is_not_a_table(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(
        isolated_config_dir,
        "benchmark = false\n"
        '[[tools]]\nname = "a"\nsource = "https://github.com/example/a.git"\n',
    )

    assert _run(monkeypatch, "--check") == 1

    assert "[benchmark] must be a table" in capsys.readouterr().err


@pytest.mark.parametrize("name", ["benchmark.jobs", "work.max_in_flight"])
@pytest.mark.parametrize("value", ["0", "-1", '"4"', "true"])
def test_check_rejects_a_count_below_one(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    value: str,
) -> None:
    table, key = name.split(".")
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "a"\nsource = "https://github.com/example/a.git"\n'
        f"[{table}]\n{key} = {value}\n",
    )

    assert _run(monkeypatch, "--check") == 1

    assert f"{name} must be at least 1, got" in capsys.readouterr().err


@pytest.mark.parametrize("value", ["0", "-0.5", '"2"', "true"])
def test_check_rejects_an_afk_factor_that_is_not_above_zero(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    value: str,
) -> None:
    _write_config(
        isolated_config_dir,
        '[[tools]]\nname = "a"\nsource = "https://github.com/example/a.git"\n'
        f"[afk]\nlimit_factor = {value}\n",
    )

    assert _run(monkeypatch, "--check") == 1

    assert "afk.limit_factor must be a number above 0" in capsys.readouterr().err


def test_in_a_terminal_it_opens_the_editor(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from llm_prompts.config.settings_app import SettingsApp

    opened: list[tuple[SettingsApp, bool]] = []
    monkeypatch.setattr("llm_prompts.config.settings._has_terminal", lambda: True)
    monkeypatch.setattr(
        SettingsApp, "run", lambda app, inline=False: opened.append((app, inline))
    )

    assert _run(monkeypatch) in (None, 0)

    assert [inline for _, inline in opened] == [True]
    assert capsys.readouterr().out == ""


def test_in_a_terminal_invalid_toml_exits_without_the_editor(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(isolated_config_dir, "[tools")
    monkeypatch.setattr("llm_prompts.config.settings._has_terminal", lambda: True)

    result = _run(monkeypatch)

    assert isinstance(result, str)
    assert "is not valid TOML" in result


@pytest.mark.parametrize(
    ("changed", "commands"),
    [
        ({"tools"}, [["llm-prompts", "setup"], ["llm-prompts", "update"]]),
        ({"plugins"}, [["llm-prompts", "update"]]),
        ({"tools", "plugins"}, [["llm-prompts", "setup"], ["llm-prompts", "update"]]),
    ],
)
def test_saving_changed_tools_or_plugins_installs_them(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fake_subprocess: FakeSubprocess,
    changed: set[str],
    commands: list[list[str]],
) -> None:
    from llm_prompts.config.settings_app import SettingsApp

    def saved(app: SettingsApp, inline: bool = False) -> bool:
        app.changed_tables = changed
        return True

    monkeypatch.setattr("llm_prompts.config.settings._has_terminal", lambda: True)
    monkeypatch.setattr(SettingsApp, "run", saved)

    assert _run(monkeypatch) in (None, 0)

    assert fake_subprocess.commands == commands
    assert capsys.readouterr().out == "".join(
        f"Ran `llm-prompts {argv[1]}`.\n" for argv in commands
    )


def test_a_failed_install_after_saving_exits_with_an_error(
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
) -> None:
    from llm_prompts.config.settings_app import SettingsApp

    def saved(app: SettingsApp, inline: bool = False) -> bool:
        app.changed_tables = {"tools", "plugins"}
        return True

    monkeypatch.setattr("llm_prompts.config.settings._has_terminal", lambda: True)
    monkeypatch.setattr(SettingsApp, "run", saved)
    fake_subprocess.on("llm-prompts", "setup", returncode=1)

    result = _run(monkeypatch)

    assert isinstance(result, str)
    assert "`llm-prompts setup` failed" in result
    assert fake_subprocess.commands == [["llm-prompts", "setup"]]
