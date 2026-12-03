import functools
import io
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from benchmark.conftest import pi_settings_path
from benchmark.test_bench_checks import pi_reply
from benchmark.test_bench_guard_pi import _node_supported
from benchmark.traces import make_trace
from llm_prompts.benchmark.agents import AGENTS
from llm_prompts.benchmark.agents import pi as pi_agent
from llm_prompts.benchmark.agents.adapter import USER_CONFIG
from llm_prompts.benchmark.agents.claude import USER_SETTINGS
from llm_prompts.benchmark.guard import user
from llm_prompts.benchmark.types import DEFAULT_GATE, Scenario, Tokens

USER_TS = Path(__file__).parents[2] / "src/llm_prompts/benchmark/guard/user.ts"
DRIVER = """\
const extension = (await import(process.env.USER_TS)).default;
const handlers = {};
let active = JSON.parse(process.env.ACTIVE);
const pi = {
  on: (name, handler) => { handlers[name] = handler; },
  getActiveTools: () => active,
  getAllTools: () => JSON.parse(process.env.ALL).map((name) => ({ name })),
  setActiveTools: (names) => { active = names; },
};
extension(pi);
await handlers.before_agent_start({}, {});
const ctx = process.env.ABORT ? { signal: AbortSignal.timeout(Number(process.env.ABORT)) } : {};
const result = await handlers.tool_result(JSON.parse(process.env.EVENT), ctx);
console.log(JSON.stringify({ active, result: result ?? null }));
"""
SCENARIO = Scenario(
    id="demo",
    level="light",
    agents=("pi",),
    workspace=Path("ws"),
    project="demo",
    prompt="Add a timeout to fetch().",
    timeout_s=60,
    gate=DEFAULT_GATE,
    memory=(),
    checks=(),
)
CallExtension = Callable[..., dict[str, object]]


@pytest.fixture
def call_extension(tmp_path: Path) -> CallExtension:
    (tmp_path / "driver.mjs").write_text(DRIVER)

    def call(
        tool: str,
        answer_code: str,
        active: tuple[str, ...] = ("read",),
        registered: tuple[str, ...] = ("read", "ask_user"),
        error: str = HEADLESS,
        abort_ms: int = 0,
    ) -> dict[str, object]:
        argv = [sys.executable, "-c", answer_code, str(tmp_path / "stdin")]
        (tmp_path / USER_CONFIG).write_text(json.dumps({"argv": argv}))
        extension = tmp_path / Path(USER_CONFIG).with_suffix(".ts").name
        extension.write_text(USER_TS.read_text())
        event = {
            "toolName": tool,
            "input": {"question": "Which?"},
            "content": [{"type": "text", "text": error}],
            "isError": True,
        }
        env = {
            "PATH": str(Path(shutil.which("node") or "").parent),
            "PI_CODING_AGENT_DIR": str(tmp_path),
            "USER_TS": extension.as_uri(),
            "ACTIVE": json.dumps(active),
            "ALL": json.dumps(registered),
            "EVENT": json.dumps(event),
            **({"ABORT": str(abort_ms)} if abort_ms else {}),
        }
        argv = ["node", "--experimental-strip-types", str(tmp_path / "driver.mjs")]
        run = subprocess.run(argv, capture_output=True, text=True, check=True, env=env)
        out: dict[str, object] = json.loads(run.stdout)
        return out

    return call


HEADLESS = "Ask requires interactive mode. Please answer:\n\nWhich?"
SLEEP = "import pathlib, subprocess, sys, time; pathlib.Path(sys.argv[1]).write_text(str(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stdin=-3, stdout=-3, stderr=-3).pid)); time.sleep(30)"
ANSWER = "import sys, pathlib; pathlib.Path(sys.argv[1]).write_text(sys.stdin.read()); print('Pick 5s.')"
FAIL = "import sys; sys.stderr.write('no model'); raise SystemExit(1)"


@pytest.mark.skipif(not _node_supported(), reason="node >= 22.6 missing")
@pytest.mark.real_io
def test_ask_user_is_turned_back_on_and_answered_by_the_benchmark_user(
    call_extension: CallExtension, tmp_path: Path
) -> None:
    out = call_extension("ask_user", ANSWER)

    assert out["active"] == ["read", "ask_user"]
    assert out["result"] == {
        "content": [{"type": "text", "text": "User answered: Pick 5s."}],
        "isError": False,
    }
    assert json.loads((tmp_path / "stdin").read_text()) == {"question": "Which?"}


