"""The pi agent: its command line, output parsing and benchmark setup."""

from __future__ import annotations

import dataclasses
import functools
import json
import re
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime
from importlib import resources
from pathlib import Path

from llm_prompts.benchmark.agents.adapter import (
    GUARD_ARGV,
    USER_ARGV,
    USER_CONFIG,
    ModelNotSet,
    user_config,
)
from llm_prompts.benchmark.agents.files import (
    copy_login,
    read_json,
    run_steps,
    write_json,
)
from llm_prompts.benchmark.cell.env import host_env
from llm_prompts.benchmark.paths import live_home
from llm_prompts.benchmark.runner.events import (
    CallLog,
    ContextMeter,
    FirstText,
    count,
    mcp_name,
    parse_line,
)
from llm_prompts.benchmark.types import (
    PreparedCell,
    Scenario,
    Session,
    Tokens,
    Trace,
)

BUILTIN_TOOLS = {
    "bash": "Bash",
    "read": "Read",
    "edit": "Edit",
    "write": "Write",
    "grep": "Grep",
    "find": "Glob",
}
FAILED_STOP_REASONS = {"error", "aborted"}
HOOK_MESSAGE_TYPE = "cline-hooks"
DELEGATION_TOOLS = ("fork", "fork_resume", "fork_steer", "fork_cancel")
FEATURE_EXTENSIONS = ("test-output-fold",)
FORK_MODE = "warm-fork"
FORK_SUMMARY_MODE = "warm-fork-summary"
FEATURE_OFF_ENV = {
    "context-dedupe": {"CONTEXT_DEDUPE": "off"},
    "context-fold": {"CONTEXT_FOLD": "off"},
    "delegate-checkpoint-nudge": {"PI_CONTEXT_CHECKPOINT_NUDGE": "off"},
}
CACHE_WARMING = "cache-warming"
USER_USAGE = "bench-user-usage.jsonl"
FEATURES = (
    *FEATURE_EXTENSIONS,
    FORK_MODE,
    FORK_SUMMARY_MODE,
    *FEATURE_OFF_ENV,
    CACHE_WARMING,
)
PERMISSION_CONFIG = Path(".pi/agent/extensions/pi-permission-system/config.json")
PATH_EDIT_TOOLS = ("edit", "write", "path_write")
FORK_FILES = Path(".pi/agent/pi-context")
SUMMARY_USAGE = "summary-usage.json"
USAGE_KEYS = ("input", "output", "cacheRead", "cacheWrite")
CONTEXT_KEYS = ("input", "cacheRead", "cacheWrite")


def _text(message: Mapping[str, object]) -> str:
    content = message.get("content")
    blocks = content if isinstance(content, list) else []
    return "".join(
        str(block.get("text", ""))
        for block in blocks
        if isinstance(block, dict) and block.get("type") == "text"
    )


def _cost(usage: object) -> float | None:
    cost = usage.get("cost") if isinstance(usage, dict) else None
    total = cost.get("total") if isinstance(cost, dict) else None
    if isinstance(total, int | float) and not isinstance(total, bool):
        return float(total)
    return None


def _plus(total: float | None, usage: object) -> float | None:
    """Return ``total`` plus the cost of ``usage``, or None once any usage has no cost."""
    cost = _cost(usage)
    return None if total is None or cost is None else total + cost


def _add_usage(
    totals: list[int], call_usage: object, cost_usd: float | None
) -> float | None:
    """Add the tokens of ``call_usage`` to ``totals`` and return ``cost_usd`` plus its cost."""
    for i, key in enumerate(USAGE_KEYS):
        totals[i] += count(call_usage, key)
    total = _cost(call_usage)
    return cost_usd if total is None else (cost_usd or 0.0) + total


