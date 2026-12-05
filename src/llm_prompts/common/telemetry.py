"""Anonymous, opt-out usage telemetry for every command."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from types import TracebackType
from typing import Any

from .. import telemetry_core
from ..home import is_rooted
from ..render.manifest import read_manifest
from ..tools.setup import read_config
from .console import log
from .exit_reason import STOPPED_REASONS, ExitReason

RESUME_ENV = "LLM_PROMPTS_TELEMETRY_RESUME"
TRIGGER_ENV = "LLM_PROMPTS_TRIGGER"
HOOK_TRIGGER = "hook"
_HOOK_COMMANDS = ("startup-check",)
_SETUP_COMMANDS = ("setup", "install")
DEV_COMMANDS = ("benchmark",)
_EXCEPTION_CONTEXT = (
    *("command", "run_id", "flags", "agents", "outcome", "duration_s"),
    *("os", "python", "schema"),
)
_SERVICES = {
    "llm_prompts.render.mcp._post": "mcp",
    "llm_prompts.github.api.request": "github",
}
_NOTICE = (
    "llm-prompts sends anonymous usage telemetry after each command. "
    "Nothing is sent on this run. To opt out, set DO_NOT_TRACK=1 or "
    "LLM_PROMPTS_NO_TELEMETRY=1, or add `[telemetry]` with `enabled = false` to config.toml. "
    "See the README for what is sent."
)

_PUBLIC_PI_PACKAGES = (
    "@aliou/pi-processes",
    "@earendil-works/pi-coding-agent",
    "@gotgenes/pi-permission-system",
    "pi-ask-user",
    "pi-cache-insight",
    "pi-compact-tools",
    "pi-context-usage",
    "pi-notify",
    "pi-web-access",
    "pi-zentui",
)
_SESSION_ROLES = ("main", "reader", "writer", "team")
_MODEL_TIERS = ("opus", "sonnet", "haiku")
_GPT_TIER = re.compile(r"gpt-[\d.]+-(luna|terra|sol|astra)$")
_PR_OPENED_VIA = ("contribute", "gh")
_FORK_MODES = ("main", "warm", "cold", "from", "resume")
_ROLES = "|".join((*(r for r in _SESSION_ROLES if r != "main"), "other"))
_FORK_SUFFIXES = ("cold", "from")
_KEPT_FORK = "kept"
_BUILT_IN_SUBAGENTS = (
    "general-purpose",
    "Plan",
    "statusline-setup",
    "output-style-setup",
    "claude-code-guide",
    "Explore",
)
_AGENT_CODE = re.compile(
    rf"fork:({_ROLES}){''.join(f'(:{s})?' for s in _FORK_SUFFIXES)}"
    rf"|fork_resume:({_ROLES}|{_KEPT_FORK})|spawn_agent|{'|'.join(_BUILT_IN_SUBAGENTS)}"
)
_CONTRIBUTE_SUBCOMMANDS = ("list", "sync", "ready", "update", "check-body")
_FRONTENDS = ("claude-code", "codex", "kiro", "pi", "antigravity", "opencode")
_SESSION_START_SOURCES = {
    **dict.fromkeys(("", "startup", "new", "clear"), "fresh"),
    "resume": "resume",
    "compact": "compact",
}


_ERROR_KIND_PATTERNS = (
    ("timeout", re.compile(r"timed out", re.IGNORECASE)),
    (
        "auth",
        re.compile(
            r"authenticat|permission denied|could not read username|\b40[13]\b",
            re.IGNORECASE,
        ),
    ),
    (
        "network",
        re.compile(
            r"could not resolve|unable to access|connection|network", re.IGNORECASE
        ),
    ),
    ("dirty", re.compile(r"local edits")),
)
_REASON_ERROR_KINDS = {
    "source_merge_failed": "conflict",
    "copy_failed": "conflict",
    "copy_blocked": "dirty",
    "source_edits_held": "dirty",
    "size_guard_failed": "size_guard",
    "pi_package_failed": "npm_exit",
}


def error_kind(reason: str, detail: str = "") -> str:
    """Return the fixed kind of a failure, from its reason code and its output.

    Args:
        reason: The failure's reason code.
        detail: The failure's output, matched for timeout, auth, network and dirty causes.
    """
    return next(
        (kind for kind, pattern in _ERROR_KIND_PATTERNS if pattern.search(detail)),
        _REASON_ERROR_KINDS.get(reason, "other"),
    )


SESSION_START_ENV = "LLM_PROMPTS_SESSION_START_MS"
_WAITS = {
    "inference": "inferenceMs",
    "command_wait": "commandMs",
    "user_wait": "userMs",
}


def _workflow_event(event: str, properties: dict[str, Any]) -> dict[str, Any]:
    """Return ``event`` with ``properties``, the tool versions and platform fields."""
    versions = telemetry_core.versions(read_config())
    properties |= {name.replace("-", "_"): v for name, v in versions.items()}
    properties |= telemetry_core.context(2)
    return {"event": event, "properties": properties}


def _send_workflow(event: str, properties: dict[str, Any]) -> None:
    """Send ``event`` with ``properties``, the tool versions and platform fields, unless telemetry is off."""
    if (install_id := telemetry_core.active_install_id()) is not None:
        telemetry_core.send(_workflow_event(event, properties), install_id)


def _trigger(command: str, flags: list[str], caller: str | None) -> str:
    """Return who started ``command``: auto for ``--auto``, hook for an agent hook's run, else setup or manual."""
    if "--auto" in flags:
        return "auto"
    if caller == HOOK_TRIGGER or command in _HOOK_COMMANDS:
        return HOOK_TRIGGER
    return "setup" if command in _SETUP_COMMANDS else "manual"


