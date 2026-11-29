"""The pi agent: its command line, output parsing and benchmark setup."""

from __future__ import annotations

import dataclasses
import json
import subprocess
from collections.abc import Iterable, Iterator, Mapping
from datetime import datetime
from importlib import resources
from pathlib import Path

from llm_prompts.benchmark.agents.adapter import GUARD_ARGV, ModelNotSet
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
    count,
    mcp_name,
    parse_line,
)
from llm_prompts.benchmark.types import (
    PrefixRead,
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
FEATURE_TOOLS = {"consult": ("consult",), "ghost": ("ghost_run",)}
FEATURE_EXTENSIONS = ("test-output-fold",)
FORK_MODE = "warm-fork"
FEATURE_OFF_ENV = {
    "context-fold": {"CONTEXT_FOLD": "off"},
    "shared-tasks": {"PI_CONTEXT_SHARED": "off"},
    "delegate-checkpoint-nudge": {"PI_CONTEXT_CHECKPOINT_NUDGE": "off"},
}
CACHE_WARMING = "cache-warming"
FEATURES = (
    *FEATURE_TOOLS,
    *FEATURE_EXTENSIONS,
    FORK_MODE,
    *FEATURE_OFF_ENV,
    CACHE_WARMING,
)
WORKER_TIER = "bench"
PERMISSION_CONFIG = Path(".pi/agent/extensions/pi-permission-system/config.json")
PATH_EDIT_TOOLS = ("edit", "write", "path_write")
FORK_FILES = Path(".pi/agent/pi-context")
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
    if (total := _cost(call_usage)) is not None:
        return (cost_usd or 0.0) + total
    return cost_usd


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


def _prefix_read(files: Path) -> PrefixRead | None:
    """Return how much of the stub's cached prefix the first request of the cold worker in ``files`` read, or None unless it continues a stub's session."""
    boundary = read_json(files / "handshake.json", strict=False).get("billedFrom")
    for session in files.glob("session/**/*.jsonl"):
        entries = [
            e for line in session.read_text().splitlines() if (e := parse_line(line))
        ]
        ids = [entry.get("id") for entry in entries]
        if boundary not in ids:
            continue
        at = ids.index(boundary) + 1
        usages = [
            [
                entry["message"].get("usage")
                for entry in part
                if entry.get("type") == "message"
                and isinstance(entry.get("message"), dict)
                and entry["message"].get("role") == "assistant"
            ]
            for part in (entries[:at], entries[at:])
        ]
        if usages[0] and usages[1]:
            stub, child = usages[0][-1], usages[1][0]
            return PrefixRead(
                count(stub, "cacheRead") + count(stub, "cacheWrite"),
                count(child, "cacheRead"),
            )
    return None


BEDROCK_PROVIDER = "amazon-bedrock"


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

    def install_features(self, home: Path, features: Mapping[str, bool]) -> None:
        """Drop the extensions of the features that ``features`` turns off, turn cache warming off when it turns that off, and run every fork warm or cold as ``features`` sets the warm fork, and name the model of the cold workers when it measures shared tasks."""
        agent_dir = home / ".pi" / "agent"
        if features.get(CACHE_WARMING, True) is False:
            settings = read_json(agent_dir / "settings.json")
            settings["cacheWarming"] = "off"
            write_json(agent_dir / "settings.json", settings)
        if "shared-tasks" in features:
            settings = read_json(agent_dir / "settings.json")
            provider = settings.get("defaultProvider", BEDROCK_PROVIDER)
            tiers_path = agent_dir / "pi-context" / "models.json"
            tiers = read_json(tiers_path, strict=False)
            tiers[WORKER_TIER] = f"{provider}/{_pi_default_model()}"
            write_json(tiers_path, tiers)
        for name in FEATURE_EXTENSIONS:
            if features.get(name, True) is False:
                (agent_dir / "extensions" / f"{name}.ts").unlink(missing_ok=True)
        if FORK_MODE in features:
            extension = resources.files("llm_prompts.benchmark.guard") / "fork_mode.ts"
            (agent_dir / "extensions").mkdir(parents=True, exist_ok=True)
            (agent_dir / "extensions" / "bench-fork-mode.ts").write_text(
                extension.read_text()
            )
            write_json(
                agent_dir / "bench-fork-mode.json", {"warm": features[FORK_MODE]}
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
        listing = subprocess.run(
            ["pi", "-ne", "--offline", "--list-models", model],
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_s,
        )
        rows = listing.stdout.splitlines()[1:2]
        if (
            rows
            and rows[0].split()[0] == BEDROCK_PROVIDER
            and (region := _claude_region())
        ):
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
        variant = prepared.cell.variant
        excluded = [
            *([] if scenario.delegation else DELEGATION_TOOLS),
            *(
                tool
                for name, tools in FEATURE_TOOLS.items()
                if variant.features.get(name, True) is False
                for tool in tools
            ),
        ]
        return [
            "pi",
            "--mode",
            "json",
            "--model",
            model,
            *session_args,
            "--offline",
            *(
                ["--exclude-tools", ",".join(dict.fromkeys(excluded))]
                if excluded
                else []
            ),
            scenario.prompt,
        ]

    def add_delegates(self, trace: Trace, home: Path, since: float) -> Trace:
        """Return ``trace`` with the usage and tool calls that forks wrote to their sessions in ``home`` since ``since``, and the seconds from each fork's spawn, when it wrote its handshake, to its first model call."""
        log = CallLog(BUILTIN_TOOLS)
        usage = list(dataclasses.astuple(trace.tokens))
        cost_usd = trace.cost_usd
        prefix_reads = []
        start_contexts = []
        start_s = []
        fork_costs = []
        fork_calls = []
        for handshake in sorted((home / FORK_FILES).glob("*/handshake.json")):
            spawned_ms = handshake.stat().st_mtime * 1000
            if (prefix := _prefix_read(handshake.parent)) is not None:
                prefix_reads.append(prefix)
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
            prefix_reads=tuple(prefix_reads),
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
                    if event.get("toolName") == "consult" and isinstance(result, dict):
                        details = result.get("details")
                        expert = (
                            details.get("usage") if isinstance(details, dict) else None
                        )
                        for i, key in enumerate(USAGE_KEYS):
                            usage[i] += count(expert, key)
                        if (total := _cost(expert)) is not None:
                            cost_usd = (cost_usd or 0.0) + total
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