def with_user_usage(trace: Trace, path: Path) -> Trace:
    """Return ``trace`` with the usage the model playing the user wrote to ``path`` added to its totals and kept apart in its user fields."""
    lines = path.read_text().splitlines() if path.exists() else []
    if not lines:
        return trace
    usage = list(dataclasses.astuple(trace.tokens))
    user_usage = [0, 0, 0, 0]
    user_cost: float | None = 0.0
    for line in lines:
        entry = json.loads(line)
        _add_usage(usage, entry, None)
        _add_usage(user_usage, entry, None)
        user_cost = _plus(user_cost, entry)
    return dataclasses.replace(
        trace,
        tokens=Tokens(*usage),
        cost_usd=(
            trace.cost_usd + user_cost
            if trace.cost_usd is not None and user_cost is not None
            else trace.cost_usd
        ),
        user_tokens=sum(user_usage),
        user_cost_usd=user_cost,
    )


def _written_at(entry: Mapping[str, object]) -> float:
    """Return the epoch seconds a session entry was written, or 0 when it has no valid time."""
    message = entry.get("message")
    if isinstance(message, dict):
        return count(message, "timestamp") / 1000
    try:
        return datetime.fromisoformat(str(entry.get("timestamp"))).timestamp()
    except ValueError:
        return 0.0


def _fork_entries(files: Path, since: float) -> Iterator[Mapping[str, object]]:
    """Yield the messages and usage entries a fork wrote to its sessions in ``files`` since ``since``, without the entries it was seeded with, or the session it continues for a cold worker."""
    handshake = read_json(files / "handshake.json", strict=False)
    inherited = handshake.get("inherited") or handshake.get("billedFrom")
    for session in (*files.glob("seed.jsonl"), *files.glob("session/**/*.jsonl")):
        entries = [
            e for line in session.read_text().splitlines() if (e := parse_line(line))
        ]
        ids = [entry.get("id") for entry in entries]
        for entry in entries[ids.index(inherited) + 1 if inherited in ids else 0 :]:
            if (
                entry.get("type") in ("message", "usage")
                and _written_at(entry) >= since
            ):
                yield entry


BEDROCK_PROVIDER = "amazon-bedrock"
LIST_MODELS_TIMEOUT_S = 60


def _listed_models(query: str, timeout_s: int) -> list[tuple[str, str]]:
    """Return the (provider, model) rows pi's built-in providers list for ``query``, best match first."""
    listing = subprocess.run(
        ["pi", "-ne", "--offline", "--list-models", query],
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout_s,
    )
    return [
        (cells[0], cells[1])
        for row in listing.stdout.splitlines()[1:]
        if len(cells := row.split()) > 1
    ]


@functools.cache
def _haiku_for(judge: str) -> str:
    """Return the newest Claude Haiku pi lists on the provider of ``judge`` with its id prefix, or ``judge`` when pi lists none."""
    prefix, claude, _ = judge.partition("claude-")
    if not claude:
        return judge
    providers = {
        p for p, m in _listed_models(judge, LIST_MODELS_TIMEOUT_S) if m == judge
    }
    haikus = sorted(
        (
            model
            for provider, model in _listed_models("haiku", LIST_MODELS_TIMEOUT_S)
            if provider in providers and model.startswith(f"{prefix}claude-haiku-")
        ),
        key=lambda model: [int(n) for n in re.findall(r"\d+", model)],
    )
    return haikus[-1] if haikus else judge


def _claude_region() -> str | None:
    env = read_json(live_home() / ".claude" / "settings.json", strict=False).get("env")
    region = env.get("AWS_REGION") if isinstance(env, dict) else None
    return region if isinstance(region, str) and region else None


def _pi_default_model() -> str:
    """Return the default model in the user's own pi settings."""
    path = live_home() / ".pi" / "agent" / "settings.json"
    model = read_json(path, strict=False).get("defaultModel")
    if isinstance(model, str) and model:
        return model
    raise ModelNotSet(f"pi has no default model: set defaultModel in {path}")