@pytest.mark.skipif(not _node_supported(), reason="node >= 22.6 missing")
@pytest.mark.real_io
def test_other_tools_pass_and_a_failed_answer_is_an_error(
    call_extension: CallExtension,
) -> None:
    other = call_extension("bash", ANSWER, registered=("read",))
    failed = call_extension("ask_user", FAIL)

    assert other == {"active": ["read"], "result": None}
    result = failed["result"]
    assert isinstance(result, dict)
    assert result["isError"] is True
    assert "no model" in json.dumps(result["content"])


@pytest.mark.skipif(not _node_supported(), reason="node >= 22.6 missing")
@pytest.mark.real_io
def test_an_ask_user_error_other_than_the_headless_one_passes_through(
    call_extension: CallExtension,
) -> None:
    out = call_extension(
        "ask_user", ANSWER, error="Call ask_user again with corrected options."
    )

    assert out["result"] is None


@pytest.mark.skipif(not _node_supported(), reason="node >= 22.6 missing")
@pytest.mark.real_io
def test_an_aborted_turn_stops_the_benchmark_user_and_its_children(
    call_extension: CallExtension, tmp_path: Path
) -> None:
    result = call_extension("ask_user", SLEEP, abort_ms=1500)["result"]

    assert isinstance(result, dict)
    assert result["isError"] is True
    assert "abort" in json.dumps(result["content"]).lower()
    stat = Path(f"/proc/{(tmp_path / 'stdin').read_text()}/stat")
    deadline = time.monotonic() + 5
    while stat.exists() and stat.read_text().split()[2] != "Z":
        assert time.monotonic() < deadline, "the nested process survived the abort"
        time.sleep(0.05)


LISTING = """\
provider        model                                            context
amazon-bedrock  global.anthropic.claude-opus-4-7                 1M
amazon-bedrock  global.anthropic.claude-sonnet-5                 1M
amazon-bedrock  global.anthropic.claude-haiku-4-5-20251001-v1:0  200K
amazon-bedrock  global.anthropic.claude-haiku-5-5                1M
amazon-bedrock  eu.anthropic.claude-haiku-5-5                    1M
other           global.anthropic.claude-haiku-9-9                1M
acme            acme/claude-opus-1                               1M
acme            acme/claude-haiku-9                              1M
acme            acme/claude-haiku-10                             1M
"""