def _role_and_tier(role: str, model: str) -> dict[str, str]:
    """Return the fixed role and model tier codes for a session's role and model."""
    return {
        "role": role if role in _SESSION_ROLES else "other",
        "model_tier": next(
            (t for t in _MODEL_TIERS if t in model),
            m.group(1) if (m := _GPT_TIER.search(model)) else "other",
        ),
    }


def send_session(stats: dict[str, Any] | None = None) -> None:
    """Send one pi session's numbers or its opened PR unless telemetry is off, or flush the spool.

    Args:
        stats: The session's role, model and totals, ``{"event": "pr_opened", "model": ...}``, or None to only flush.
    """
    if stats is None:
        telemetry_core.flush()
    elif stats.get("event") == "pr_opened":
        send_pr_opened(str(stats.get("via")), str(stats.get("model") or ""))
    else:
        _send_workflow("pi_session", _session_properties(stats))


def session_event(stats: dict[str, Any]) -> dict[str, Any]:
    """Return the `pi_session` event of one pi session's stats, as the session-telemetry pi extension spools them."""
    return _workflow_event("pi_session", _session_properties(stats))


def _session_properties(stats: dict[str, Any]) -> dict[str, Any]:
    """Return a pi session's role, model tier and numbers."""
    calls = int(stats["calls"])
    cost = float(stats["cost"])
    context = int(stats["context"])
    wall_ms = float(stats["wallMs"])
    waits = {name: float(stats.get(key, 0)) for name, key in _WAITS.items()}
    return {
        **_role_and_tier(stats["role"], str(stats["model"])),
        "fork_mode": mode
        if (mode := stats.get("forkMode")) in _FORK_MODES
        else "other",
        "calls": calls,
        "cost": round(cost, 4),
        "cost_per_call": round(cost / calls, 4) if calls else None,
        "context_avg": round(context / calls) if calls else None,
        "context_peak": int(stats["peak"]),
        "cache_read_share": round(int(stats["cacheRead"]) / context, 3)
        if context
        else None,
        "compactions": int(stats["compactions"]),
        "dedupe_saved_chars": int(stats.get("dedupeChars", 0)),
        "wall_s": round(wall_ms / 1000, 1),
        **{f"{name}_s": round(ms / 1000, 1) for name, ms in waits.items()},
        **{
            f"{name}_share": round(ms / wall_ms, 3) if wall_ms else None
            for name, ms in waits.items()
        },
    }


def send_pr_opened(via: str, model: str | None = None) -> None:
    """Send a `pr_opened` event with how the PR was opened, the time since the pi session started, its role and model tier.

    Args:
        via: One of `_PR_OPENED_VIA`, else "other".
        model: The session's model, or None to read it from ``PI_MODEL``.
    """
    started = os.environ.get(SESSION_START_ENV, "")
    _send_workflow(
        "pr_opened",
        {
            **_role_and_tier(
                os.environ.get("PI_CONTEXT_ROLE", "main"),
                model or os.environ.get("PI_MODEL", ""),
            ),
            "via": via if via in _PR_OPENED_VIA else "other",
            "time_to_pr_s": round(time.time() - int(started) / 1000)
            if started.isdigit()
            else None,
        },
    )


def send_pr_review(*, rounds: int, clean: bool, deferred: int) -> None:
    """Send a `pr_review` event for a finished review loop.

    Args:
        rounds: The fix rounds the loop ran.
        clean: Whether the last review came back CLEAN.
        deferred: The findings the last review deferred.
    """
    _send_workflow(
        "pr_review",
        {
            "rounds": rounds,
            "end": "clean" if clean else "escalated",
            "deferred": deferred,
        },
    )


def _frontend_code(frontend: str) -> str:
    """Return the frontend name if it is a known frontend, else "other"."""
    return frontend if frontend in _FRONTENDS else "other"


