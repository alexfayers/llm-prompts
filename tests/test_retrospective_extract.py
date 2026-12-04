"""Tests for the retrospective skill's signal extraction."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

_SCRIPT = (
    Path(__file__).parent.parent
    / "src"
    / "llm_prompts"
    / "prompts"
    / "shared"
    / "skills"
    / "retrospective"
    / "extract_signals.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("extract_signals", _SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mod() -> ModuleType:
    """Load the extract_signals script as a module."""
    return _load()


def _assistant(tool_id: str, name: str, command: str = "") -> dict[str, Any]:
    tool_use: dict[str, Any] = {"type": "tool_use", "id": tool_id, "name": name}
    if name == "Bash":
        tool_use["input"] = {"command": command}
    return {"type": "assistant", "message": {"content": [tool_use]}}


def _result(tool_id: str, *, error: bool, text: str = "ok") -> dict[str, Any]:
    return {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": tool_id,
                    "is_error": error,
                    "content": text,
                }
            ]
        },
    }


def _session(messages: list[dict[str, Any]]) -> dict[str, Any]:
    return {"session_id": "s1", "project": "p1", "title": "t", "messages": messages}


class TestBashLead:
    """Tests for the leading-command extraction."""

    def test_plain_command(self, mod: ModuleType) -> None:
        assert mod._bash_lead("docker-compose up") == "docker-compose"

    def test_skips_leading_cd(self, mod: ModuleType) -> None:
        assert mod._bash_lead("cd /some/path && python3 score.py") == "python3"

    def test_skips_cd_with_newline_separator(self, mod: ModuleType) -> None:
        assert mod._bash_lead("cd /some/path\ndocker-compose build") == "docker-compose"

    def test_skips_cd_with_semicolon(self, mod: ModuleType) -> None:
        assert mod._bash_lead("cd /x ; make test") == "make"

    def test_bare_cd_falls_back(self, mod: ModuleType) -> None:
        assert mod._bash_lead("cd /only/a/path") == "cd"

    def test_empty(self, mod: ModuleType) -> None:
        assert mod._bash_lead("") == ""


class TestResultIsError:
    """Tests for failure detection on a tool_result block."""

    def test_is_error_field(self, mod: ModuleType) -> None:
        assert mod._result_is_error({"is_error": True, "content": "x"}) is True

    def test_tool_use_error_marker(self, mod: ModuleType) -> None:
        result = {"content": "<tool_use_error>not read</tool_use_error>"}
        assert mod._result_is_error(result) is True

    def test_exit_code_one(self, mod: ModuleType) -> None:
        assert mod._result_is_error({"content": "Exit code 1\nboom"}) is True

    def test_success(self, mod: ModuleType) -> None:
        assert mod._result_is_error({"is_error": False, "content": "ok"}) is False

    def test_list_content(self, mod: ModuleType) -> None:
        result = {
            "content": [{"type": "text", "text": "<tool_use_error>x</tool_use_error>"}]
        }
        assert mod._result_is_error(result) is True

    def test_gate_script_blocked_is_not_error(self, mod: ModuleType) -> None:
        result = {
            "is_error": True,
            "content": '{"pass": false, "errors": ["\'elegance\' needs evidence"]}',
        }
        assert mod._result_is_error(result) is False

    def test_gate_script_passed_is_not_error(self, mod: ModuleType) -> None:
        result = {"is_error": False, "content": '{"pass": true, "quality_avg": 9.2}'}
        assert mod._result_is_error(result) is False

    def test_non_gate_json_with_is_error_still_error(self, mod: ModuleType) -> None:
        result = {"is_error": True, "content": '{"detail": "not found"}'}
        assert mod._result_is_error(result) is True


class TestExtractRetries:
    """Tests for cross-message retry detection."""

    def test_detects_consecutive_failures(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "docker-compose up"),
                _result("a", error=True),
                _assistant("b", "Bash", "docker-compose up"),
                _result("b", error=True),
            ]
        )
        retries = mod.extract_retries(session)
        assert len(retries) == 1
        assert retries[0]["command_pattern"] == "docker-compose"
        assert retries[0]["attempts"] == 2
        assert retries[0]["recovered"] is False

    def test_recovered_flag_on_trailing_success(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "uv run pytest"),
                _result("a", error=True),
                _assistant("b", "Bash", "uv run pytest"),
                _result("b", error=True),
                _assistant("c", "Bash", "uv run pytest"),
                _result("c", error=False),
            ]
        )
        retries = mod.extract_retries(session)
        assert len(retries) == 1
        assert retries[0]["recovered"] is True

    def test_single_failure_is_not_a_retry(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "docker-compose up"),
                _result("a", error=True),
                _assistant("b", "Bash", "docker-compose up"),
                _result("b", error=False),
            ]
        )
        assert mod.extract_retries(session) == []

    def test_different_commands_do_not_group(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "docker-compose up"),
                _result("a", error=True),
                _assistant("b", "Bash", "uv run pytest"),
                _result("b", error=True),
            ]
        )
        assert mod.extract_retries(session) == []

    def test_non_bash_tool_keyed_by_name(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Read"),
                _result("a", error=True),
                _assistant("b", "Read"),
                _result("b", error=True),
            ]
        )
        retries = mod.extract_retries(session)
        assert len(retries) == 1
        assert retries[0]["command_pattern"] == "Read"

    def test_result_in_separate_message_is_matched(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "docker-compose up"),
                _assistant("b", "Bash", "docker-compose up"),
                _result("a", error=True),
                _result("b", error=True),
            ]
        )
        assert len(mod.extract_retries(session)) == 1

    def test_gate_script_reruns_are_not_retries(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "python3 score.py"),
                _result("a", error=True, text='{"pass": false, "errors": ["x"]}'),
                _assistant("b", "Bash", "python3 score.py"),
                _result("b", error=True, text='{"pass": false, "errors": ["y"]}'),
                _assistant("c", "Bash", "python3 score.py"),
                _result("c", error=False, text='{"pass": true, "quality_avg": 9.1}'),
            ]
        )
        assert mod.extract_retries(session) == []

    def test_records_error_text_for_each_failed_call(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "uv run pytest"),
                _result(
                    "a", error=True, text="Exit code 1\nFAILED test_a\nassert 1 == 2"
                ),
                _assistant("b", "Bash", "uv run pytest"),
                _result(
                    "b",
                    error=True,
                    text="PreToolUse:Bash hook error: use the git-usage skill",
                ),
                _assistant("c", "Bash", "uv run pytest"),
                _result("c", error=False),
            ]
        )
        retries = mod.extract_retries(session)
        assert retries[0]["error_texts"] == [
            "Exit code 1\nFAILED test_a\nassert 1 == 2",
            "PreToolUse:Bash hook error: use the git-usage skill",
        ]

    def test_error_text_keeps_last_three_non_blank_lines(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "make"),
                _result(
                    "a",
                    error=True,
                    text=f"{'x' * 400}\n\nsecond\nthird\nfourth",
                ),
                _assistant("b", "Bash", "make"),
                _result("b", error=True, text="boom"),
            ]
        )
        retries = mod.extract_retries(session)
        assert retries[0]["error_texts"][0] == "second\nthird\nfourth"
        assert retries[0]["error_texts"][1] == "boom"

    def test_error_text_keeps_the_start_of_long_lines(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "make"),
                _result("a", error=True, text=f"first\n{'x' * 400}"),
                _assistant("b", "Bash", "make"),
                _result("b", error=True, text="boom"),
            ]
        )
        retries = mod.extract_retries(session)
        assert retries[0]["error_texts"][0] == f"first\n{'x' * 294}"

    def test_error_text_drops_hook_boilerplate_lines(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "make"),
                _result(
                    "a",
                    error=True,
                    text=(
                        "make: *** [all] Error 1\n"
                        "A tool just failed. Where the failure was your own "
                        "mistake, MUST persist it to memory.\n"
                        "Failed tool call `Bash`: boom. If your own mistake caused it, fix it.\n"
                        "MEMORY UPDATE REQUIRED: record any lasting fact.\n"
                        "MEMORY CHECK: search first.\n"
                        "REMINDER: use the skill.\n"
                        "Stop hook feedback: cite your lookups."
                    ),
                ),
                _assistant("b", "Bash", "make"),
                _result("b", error=True, text="boom"),
            ]
        )
        retries = mod.extract_retries(session)
        assert retries[0]["error_texts"][0] == "make: *** [all] Error 1"

    def test_error_texts_are_distinct_and_capped(self, mod: ModuleType) -> None:
        session = _session(
            [
                item
                for i in range(12)
                for item in (
                    _assistant(str(i), "Bash", "make"),
                    _result(str(i), error=True, text=f"error {i % 7}"),
                )
            ]
        )
        retries = mod.extract_retries(session)
        assert retries[0]["attempts"] == 12
        assert retries[0]["error_texts"] == [f"error {i}" for i in range(5)]


class TestExtractCorrections:
    """Tests for user corrections, excluding hook-generated feedback."""

    def test_keeps_a_real_correction(self, mod: ModuleType) -> None:
        session = _session(
            [
                _assistant("a", "Bash", "ls"),
                _result("a", error=False),
                {
                    "type": "user",
                    "message": {"content": "no, use uv instead"},
                },
            ]
        )
        corrections = mod.extract_corrections(session)
        assert [c["user_said"] for c in corrections] == ["no, use uv instead"]

    def test_keeps_a_correction_mentioning_hook_feedback_later(
        self, mod: ModuleType
    ) -> None:
        session = _session(
            [
                {
                    "type": "user",
                    "message": {
                        "content": (
                            "no, the Stop hook blocking error text belongs in the log"
                        )
                    },
                },
            ]
        )
        corrections = mod.extract_corrections(session)
        assert len(corrections) == 1

    def test_drops_stop_hook_feedback(self, mod: ModuleType) -> None:
        session = _session(
            [
                {
                    "type": "user",
                    "message": {
                        "content": (
                            "<task-notification>\n<summary>Stop hook feedback"
                            "</summary></task-notification>\n<system-reminder>\n"
                            'Stop hook blocking error from command "PostToolUse:mcp__'
                            'human__request_human": Human task x is now done.\n'
                            "</system-reminder>"
                        )
                    },
                },
            ]
        )
        assert mod.extract_corrections(session) == []

    def test_drops_user_prompt_submit_hook_feedback(self, mod: ModuleType) -> None:
        session = _session(
            [
                {
                    "type": "user",
                    "message": {
                        "content": (
                            "<user-prompt-submit-hook>\nno, Stop hook feedback: "
                            "do not forget the tests</user-prompt-submit-hook>"
                        )
                    },
                },
            ]
        )
        assert mod.extract_corrections(session) == []

    def test_keeps_a_correction_typed_before_hook_feedback(
        self, mod: ModuleType
    ) -> None:
        session = _session(
            [
                {
                    "type": "user",
                    "message": {
                        "content": (
                            "no, edit the other file\n<user-prompt-submit-hook>"
                            "Stop hook feedback: cite your lookups"
                            "</user-prompt-submit-hook>"
                        )
                    },
                },
            ]
        )
        corrections = mod.extract_corrections(session)
        assert [c["user_said"] for c in corrections] == ["no, edit the other file"]

    def test_drops_pi_hook_feedback_text(self, mod: ModuleType) -> None:
        session = _session(
            [
                {
                    "type": "user",
                    "message": {
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "Stop hook blocking error from command "
                                    '"PostToolUse:mcp__plugin_human-mcp_human__'
                                    'reply_to_human": Human task y is now '
                                    "needs_info."
                                ),
                            }
                        ]
                    },
                },
            ]
        )
        assert mod.extract_corrections(session) == []


def _write_jsonl(path: Path, entries: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))
    return path


def _pi_turn(
    entry_id: str,
    minute: int,
    *,
    model: str = "opus",
    read: int = 0,
    write: int = 0,
    cost: float = 0.0,
    call: tuple[str, str] | None = None,
    day: str = "2026-11-30",
) -> dict[str, Any]:
    content = (
        [
            {
                "type": "toolCall",
                "id": call[0],
                "name": "bash",
                "arguments": {"command": call[1]},
            }
        ]
        if call
        else []
    )
    return {
        "type": "message",
        "id": entry_id,
        "timestamp": f"{day}T10:{minute:02d}:00.000Z",
        "message": {
            "role": "assistant",
            "model": model,
            "content": content,
            "usage": {
                "input": 1,
                "output": 10,
                "cacheRead": read,
                "cacheWrite": write,
                "cost": {"total": cost},
            },
        },
    }


def _pi_failure(entry_id: str, call_id: str) -> dict[str, Any]:
    return {
        "type": "message",
        "id": entry_id,
        "message": {
            "role": "toolResult",
            "toolCallId": call_id,
            "toolName": "bash",
            "isError": True,
            "content": [{"type": "text", "text": "boom"}],
        },
    }


def _pi_start(session_id: str, day: str = "2026-11-30") -> dict[str, Any]:
    return {
        "type": "session",
        "id": session_id,
        "timestamp": f"{day}T10:00:00.000Z",
        "cwd": "/repo",
    }


def _run(
    mod: ModuleType, capsys: pytest.CaptureFixture[str], *argv: str
) -> dict[str, Any]:
    mod.main(list(argv) or ["--sessions", "10"])
    result: dict[str, Any] = json.loads(capsys.readouterr().out)
    return result


@pytest.fixture
def homes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """Point the script at empty Claude Code and pi transcript roots."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi"))
    return tmp_path / ".claude" / "projects", tmp_path / "pi" / "sessions"