@pytest.fixture
def listed_models(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        query = argv[-1]
        rows = [r for r in LISTING.splitlines()[1:] if query in r.split()[1]]
        return subprocess.CompletedProcess(
            argv, 0, "\n".join(LISTING.splitlines()[:1] + rows), ""
        )

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(
        pi_agent, "_haiku_for", functools.cache(pi_agent._haiku_for.__wrapped__)
    )
    return calls


@pytest.mark.usefixtures("listed_models")
def test_pi_writes_the_user_config_with_the_task_brief_and_model(
    tmp_path: Path,
) -> None:
    pi = AGENTS["pi"]
    pi.install_user(tmp_path, replace(SCENARIO, user_brief="Pick 5 seconds."))
    agent_dir = tmp_path / ".pi/agent"
    config = json.loads((agent_dir / USER_CONFIG).read_text())
    extension = Path(USER_CONFIG).with_suffix(".ts").name

    assert (agent_dir / "extensions" / extension).read_text() == USER_TS.read_text()
    assert config["argv"][-2:] == ["-m", "llm_prompts.benchmark.guard.user"]
    assert config | {"argv": []} == {
        "argv": [],
        "prompt": "Add a timeout to fetch().",
        "follow_up": "",
        "brief": "Pick 5 seconds.",
        "model": "test-model",
    }
    pi.install_user(tmp_path, replace(SCENARIO, user_model="other"))
    assert json.loads((agent_dir / USER_CONFIG).read_text())["model"] == "other"


@pytest.mark.usefixtures("listed_models")
def test_a_follow_up_sends_the_user_model_the_task_and_its_own_turn(
    tmp_path: Path,
) -> None:
    follow_up = replace(SCENARIO, prompt="Now make it 10s.", base=SCENARIO)
    AGENTS["pi"].install_user(tmp_path, follow_up)

    config = json.loads((tmp_path / ".pi/agent" / USER_CONFIG).read_text())
    assert (config["prompt"], config["follow_up"]) == (
        "Add a timeout to fetch().",
        "Now make it 10s.",
    )
    text = user.user_prompt(config, {"question": "Which?"})
    assert "Add a timeout to fetch()." in text
    assert "Now make it 10s." in text


@pytest.mark.parametrize(
    ("default", "expected"),
    [
        ("anthropic.claude-opus-4-7", "global.anthropic.claude-haiku-5-5"),
        ("global.anthropic.claude-sonnet-5", "global.anthropic.claude-haiku-5-5"),
        ("acme/large", "acme/large"),
        ("other/claude-opus-1", "other/claude-opus-1"),
        ("acme/claude-opus-1", "acme/claude-haiku-10"),
    ],
)
def test_the_pi_user_model_is_the_newest_haiku_pi_lists_on_the_judge_provider(
    listed_models: list[list[str]], default: str, expected: str
) -> None:
    pi_settings_path().write_text(json.dumps({"defaultModel": default}))

    assert AGENTS["pi"].user_model == expected
    assert all(argv[:3] == ["pi", "-ne", "--offline"] for argv in listed_models)
    assert AGENTS["claude"].user_model == "haiku"


def test_the_pi_user_model_lists_models_once_per_judge_model(
    listed_models: list[list[str]],
) -> None:
    pi_settings_path().write_text(
        json.dumps({"defaultModel": "anthropic.claude-opus-4-7"})
    )
    first = AGENTS["pi"].user_model
    calls = len(listed_models)

    assert AGENTS["pi"].user_model == first
    assert len(listed_models) == calls


def _run_main(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run: Callable[..., subprocess.CompletedProcess[str]],
) -> int:
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"question": "Which?"}'))
    monkeypatch.setattr(subprocess, "run", run)
    return user.main()


def _reply(stdout: str, code: int = 0, stderr: str = "") -> Callable[..., Any]:
    return lambda argv, **_: subprocess.CompletedProcess(argv, code, stdout, stderr)


def test_the_benchmark_user_runs_pi_with_only_the_provider_extension(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / USER_CONFIG).write_text(json.dumps({"prompt": "x", "model": "m"}))
    (tmp_path / "extensions").mkdir()
    provider = tmp_path / "extensions/provider.ts"
    provider.write_text("pi.registerProvider(x)\n")
    (tmp_path / "extensions/other.ts").write_text("export default () => {}\n")
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, pi_reply("Pick 5s."), "")

    assert _run_main(monkeypatch, tmp_path, run) == 0
    assert capsys.readouterr().out == "Pick 5s.\n"
    argv = calls[0]
    assert "-ne" in argv
    assert argv[-4:] == ["-e", str(provider), "--model", "m"]


ERROR_REPLY = json.dumps(
    {
        "type": "message_end",
        "message": {
            "role": "assistant",
            "stopReason": "error",
            "errorMessage": "throttled",
        },
    }
)