class PiAdapter:
    template_name = "pi"
    cumulative_cost = False
    shared_dirs: tuple[Path, ...] = (Path(".pi/agent/npm"), Path(".npm"))
    git_packages: Path | None = Path(".pi/agent/git")
    mcp_config = Path(".pi/agent/mcp.json")

    @property
    def default_model(self) -> str:
        return _pi_default_model()

    @property
    def judge_model(self) -> str:
        """Return the default model, as its Bedrock inference profile when it is a bare Anthropic id."""
        model = _pi_default_model()
        return f"global.{model}" if model.startswith("anthropic.") else model

    @property
    def user_model(self) -> str:
        """Return the newest Claude Haiku pi lists on the judge model's provider with its id prefix, or the judge model when pi lists none."""
        return _haiku_for(self.judge_model)

    def point_memory(self, home: Path, url: str) -> None:
        config_path = home / self.mcp_config
        config = read_json(config_path)
        config.setdefault("mcpServers", {})["memory"] = {"url": url}
        write_json(config_path, config)

    def install_guard(self, template_dir: Path) -> None:
        """Install the Bash guard, and let edits to rule and skill files run without a prompt that nobody answers."""
        config_path = template_dir / PERMISSION_CONFIG
        config = read_json(config_path)
        permission = config.setdefault("permission", {})
        for tool in PATH_EDIT_TOOLS:
            permission[tool] = {"*": "allow"}
        write_json(config_path, config)
        agent_dir = template_dir / ".pi" / "agent"
        (agent_dir / "extensions").mkdir(parents=True, exist_ok=True)
        extension = resources.files("llm_prompts.benchmark.guard") / "pi.ts"
        (agent_dir / "extensions" / "bench-guard.ts").write_text(extension.read_text())
        (agent_dir / "bench-guard.json").write_text(
            json.dumps({"argv": GUARD_ARGV}, indent=2) + "\n"
        )

    def install_user(self, home: Path, scenario: Scenario) -> None:
        """Install the extension that answers ask_user with a model playing the user, given the task, the brief and the model."""
        agent_dir = home / ".pi" / "agent"
        (agent_dir / "extensions").mkdir(parents=True, exist_ok=True)
        extension = resources.files("llm_prompts.benchmark.guard") / "user.ts"
        name = Path(USER_CONFIG).with_suffix(".ts").name
        (agent_dir / "extensions" / name).write_text(extension.read_text())
        write_json(
            agent_dir / USER_CONFIG,
            {"argv": USER_ARGV, **user_config(scenario, self.user_model)},
        )
        (agent_dir / USER_USAGE).unlink(missing_ok=True)

    def install_features(self, home: Path, features: Mapping[str, bool]) -> None:
        """Drop the extensions of the features that ``features`` turns off, turn cache warming off when it turns that off, and run every fork warm, cold, or cold with a summary as ``features`` sets the warm fork."""
        agent_dir = home / ".pi" / "agent"
        if features.get(CACHE_WARMING, True) is False:
            settings = read_json(agent_dir / "settings.json")
            settings["cacheWarming"] = "off"
            write_json(agent_dir / "settings.json", settings)
        for name in FEATURE_EXTENSIONS:
            if features.get(name, True) is False:
                (agent_dir / "extensions" / f"{name}.ts").unlink(missing_ok=True)
        fork_modes = [
            name for name in (FORK_MODE, FORK_SUMMARY_MODE) if name in features
        ]
        if len(fork_modes) > 1:
            raise ValueError(
                f"pi measures one fork feature at a time: drop {fork_modes[1]} or {fork_modes[0]}"
            )
        for name in fork_modes:
            extension = resources.files("llm_prompts.benchmark.guard") / "fork_mode.ts"
            (agent_dir / "extensions").mkdir(parents=True, exist_ok=True)
            (agent_dir / "extensions" / "bench-fork-mode.ts").write_text(
                extension.read_text()
            )
            write_json(
                agent_dir / "bench-fork-mode.json",
                {"warm": features[name], "summary": name == FORK_SUMMARY_MODE},
            )

    def copy_logins(self, home: Path) -> tuple[Path, ...]:
        return run_steps(
            (
                lambda: copy_login(
                    live_home() / ".pi" / "agent" / "auth.json",
                    home / ".pi" / "agent" / "auth.json",
                ),
            )
        )

    def judge_argv(self, system_prompt: str) -> list[str]:
        return [
            "pi", "-p", "--mode", "json", "--no-session", "-nt", "-ne", "-ns", "-nc", "--no-mcp",
            "--offline", "--thinking", "off", "--system-prompt", system_prompt,
        ]  # fmt: skip

    def judge_env(self, model: str, timeout_s: int) -> dict[str, str]:
        """Return the host env without the agent host and Git vars, plus the Claude region when pi resolves ``model`` to Bedrock."""
        env = host_env()
        if "AWS_REGION" in env:
            return env
        rows = _listed_models(model, timeout_s)
        if rows and rows[0][0] == BEDROCK_PROVIDER and (region := _claude_region()):
            env["AWS_REGION"] = region
        return env

    def sets_up_provider(self, prompts: Path) -> bool:
        """Return whether the overlay's pi settings choose a default model provider."""
        return "defaultProvider" in read_json(
            prompts / "pi" / "settings.json", strict=False
        )

    def command(
        self,
        prepared: PreparedCell,
        scenario: Scenario,
        model: str,
        session: Session | None = None,
    ) -> list[str]:
        """Return the pi argv for the scenario, saving the session when one is given."""
        if session is None:
            session_args = ["--no-session"]
        else:
            fork = ["--fork", session.fork] if session.fork else []
            session_args = [*fork, "--session-id", session.id]
        excluded = [] if scenario.delegation else DELEGATION_TOOLS
        return [
            "pi",
            "--mode",
            "json",
            "--model",
            model,
            *session_args,
            "--offline",
            *(["--exclude-tools", ",".join(excluded)] if excluded else []),
            scenario.prompt,
        ]

    def add_delegates(self, trace: Trace, home: Path, since: float) -> Trace:
        """Return ``trace`` with the usage of the model playing the user, and the usage and tool calls that forks wrote to their sessions in ``home`` since ``since``, with the summary call each started with, and the seconds from each fork's spawn, when it wrote its handshake, to its first model call."""
        log = CallLog(BUILTIN_TOOLS)
        trace = with_user_usage(trace, home / ".pi" / "agent" / USER_USAGE)
        usage = list(dataclasses.astuple(trace.tokens))
        cost_usd = trace.cost_usd
        start_contexts = []
        start_s = []
        fork_costs = []
        fork_calls = []
        for handshake in sorted((home / FORK_FILES).glob("*/handshake.json")):
            spawned_ms = handshake.stat().st_mtime * 1000
            calls = []
            fork_cost: float | None = 0.0
            for entry in _fork_entries(handshake.parent, since):
                if entry.get("type") == "usage":
                    cost_usd = _add_usage(usage, entry.get("usage"), cost_usd)
                    fork_cost = _plus(fork_cost, entry.get("usage"))
                    continue
                message = entry.get("message")
                if not isinstance(message, dict):
                    continue
                match message.get("role"):
                    case "toolResult":
                        log.end(
                            str(message.get("toolCallId")),
                            message.get("isError"),
                            message.get("content"),
                        )
                    case "assistant":
                        call_usage = message.get("usage")
                        cost_usd = _add_usage(usage, call_usage, cost_usd)
                        fork_cost = _plus(fork_cost, call_usage)
                        calls.append(
                            (
                                count(message, "timestamp"),
                                sum(count(call_usage, key) for key in CONTEXT_KEYS),
                            )
                        )
                        content = message.get("content")
                        for block in content if isinstance(content, list) else []:
                            if (
                                isinstance(block, dict)
                                and block.get("type") == "toolCall"
                            ):
                                log.start(
                                    str(block.get("id")),
                                    str(block.get("name", "")),
                                    block.get("arguments"),
                                    count(message, "timestamp") / 1000,
                                    subagent=True,
                                )
            if summary := read_json(handshake.parent / SUMMARY_USAGE, strict=False):
                cost_usd = _add_usage(usage, summary, cost_usd)
                fork_cost = _plus(fork_cost, summary)
            if calls:
                fork_costs.append(fork_cost)
                fork_calls.append(len(calls))
                start_contexts.append(min(calls)[1])
                if since_spawn := [at for at, _ in calls if at >= spawned_ms]:
                    start_s.append((min(since_spawn) - spawned_ms) / 1000)
        return dataclasses.replace(
            trace,
            tool_calls=tuple(
                sorted((*trace.tool_calls, *log.calls()), key=lambda call: call.at)
            ),
            tokens=Tokens(*usage),
            cost_usd=cost_usd,
            fork_start_contexts=tuple(start_contexts),
            fork_start_s=tuple(start_s),
            fork_costs_usd=tuple(fork_costs),
            fork_calls=tuple(fork_calls),
        )

    def replied(self, line: str) -> bool:
        event = parse_line(line)
        message = event.get("message") if event else None
        return (
            event is not None
            and event.get("type") == "message_end"
            and isinstance(message, dict)
            and message.get("role") == "assistant"
        )

    def tool_started(self, line: str) -> list[str]:
        event = parse_line(line)
        if event is None or event.get("type") != "tool_execution_start":
            return []
        return [mcp_name(str(event.get("toolName", "")), BUILTIN_TOOLS)]

    def parse(self, lines: Iterable[tuple[float, str]], wall_s: float) -> Trace:
        log = CallLog(BUILTIN_TOOLS)
        meter = ContextMeter()
        first = FirstText("toolCall")
        usage = [0, 0, 0, 0]
        final_text = model = ""
        stop_reason = ""
        error = ""
        cost_usd: float | None = None
        settled = False
        injected: list[str] = []
        turns = 0
        for at, line in lines:
            event = parse_line(line)
            if event is None:
                continue
            match event.get("type"):
                case "tool_execution_start":
                    log.start(
                        str(event.get("toolCallId")),
                        str(event.get("toolName", "")),
                        event.get("args"),
                        at,
                    )
                case "tool_execution_end":
                    result = event.get("result")
                    log.end(
                        str(event.get("toolCallId")),
                        event.get("isError"),
                        result.get("content") if isinstance(result, dict) else None,
                    )
                case "message_end" if (
                    isinstance(event.get("message"), dict)
                    and event["message"].get("role") == "custom"
                    and event["message"].get("customType") == HOOK_MESSAGE_TYPE
                ):
                    injected.append(str(event["message"].get("content", "")))
                case "message_end" if (
                    isinstance(event.get("message"), dict)
                    and event["message"].get("role") == "assistant"
                ):
                    message = event["message"]
                    turns += 1
                    call_usage = message.get("usage")
                    for i, key in enumerate(USAGE_KEYS):
                        usage[i] += count(call_usage, key)
                    meter.add(sum(count(call_usage, key) for key in CONTEXT_KEYS))
                    if (total := _cost(call_usage)) is not None:
                        cost_usd = (cost_usd or 0.0) + total
                    model = str(message.get("model", ""))
                    final_text = _text(message)
                    first.add(message.get("content"))
                    stop_reason = str(message.get("stopReason", ""))
                    error = (
                        str(message.get("errorMessage", ""))
                        if stop_reason in FAILED_STOP_REASONS
                        else ""
                    )
                case "entry_appended" if (
                    isinstance(event.get("entry"), dict)
                    and event["entry"].get("type") == "usage"
                ):
                    cost_usd = _add_usage(usage, event["entry"].get("usage"), cost_usd)
                case "agent_settled":
                    settled = True
        failed = not settled or stop_reason in FAILED_STOP_REASONS
        return Trace(
            tool_calls=log.calls(),
            final_text=final_text,
            first_text=first.text,
            tokens=Tokens(*usage),
            wall_s=wall_s,
            model=model,
            exit_code=int(failed),
            injected_context="\n\n".join(injected),
            error=error,
            context=meter.peak,
            start_context=meter.start,
            cost_usd=cost_usd,
            turns=turns,
        )