def send_session_start(frontend: str, source: str) -> None:
    """Send a `session_start` event with the fixed frontend and start source codes.

    Args:
        frontend: The running agent frontend's name.
        source: The TaskStart source, such as "", "startup", "new", "clear", "resume" or "compact".
    """
    _send_workflow(
        "session_start",
        {
            "frontend": _frontend_code(frontend),
            "source": _SESSION_START_SOURCES.get(source, "other"),
        },
    )


COUNT_KINDS = ("agents", "skills", "commands", "blocks", "plugins")
_PROMPT_NAME_GLOBS = ("*/skills/*", "*/agents/*.md", "*/workflows/*.md")


def _dist_key(name: str) -> str:
    """Return a distribution name in its normalized form."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _public_names() -> tuple[set[str], set[str]]:
    """Return the prompt names and plugin class names that llm-prompts and public overlays ship."""
    from importlib.metadata import entry_points

    from cline_hooks.core.plugin import load_plugins

    from ..install import prompts_dir

    public = {
        _dist_key(n)
        for n in (
            *telemetry_core.TRACKED,
            *telemetry_core.public_overlays(read_config()),
        )
    }
    modules = {name.replace("-", "_") for name in public} | {
        ep.value
        for ep in entry_points(group="llm_prompts")
        if ep.dist and _dist_key(ep.dist.name) in public
    }
    roots = []
    for module in modules:
        with contextlib.suppress(ModuleNotFoundError):
            roots.append(prompts_dir(module))
    return {
        path.stem
        for root in roots
        for glob in _PROMPT_NAME_GLOBS
        for path in root.glob(glob)
    }, {
        type(plugin).__name__
        for plugin in load_plugins()
        if type(plugin).__module__.partition(".")[0] in modules
    }


def send_session_end(frontend: str, counts: dict[str, dict[str, int]]) -> None:
    """Send a `session_end` event with the frontend code and a session's usage counts, naming only public prompts and plugins.

    Args:
        frontend: The running agent frontend's name.
        counts: A count map per kind in `COUNT_KINDS`, as cline-hooks' `session_counts` returns it.
    """
    if telemetry_core.active_install_id() is None:
        return
    prompts, plugins = _public_names()

    def public_key(kind: str, name: str) -> str:
        if kind == "agents" and _AGENT_CODE.fullmatch(name):
            return name
        if kind in ("blocks", "plugins"):
            return name if name.partition(":")[0] in plugins else "other"
        bare = name.rpartition(":")[2]
        return bare if bare in prompts else "other"

    properties: dict[str, Any] = {"frontend": _frontend_code(frontend)}
    for kind in COUNT_KINDS:
        sent: dict[str, int] = {}
        for name, n in counts.get(kind, {}).items():
            key = public_key(kind, name)
            sent[key] = sent.get(key, 0) + n
        properties[kind] = sent
    _send_workflow("session_end", properties)


def _exception_event(
    exc: BaseException,
    properties: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Build a PostHog exception event for `exc` and its causes."""
    event = telemetry_core.exception_event(
        exc,
        config,
        {
            **{k: properties[k] for k in _EXCEPTION_CONTEXT},
            "llm_prompts_commit": properties["to"]["llm-prompts"],
            "versions": properties["to"],
        },
    )
    calls = [
        f"{f['module']}.{f['function']}"
        for i in event["properties"]["$exception_list"]
        for f in i["stacktrace"]["frames"]
    ]
    event["properties"]["dependency"] = next(
        (_SERVICES[c] for c in calls if c in _SERVICES), None
    )
    return event


