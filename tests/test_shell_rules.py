"""Tests for the shell command rules of the guards."""

from __future__ import annotations

import logging

import bashlex  # type: ignore[import-untyped]
import pytest
from cline_hooks.core.plugin import HookResult
from cline_hooks.handlers.commands import check_rules, extract_commands

from llm_prompts.guards.shell_rules import _ERREXIT_NOTE, _PI_VARS, ShellRules
from llm_prompts.render_template import load_vars

ASK_TOOL = load_vars(_PI_VARS)["TOOL_ASK_QUESTION"]


@pytest.fixture
def guards_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turn the guards on."""
    monkeypatch.setenv("CLINE_HOOKS_FRONTEND", "pi")


def corrected(command: str) -> HookResult | None:
    """Return the rules' PreShell result for the shell line."""
    return ShellRules().on_hook(
        "PreShell", logger=logging.getLogger("test"), command=command
    )


def blocks(command: str) -> bool:
    """Report whether the rules block the shell line."""
    commands = extract_commands(bashlex.parse(command))
    return check_rules(commands, ShellRules().command_rules()) is not None


@pytest.mark.usefixtures("guards_on")
class TestShellRules:
    @pytest.mark.parametrize(
        "command",
        [
            "set -o errexit",
            "set -e -o errexit",
            "set -eo errexit",
            "fuser -k 8080/tcp",
            "kill $(lsof -ti:8080)",
            "lsof -ti :8080 | xargs kill",
            "docker compose down -v",
            "docker-compose down --volumes",
            "docker volume rm data",
            "docker volume prune",
        ],
    )
    def test_blocks(self, command: str) -> None:
        assert blocks(command)

    @pytest.mark.parametrize(
        "command",
        [
            "set -e",
            "set -euo pipefail",
            "set -o pipefail",
            "fuser 8080/tcp",
            "lsof -i :8080",
            "kill 123",
            "docker compose down",
            "docker volume ls",
        ],
    )
    def test_allows(self, command: str) -> None:
        assert not blocks(command)

    @pytest.mark.parametrize(
        "command",
        [
            "python3 -c 'import json,sys; print(json.load(sys.stdin))' < x.json",
            "curl -s x | python -c 'import json,sys; print(json.loads(sys.stdin.read()))'",
            "python3.12 -c 'import json; json.load(open(\"x.json\"))'",
            "uv run python -c 'import json; json.load(open(\"x.json\"))'",
            "uv run --frozen python3.12 -c 'import json; json.loads(s)'",
            "node -e 'console.log(JSON.parse(require(\"fs\").readFileSync(0)))' < x.json",
            "node --eval 'JSON.parse(x)'",
            "node -p 'JSON.parse(x).a'",
            "node --print 'JSON.parse(x).a'",
            "uv run --with rich python -c 'import json; json.loads(s)'",
            "uv run -p 3.12 python -c 'import json; json.loads(s)'",
            "uv run --directory x python -c 'import json; json.loads(s)'",
            "python3 -W ignore -c 'import json; json.loads(s)'",
            "node -r x -e 'JSON.parse(s)'",
            "node -pe 'JSON.parse(s).a'",
        ],
    )
    def test_points_inline_json_scripts_to_jq(self, command: str) -> None:
        result = corrected(command)
        assert result is not None
        assert "jq" in str(result.block)

    @pytest.mark.parametrize(
        "command",
        [
            "cat x.json | less",
            "python3 -c 'print(1)' x.json",
            "python3 -c 'print(\"use json.dumps\")'",
            "python3 -c 'import orjson; orjson.loads(s)'",
            "python3 -m json.tool x.json",
            "python3 script.py -c json.load",
            "python3 -W ignore script.py -c json.load",
            "uv run pytest -c json.load",
            "grep 'JSON.parse' file.js",
            "node -e 'console.log(1)'",
            "node app.js -e JSON.parse",
            "llm-prompts benchmark --input x.json | jq .",
        ],
    )
    def test_allows_other_json_commands(self, command: str) -> None:
        assert corrected(command) is None

    @pytest.mark.parametrize(
        ("command", "fixed"),
        [
            ("set -e", "true"),
            ("set -euo pipefail", "set -uo pipefail"),
            ("set -eo pipefail && make", "set -o pipefail && make"),
            ("set -e -o pipefail; make", "set -o pipefail; make"),
            ("cd app && set -e; make", "cd app && true; make"),
            ("set -e # comment", "true # comment"),
            ("set -e >/dev/null", "true >/dev/null"),
            ('set "-e" -o pipefail', "set -o pipefail"),
            ("set -o pipefail -e", "set -o pipefail"),
            ("echo $(set -e)", "echo $(true)"),
            ("set -e\nset -ex", "true\nset -x"),
            ("set -e foo", "set foo"),
            ('set -e -x "$@"', 'set -x "$@"'),
            ('set -e "$@" foo', 'set "$@" foo'),
        ],
    )
    def test_drops_errexit_and_runs(self, command: str, fixed: str) -> None:
        result = corrected(command)
        assert result is not None and result.block is None
        assert result.updated_input == {"command": fixed}
        assert result.notes

    @pytest.mark.parametrize(
        "command", ['set -e "$@"', "set -e $args", "set -e `args`", "set -e *"]
    )
    def test_blocks_a_set_that_may_run_bare(self, command: str) -> None:
        result = corrected(command)
        assert result is not None and result.block and not result.updated_input

    @pytest.mark.parametrize(
        "command",
        [
            "set -uo pipefail",
            "set +e",
            "set -o pipefail foo -e",
            "echo set -e",
            'echo "set -e"',
            "cat <<EOF\nset -e\nEOF",
            "make",
            "git push 2>&1 | tail -2",
        ],
    )
    def test_leaves_other_commands(self, command: str) -> None:
        assert corrected(command) is None

    def test_leaves_commands_when_guards_are_off(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CLINE_HOOKS_FRONTEND")
        assert corrected("set -e") is None


@pytest.mark.usefixtures("guards_on")
@pytest.mark.parametrize(
    ("command", "replacement"),
    [
        ("set -o errexit", "|| exit 1"),
        ("fuser -k 8080/tcp", "kill <pid>"),
        ("kill $(lsof -ti:8080)", "kill <pid>"),
        ("lsof -ti :8080 | xargs kill", "lsof -i :<port>"),
        ("docker volume rm data", ASK_TOOL),
        ("docker compose down -v", "DELETE FROM"),
    ],
)
def test_rule_blocks_name_the_replacement(command: str, replacement: str) -> None:
    commands = extract_commands(bashlex.parse(command))
    assert replacement in str(check_rules(commands, ShellRules().command_rules()))


@pytest.mark.usefixtures("guards_on")
@pytest.mark.parametrize(
    ("command", "replacement"),
    [
        ("python3 -c 'import json; json.loads(s)'", "| jq '<filter>'"),
        ("set -e $x", "set -u"),
    ],
)
def test_hook_blocks_name_the_replacement(command: str, replacement: str) -> None:
    result = corrected(command)
    assert result is not None and replacement in str(result.block)


def test_errexit_note_names_the_replacement() -> None:
    assert "|| exit 1" in _ERREXIT_NOTE