def _timeout(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
    raise subprocess.TimeoutExpired(argv, kwargs["timeout"])


@pytest.mark.parametrize(
    ("run", "reason"),
    [
        (_reply(pi_reply("x"), 1, "boom"), "boom"),
        (_reply(ERROR_REPLY), "throttled"),
        (_reply(pi_reply("  ")), "empty answer"),
        (_timeout, "timed out"),
    ],
)
def test_the_benchmark_user_fails_with_the_reason(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    run: Callable[..., subprocess.CompletedProcess[str]],
    reason: str,
) -> None:
    (tmp_path / USER_CONFIG).write_text(json.dumps({"prompt": "x", "model": "m"}))

    assert _run_main(monkeypatch, tmp_path, run) == 1
    assert reason in capsys.readouterr().err


def test_the_benchmark_user_fails_without_its_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run_main(monkeypatch, tmp_path, _reply(pi_reply("x"))) == 1
    assert USER_CONFIG in capsys.readouterr().err


def test_the_user_model_sees_the_task_brief_and_question() -> None:
    question = {"question": "Which timeout?", "options": ["5s", "30s"]}
    text = user.user_prompt({"prompt": "Add a timeout.", "brief": "Pick 5s."}, question)

    for part in ("Add a timeout.", "Pick 5s.", "Which timeout?", "30s"):
        assert part in text
    assert "Brief" not in user.user_prompt({"prompt": "x", "brief": ""}, question)


def test_the_user_model_usage_counts_in_the_cell_totals_apart_from_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent_dir = tmp_path / ".pi/agent"
    AGENTS["pi"].install_user(tmp_path, SCENARIO)
    reply = json.loads(pi_reply("Pick 5s."))
    reply["message"]["usage"]["cost"] = {"total": 0.25}
    for _ in range(2):
        assert _run_main(monkeypatch, agent_dir, _reply(json.dumps(reply))) == 0
    trace = make_trace(tokens=Tokens(input=1000), cost_usd=1.0)

    counted = AGENTS["pi"].add_delegates(trace, tmp_path, 0)

    assert (counted.tokens, counted.cost_usd) == (Tokens(input=1140, output=6), 1.5)
    assert (counted.user_tokens, counted.user_cost_usd) == (146, 0.5)
    AGENTS["pi"].install_user(tmp_path, SCENARIO)
    assert AGENTS["pi"].add_delegates(trace, tmp_path, 0) == trace


def test_the_user_model_cost_stays_out_of_a_cell_without_an_agent_cost(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    agent_dir = tmp_path / ".pi/agent"
    AGENTS["pi"].install_user(tmp_path, SCENARIO)
    reply = json.loads(pi_reply("Pick 5s."))
    reply["message"]["usage"]["cost"] = {"total": 0.25}
    assert _run_main(monkeypatch, agent_dir, _reply(json.dumps(reply))) == 0

    counted = AGENTS["pi"].add_delegates(make_trace(cost_usd=None), tmp_path, 0)

    assert (counted.cost_usd, counted.user_cost_usd) == (None, 0.25)
    assert _run_main(monkeypatch, agent_dir, _reply(pi_reply("Pick 5s."))) == 0
    trace = make_trace(cost_usd=1.0)
    counted = AGENTS["pi"].add_delegates(trace, tmp_path, 0)
    assert (counted.cost_usd, counted.user_cost_usd) == (1.0, None)


@pytest.mark.parametrize(
    "run", [_reply(pi_reply("x"), 1, "boom"), _reply(pi_reply(""))]
)
def test_a_failed_user_answer_still_counts_its_usage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    run: Callable[..., subprocess.CompletedProcess[str]],
) -> None:
    AGENTS["pi"].install_user(tmp_path, SCENARIO)

    assert _run_main(monkeypatch, tmp_path / ".pi/agent", run) == 1
    assert AGENTS["pi"].add_delegates(make_trace(), tmp_path, 0).user_tokens == 73


ASK = {
    "questions": [
        {"question": "Which timeout?", "options": [{"label": "5s"}, {"label": "30s"}]}
    ]
}


def test_claude_answers_ask_user_question_with_a_hook_running_the_benchmark_user(
    tmp_path: Path,
) -> None:
    for _ in range(2):
        AGENTS["claude"].install_user(
            tmp_path, replace(SCENARIO, user_brief="Pick 5s.")
        )
    claude_dir = tmp_path / ".claude"
    config = json.loads((claude_dir / USER_CONFIG).read_text())
    settings = json.loads((claude_dir / "settings.json").read_text())

    assert config == {
        "prompt": "Add a timeout to fetch().",
        "follow_up": "",
        "brief": "Pick 5s.",
        "model": "haiku",
    }
    [entry] = settings["hooks"]["PreToolUse"]
    assert entry["matcher"] == "AskUserQuestion"
    assert entry["hooks"][0]["command"].endswith(
        "-m llm_prompts.benchmark.guard.user claude"
    )


@pytest.mark.parametrize(
    ("stdout", "reason"),
    [
        (
            json.dumps({"type": "result", "result": "Pick 5s."}),
            "The user answered your question: Pick 5s. Use this answer and do not ask again.",
        ),
        (
            json.dumps({"type": "result", "is_error": True, "result": "throttled"}),
            "throttled",
        ),
    ],
)
def test_the_benchmark_user_denies_ask_user_question_with_the_answer(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    stdout: str,
    reason: str,
) -> None:
    (tmp_path / USER_CONFIG).write_text(json.dumps({"prompt": "x", "model": "haiku"}))
    login = {"awsCredentialExport": "creds", "env": {"AWS_REGION": "r"}}
    (tmp_path / "settings.json").write_text(json.dumps({**login, "hooks": {}}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["user.py", "claude"])
    payload = {"tool_name": "AskUserQuestion", "tool_input": ASK}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    calls: list[tuple[list[str], str]] = []

    def run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs["input"]))
        return subprocess.CompletedProcess(argv, 0, stdout, "")

    monkeypatch.setattr(subprocess, "run", run)

    assert user.main() == 0
    output = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    assert reason in output["permissionDecisionReason"]
    argv, prompt = calls[0]
    assert argv[:2] == ["claude", "-p"]
    settings = tmp_path / USER_SETTINGS
    assert argv[-4:] == ["--settings", str(settings), "--model", "haiku"]
    assert json.loads(settings.read_text()) == login
    assert settings.stat().st_mode & 0o777 == 0o600
    assert "Which timeout?" in prompt and "30s" in prompt