def test_usage_counts_each_entry_once_per_model(
    mod: ModuleType, homes: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    claude, pi = homes
    parent = [_pi_start("p"), _pi_turn("a1", 1, read=100, cost=0.5)]
    _write_jsonl(pi / "--repo--" / "p.jsonl", parent)
    _write_jsonl(
        pi / "pi-context" / "fork.jsonl",
        [
            {**_pi_start("f"), "timestamp": "2026-12-01T10:00:00.000Z"},
            *parent[1:],
            _pi_turn("f1", 2, model="haiku", cost=0.25),
            {
                "type": "usage",
                "kind": "cache_warm",
                "id": "w1",
                "model": "haiku",
                "usage": _pi_turn("x", 3, model="haiku", cost=0.25)["message"]["usage"],
            },
        ],
    )
    reply = {
        "type": "assistant",
        "timestamp": "2026-11-30T10:00:00Z",
        "message": {
            "id": "m1",
            "model": "sonnet",
            "content": [],
            "usage": {
                "input_tokens": 3,
                "output_tokens": 4,
                "cache_read_input_tokens": 5,
                "cache_creation_input_tokens": 6,
            },
        },
    }
    _write_jsonl(claude / "repo" / "c.jsonl", [reply, reply])

    by_model = _run(mod, capsys)["usage"]["by_model"]

    assert by_model == {
        "opus": {
            "calls": 1,
            "input": 1,
            "output": 10,
            "cache_read": 100,
            "cache_write": 0,
            "cost": 0.5,
        },
        "haiku": {
            "calls": 2,
            "input": 2,
            "output": 20,
            "cache_read": 0,
            "cache_write": 0,
            "cost": 0.5,
        },
        "sonnet": {
            "calls": 1,
            "input": 3,
            "output": 4,
            "cache_read": 5,
            "cache_write": 6,
            "cost": None,
        },
    }


def test_date_window_picks_sessions_started_in_it(
    mod: ModuleType, homes: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, pi = homes
    _write_jsonl(
        pi / "r" / "old.jsonl",
        [
            _pi_start("o", "2026-11-20"),
            _pi_turn("o1", 1, model="old", day="2026-11-20"),
        ],
    )
    _write_jsonl(
        pi / "r" / "in.jsonl",
        [_pi_start("i", "2026-11-25"), _pi_turn("i1", 1, model="in", day="2026-11-25")],
    )
    _write_jsonl(
        pi / "r" / "new.jsonl",
        [_pi_start("n", "2026-11-30"), _pi_turn("n1", 1, model="new")],
    )

    result = _run(mod, capsys, "--since", "2026-11-21", "--until", "2026-11-30")

    assert list(result["usage"]["by_model"]) == ["in"]


def test_cache_misses_name_their_cause(
    mod: ModuleType, homes: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, pi = homes
    _write_jsonl(
        pi / "r" / "s.jsonl",
        [
            _pi_start("s"),
            _pi_turn("t1", 1, write=50_000),
            _pi_turn("t2", 2, read=50_000, write=1_000),
            {"type": "model_change", "id": "mc", "modelId": "sonnet"},
            _pi_turn("t3", 3, write=52_000, cost=0.4),
            _pi_turn("t4", 40, write=52_000, cost=0.3),
            _pi_turn("t5", 41, read=52_000, write=100),
        ],
    )

    misses = _run(mod, capsys)["cache_misses"]

    assert [(m["missed_tokens"], m["request_cost"], m["cause"]) for m in misses] == [
        (52_001, 0.3, "37 min idle gap"),
        (51_001, 0.4, "model change to sonnet"),
    ]


def test_failures_recurring_across_sessions(
    mod: ModuleType, homes: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, pi = homes
    for name in ("a", "b"):
        entries = [
            _pi_start(name),
            _pi_turn(f"{name}1", 1, call=(f"{name}c", "cd /repo && make lint")),
            _pi_failure(f"{name}2", f"{name}c"),
        ]
        _write_jsonl(pi / "r" / f"{name}.jsonl", entries)
    _write_jsonl(pi / "pi-context" / "fork.jsonl", entries)
    _write_jsonl(
        pi / "r" / "c.jsonl",
        [_pi_start("c"), _pi_turn("c1", 1, call=("cc", "ls")), _pi_failure("c2", "cc")],
    )

    recurring = _run(mod, capsys)["recurring_failures"]

    assert recurring == [
        {
            "command_pattern": "make lint",
            "sessions": 2,
            "failures": 2,
            "first_command": "cd /repo && make lint",
            "error_texts": ["boom"],
        }
    ]


def test_recurring_failures_do_not_repeat_first_session_errors(
    mod: ModuleType, homes: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    _, pi = homes
    for name, text in (("a", "first failure"), ("b", "second failure")):
        entries = [
            _pi_start(name),
            _pi_turn(f"{name}1", 1, call=(f"{name}c", "make lint")),
            {
                "type": "message",
                "id": f"{name}2",
                "message": {
                    "role": "toolResult",
                    "toolCallId": f"{name}c",
                    "toolName": "bash",
                    "isError": True,
                    "content": [{"type": "text", "text": text}],
                },
            },
        ]
        _write_jsonl(pi / "r" / f"{name}.jsonl", entries)

    recurring = _run(mod, capsys)["recurring_failures"]

    assert sorted(recurring[0]["error_texts"]) == [
        "first failure",
        "second failure",
    ]
