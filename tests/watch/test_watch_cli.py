"""Tests for the watch command line."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from conftest import FakeSubprocess, run_cli

from llm_prompts.watch.sources.command import CommandSource


def test_cli_exits_0_when_the_command_succeeds(
    fake_subprocess: FakeSubprocess,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_subprocess.on("test")

    assert run_cli(monkeypatch, "cmd", "--until", "ok", "--", "test", "-f", "flag") == 0
    assert capsys.readouterr().out == "cmd test: ok (exit=0)\n"


def test_cli_exits_124_on_timeout(
    fake_subprocess: FakeSubprocess,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_subprocess.on("test", returncode=1)

    argv = ("cmd", "--until", "ok", "--timeout", "0", "--", "test", "-f", "x")

    assert run_cli(monkeypatch, *argv) == 124
    assert capsys.readouterr().out.startswith("cmd test: timeout (exit=1 ")


def test_cli_limits_each_command_run_to_the_timeout(
    fake_subprocess: FakeSubprocess, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_subprocess.on("tool")

    argv = ("cmd", "--until", "ok", "--interval", "1", "--timeout", "60", "--", "tool")

    assert run_cli(monkeypatch, *argv) == 0
    assert fake_subprocess.calls[0][1]["timeout"] == 60


def test_cli_exits_0_when_the_output_changes(
    fake_subprocess: FakeSubprocess,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_subprocess.on("cat", stdout=["one", "two"])

    argv = ("cmd", "--until", "update", "--interval", "0", "--", "cat", "flag")

    assert run_cli(monkeypatch, *argv) == 0
    assert capsys.readouterr().out.startswith("cmd cat: update (sha=")


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (FileNotFoundError("secret/path"), "watch: Command not found: tool\n"),
        (
            ZeroDivisionError("boom"),
            "watch: unexpected error: ZeroDivisionError: boom\n",
        ),
    ],
)
def test_cli_exits_1_with_a_fixed_message_on_error(
    fake_subprocess: FakeSubprocess,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: Exception,
    message: str,
) -> None:
    fake_subprocess.on("tool", side_effect=error)

    assert run_cli(monkeypatch, "cmd", "--until", "ok", "--", "tool") == 1
    assert capsys.readouterr().err == message


def test_cli_runs_a_source_an_installed_package_provides(
    fake_subprocess: FakeSubprocess, monkeypatch: pytest.MonkeyPatch
) -> None:
    class PluginSource(CommandSource):
        name = "plugin-cmd"

    monkeypatch.setattr(
        "llm_prompts.watch.core.registry.entry_points",
        lambda group: [SimpleNamespace(load=lambda: PluginSource)],
    )
    fake_subprocess.on("test")

    assert run_cli(monkeypatch, "plugin-cmd", "--until", "ok", "--", "test") == 0


def test_cli_exits_1_when_a_field_never_takes_the_value(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli(monkeypatch, "gh-pr", "1", "--until", "ci=failure") == 1
    assert capsys.readouterr().err == (
        "watch: ci takes pass, fail, cancelled, pending, approval or none, not 'failure'.\n"
    )


def test_cli_help_lists_the_values_each_field_takes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        run_cli(monkeypatch, "gh-pr", "--help")

    assert "ci takes pass, fail, cancelled, pending, approval or none" in " ".join(
        capsys.readouterr().out.split()
    )


def test_cli_gh_issue_filters_need_a_repo_to_list_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(SystemExit, match="need --repo"):
        run_cli(monkeypatch, "gh-issue", "--assignee", "@me", "--until", "closed")


def test_cli_exits_1_on_a_value_a_field_never_takes_before_any_pr_is_found(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ("gh-pr", "--author", "@me", "--repo", "o/r", "--follow")

    assert run_cli(monkeypatch, *argv, "--until", "ci=failure") == 1
    assert capsys.readouterr().err == (
        "watch: ci takes pass, fail, cancelled, pending, approval or none, not 'failure'.\n"
    )


def test_cli_json_prints_each_match_as_one_json_object(
    fake_subprocess: FakeSubprocess,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_subprocess.on("test", stdout=json.dumps({"note": "two words\nnext line"}))

    assert run_cli(monkeypatch, "cmd", "--until", "ok", "--json", "--", "test") == 0
    match = json.loads(capsys.readouterr().out)
    assert (match["source"], match["condition"]) == ("cmd test", "ok")
    assert match["fields"]["exit"] == "0"
    assert match["fields"]["note"] == "two words\nnext line"