def test_a_timed_out_benchmark_user_denies_without_the_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / USER_CONFIG).write_text(json.dumps({"prompt": "x", "model": "haiku"}))
    (tmp_path / "settings.json").write_text(json.dumps({"apiKeyHelper": "secret"}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["user.py", "claude"])
    payload = {"tool_name": "AskUserQuestion", "tool_input": ASK}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(subprocess, "run", _timeout)

    assert user.main() == 0
    reason = json.loads(capsys.readouterr().out)["hookSpecificOutput"][
        "permissionDecisionReason"
    ]
    assert "TimeoutExpired" in reason
    assert "secret" not in reason and "settings" not in reason


@pytest.mark.parametrize(
    ("name", "reason", "ok", "output"),
    [
        (
            "AskUserQuestion",
            "The user answered your question: Pick 5s. Use this answer and do not ask again.",
            True,
            "User answered: Pick 5s",
        ),
        (
            "AskUserQuestion",
            "The benchmark user could not answer: throttled",
            False,
            "",
        ),
        (
            "Bash",
            "The user answered your question: Pick 5s. Use this answer and do not ask again.",
            False,
            "",
        ),
    ],
)
def test_the_claude_trace_records_the_question_and_the_hook_answer(
    name: str, reason: str, ok: bool, output: str
) -> None:
    result = {
        "type": "tool_result",
        "tool_use_id": "1",
        "is_error": True,
        "content": f"PreToolUse:AskUserQuestion hook error: {reason}",
    }
    events = [
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "1", "name": name, "input": ASK}
        ]}},
        {"type": "user", "message": {"content": [result]}},
    ]  # fmt: skip
    trace = AGENTS["claude"].parse(((0.0, json.dumps(e)) for e in events), 0.0)

    [call] = trace.tool_calls
    assert (call.name, call.args, call.ok, call.output) == (
        name,
        ASK,
        ok,
        output,
    )


def test_the_claude_user_model_usage_counts_in_the_cell_totals_apart_from_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    claude_dir = tmp_path / ".claude"
    AGENTS["claude"].install_user(tmp_path, SCENARIO)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
    monkeypatch.setattr(sys, "argv", ["user.py", "claude"])
    reply = {
        "type": "result",
        "result": "Pick 5s.",
        "usage": {"input_tokens": 140, "output_tokens": 6},
        "total_cost_usd": 0.25,
    }
    payload = json.dumps({"tool_name": "AskUserQuestion", "tool_input": ASK})
    monkeypatch.setattr(subprocess, "run", _reply(json.dumps(reply)))
    for _ in range(2):
        monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
        assert user.main() == 0
    trace = make_trace(tokens=Tokens(input=1000), cost_usd=1.0)

    counted = AGENTS["claude"].add_delegates(trace, tmp_path, 0)

    assert (counted.tokens, counted.cost_usd) == (Tokens(input=1280, output=12), 1.5)
    assert (counted.user_tokens, counted.user_cost_usd) == (292, 0.5)
    AGENTS["claude"].install_user(tmp_path, SCENARIO)
    assert AGENTS["claude"].add_delegates(trace, tmp_path, 0) == trace