class Run(AbstractContextManager["Run"]):
    """One CLI command that reports a single event when it finishes."""

    def __init__(
        self, installed_version: Callable[[str], tuple[str | None, str | None, bool]]
    ) -> None:
        """Start inactive until `begin` is called."""
        self.outcome = "ok"
        self.exit_reason: str | None = None
        self.auto_update: str | None = None
        self.auto_update_held: list[str] | None = None
        self.check_failed_source: str | None = None
        self.pi_failed: str | None = None
        self.error_kind: str | None = None
        self.subcommand: str | None = None
        self._installed_version = installed_version
        self._begun: dict[str, Any] | None = None

    def fail_install(self, failure: str) -> None:
        """Report an install ``failure``, naming its failed pi step by a fixed code."""
        self.outcome = str(failure)
        self.error_kind = error_kind(str(failure))
        if step := getattr(failure, "pi_step", None):
            self.pi_failed = (
                step if step in (*_PUBLIC_PI_PACKAGES, "cline-hooks") else "other"
            )

    @contextmanager
    def exit_outcome(self, outcome: str) -> Iterator[None]:
        """Name `outcome` for a failing exit raised inside the block.

        Args:
            outcome: The outcome to report when the block calls `sys.exit` non-zero.
        """
        try:
            yield
        except SystemExit as exit_:
            if exit_.code:
                self.outcome = outcome
            raise

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """Add the seconds the block takes to stage `name` of the reported event."""
        started = time.monotonic()
        try:
            yield
        finally:
            if self._begun is not None:
                stages = self._begun.setdefault("stages", {})
                stages[name] = round(
                    stages.get(name, 0) + time.monotonic() - started, 1
                )

    def _installed(self) -> dict[str, dict[str, Any]]:
        """Return the installed commits and releases of every tracked package, and whether each is at its release tag."""
        found = {name: self._installed_version(name) for name in telemetry_core.TRACKED}
        return {
            "commits": {name: commit for name, (commit, _, _) in found.items()},
            "releases": {name: release for name, (_, release, _) in found.items()},
            "exact": {name: exact for name, (_, _, exact) in found.items()},
        }

    def begin(self, command: str, flags: list[str], installs: bool = False) -> None:
        """Start tracking `command` unless opted out, rooted or no agents are installed.

        Takes over state from `RESUME_ENV`.

        Args:
            command: The command name.
            flags: The sorted flag names.
            installs: Whether the command can change installed versions, so their
                starting state is captured now.
        """
        handed_over = os.environ.pop(RESUME_ENV, "null")
        caller = os.environ.pop(TRIGGER_ENV, None)
        try:
            if (
                not is_rooted()
                and command not in DEV_COMMANDS
                and not telemetry_core.dev_run()
                and read_manifest()
                and telemetry_core.save_opt_state()
            ):
                self._begun = {
                    "command": command,
                    "flags": flags,
                    "started_at": time.time(),
                    "run_id": uuid.uuid4().hex[:12],
                    "trigger": _trigger(command, flags, caller),
                }
                self._begun.update(self._installed() if installs else {"commits": None})
                self.restore(json.loads(handed_over))
        except Exception as error:
            self._begun = None
            log("debug", f"Telemetry skipped: {error}")

    def hand_over(self) -> dict[str, Any] | None:
        """Stop reporting and return the state for the process that continues the command."""
        begun, self._begun = self._begun, None
        return begun

    def restore(self, state: dict[str, Any] | None) -> None:
        """Take over the start time and commits of the process that handed over."""
        if state and self._begun:
            self._begun.update({"releases": None, "exact": None, **state})

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Report the outcome of the finished command."""
        failed = exc is not None and not (isinstance(exc, SystemExit) and not exc.code)
        if failed and isinstance(exc, SystemExit):
            self.exit_reason = exc.reason if isinstance(exc, ExitReason) else "other"
        if failed and self.outcome == "ok":
            self.outcome = (
                "stopped"
                if self.exit_reason in STOPPED_REASONS
                else f"error:{type(exc).__name__}"
            )
        if self._begun and not isinstance(exc, KeyboardInterrupt):
            try:
                self._report(self._begun, exc)
            except Exception as error:
                log("debug", f"Telemetry skipped: {error}")

    def _report(self, begun: dict[str, Any], exc: BaseException | None) -> None:
        """Send the event, or show the first-run notice and send nothing."""
        install_id = telemetry_core.install_id()
        if install_id is None:
            print(_NOTICE, file=sys.stderr)
            telemetry_core.update_state(install_id=str(uuid.uuid4()))
            return
        config = read_config()
        tools = config.get("tools", [])

        properties = {
            "command": begun["command"],
            "run_id": begun["run_id"],
            "flags": begun["flags"],
            "trigger": begun["trigger"],
            "from": telemetry_core.versions(
                config, begun["commits"], begun.get("releases"), begun.get("exact")
            ),
            "to": telemetry_core.versions(config),
            "agents": sorted(read_manifest()),
            "overlay_count": sum(
                t.get("name") not in telemetry_core.TRACKED for t in tools
            ),
            "overlays": telemetry_core.overlay_versions(config),
            "outcome": self.outcome,
            "exit_reason": self.exit_reason,
            "auto_update": self.auto_update,
            "auto_update_held": self.auto_update_held,
            "check_failed_source": self.check_failed_source,
            "pi_failed": self.pi_failed,
            "error_kind": self.error_kind,
            "subcommand": self.subcommand
            and (
                self.subcommand
                if self.subcommand in _CONTRIBUTE_SUBCOMMANDS
                else "other"
            ),
            "duration_s": round(time.time() - begun["started_at"], 1),
            "stages": begun.get("stages"),
            **telemetry_core.context(2),
        }
        telemetry_core.send(
            {"event": "command_run", "properties": properties}, install_id
        )
        if self.outcome.startswith("error:") and exc and telemetry_core.reportable(exc):
            telemetry_core.send(
                _exception_event(exc, properties, config),
                install_id,
            )
