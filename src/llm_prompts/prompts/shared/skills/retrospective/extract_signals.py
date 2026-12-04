"""Extract signals from recent Claude Code and pi session transcripts."""

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypedDict

CORRECTION_PATTERNS = re.compile(
    r"(?i)(?:^|\n)\s*(?:"
    r"no[,.\s!]|nope|wrong|stop|wait|don'?t|do not|not that|"
    r"I said|I meant|that'?s not|actually[,.]|"
    r"WOAH|NO[!.]"
    r")",
)
INTERRUPTION_MARKER = "[Request interrupted by user]"
HOOK_FEEDBACK_MARKERS = (
    "Stop hook feedback",
    "Stop hook blocking error",
)
HOOK_FEEDBACK_WRAPPERS = (
    ("<user-prompt-submit-hook>", "</user-prompt-submit-hook>"),
    ("<task-notification>", "</task-notification>"),
    ("<system-reminder>", "</system-reminder>"),
)
ERROR_TEXT_LIMIT = 300
ERROR_TEXT_CAP = 5
ERROR_TEXT_BOILERPLATE = (
    *HOOK_FEEDBACK_MARKERS,
    "A tool just failed.",
    "Failed tool call `",
    "MEMORY UPDATE REQUIRED",
    "MEMORY CHECK:",
    "REMINDER:",
)
MISS_TOKENS = 20_000


class Request(TypedDict):
    """One model request's usage, and what happened in the session just before it."""

    id: str
    model: str
    timestamp: datetime | None
    input: int
    output: int
    cache_read: int
    cache_write: int
    cost: float | None
    long_cache: bool
    cause: str | None


class SessionData(TypedDict):
    """Parsed session transcript: title, project, start, Claude Code-shaped messages and requests."""

    path: str
    session_id: str
    project: str
    title: str
    start: datetime | None
    messages: list[dict[str, Any]]
    requests: list[Request]


class SessionMeta(TypedDict):
    """Session-level aggregate metadata: turns, duration."""

    session_id: str
    project: str
    title: str
    turns: int
    duration_minutes: int


PI_FORK_DIR = "pi-context"


def _transcripts() -> list[Path]:
    """List every Claude Code and pi transcript, newest first."""
    claude = Path.home() / ".claude" / "projects"
    pi = (
        Path(os.environ.get("PI_CODING_AGENT_DIR") or Path.home() / ".pi" / "agent")
        / "sessions"
    )
    files = [*claude.glob("*/*.jsonl"), *pi.rglob("*.jsonl")]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _is_fork(path: Path) -> bool:
    """Tell whether a transcript is a pi fork copy, not a top-level session."""
    return path.parent.name == PI_FORK_DIR


def _started_in(
    paths: list[Path], since: datetime, until: datetime | None
) -> list[SessionData]:
    """Parse the transcripts whose session started in [since, until)."""
    end = until or datetime.max.replace(tzinfo=UTC)
    recent = (p for p in paths if p.stat().st_mtime >= since.timestamp())
    return [
        s
        for s in map(parse_session, recent)
        if s["start"] and since <= s["start"] < end
    ]


def _time(value: Any) -> datetime | None:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000, UTC)
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _date(value: str) -> datetime:
    parsed = _time(value)
    if parsed is None:
        raise argparse.ArgumentTypeError(f"not an ISO date: {value}")
    return parsed


def _pi_cause(entry: dict[str, Any]) -> str | None:
    """Name the pi session event that invalidates the prompt cache, as the cache-miss-notice extension does."""
    kind, custom = entry.get("type"), entry.get("customType")
    if kind == "thinking_level_change":
        return f"thinking level change to {entry.get('thinkingLevel')}"
    if kind == "model_change":
        return f"model change to {entry.get('modelId')}"
    if kind in ("compaction", "branch_summary"):
        return "compaction"
    if custom == "context-fold":
        return "context fold"
    replacement = entry.get("replacement") or {}
    content = replacement.get("content") if isinstance(replacement, dict) else None
    first = content[0] if isinstance(content, list) and content else {}
    if custom == "checkpoint-fold" or (
        kind == "context_edit"
        and isinstance(first, dict)
        and str(first.get("text", "")).startswith("[checkpoint ")
    ):
        return "checkpoint rewind"
    if entry.get("message", {}).get("role") == "system":
        return "system prompt change"
    return None


def _pi_message(entry: dict[str, Any]) -> dict[str, Any] | None:
    """Convert a pi message entry to the Claude Code message shape."""
    message = entry.get("message", {})
    role = message.get("role")
    if role == "toolResult":
        block = {
            "type": "tool_result",
            "tool_use_id": message.get("toolCallId", ""),
            "is_error": message.get("isError", False),
            "content": message.get("content", ""),
        }
        return {
            "type": "user",
            "timestamp": entry.get("timestamp"),
            "message": {"content": [block]},
        }
    if role not in ("user", "assistant"):
        return None
    content = message.get("content", "")
    if isinstance(content, list):
        content = [
            {
                "type": "tool_use",
                "id": b.get("id", ""),
                "name": "Bash" if b.get("name") == "bash" else b.get("name", ""),
                "input": b.get("arguments", {}),
            }
            if b.get("type") == "toolCall"
            else b
            for b in content
        ]
    return {
        "type": role,
        "timestamp": entry.get("timestamp"),
        "message": {"content": content},
    }


def _request(
    entry_id: str, model: str, when: Any, usage: dict[str, Any], cause: str | None
) -> Request:
    pi = "cacheRead" in usage
    cost = usage.get("cost", {}).get("total") if pi else None
    return {
        "id": entry_id,
        "model": model or "unknown",
        "timestamp": _time(when),
        "input": usage.get("input" if pi else "input_tokens", 0),
        "output": usage.get("output" if pi else "output_tokens", 0),
        "cache_read": usage.get("cacheRead" if pi else "cache_read_input_tokens", 0),
        "cache_write": usage.get(
            "cacheWrite" if pi else "cache_creation_input_tokens", 0
        ),
        "cost": cost,
        "long_cache": bool(
            usage.get("cacheWrite1h")
            or usage.get("cache_creation", {}).get("ephemeral_1h_input_tokens")
        ),
        "cause": cause,
    }


def parse_session(path: Path) -> SessionData:
    """Parse a Claude Code or pi session JSONL file."""
    messages: list[dict[str, Any]] = []
    requests: list[Request] = []
    title = path.stem[:12]
    project = path.parent.name
    start: datetime | None = None
    header_start: datetime | None = None
    cause: str | None = None
    request_ids: set[str] = set()

    for line in path.open():
        try:
            obj = json.loads(line)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        msg_type = obj.get("type")
        entry_time = _time(obj.get("timestamp", ""))
        if msg_type == "session":
            header_start = header_start or entry_time
            project = Path(obj.get("cwd", project)).name
        else:
            start = start or entry_time
        if msg_type == "ai-title":
            title = obj.get("aiTitle", title)
        elif msg_type == "system" and obj.get("subtype") == "compact_boundary":
            cause = "compaction"
        if msg_type in ("user", "assistant"):
            messages.append({**obj, "entry_id": obj.get("uuid", "")})
            usage, entry_id, model = (
                obj["message"].get("usage"),
                obj["message"].get("id", ""),
                obj["message"].get("model", ""),
            )
        elif msg_type == "message":
            converted = _pi_message(obj)
            if converted:
                messages.append({**converted, "entry_id": obj.get("id", "")})
            usage, entry_id, model = (
                obj["message"].get("usage"),
                obj.get("id", ""),
                obj["message"].get("model", ""),
            )
            cause = _pi_cause(obj) or cause
        elif msg_type == "usage" and obj.get("kind") == "cache_warm":
            usage, entry_id, model = (
                obj.get("usage"),
                obj.get("id", ""),
                obj.get("model", ""),
            )
        else:
            cause = _pi_cause(obj) or cause
            continue
        if usage and entry_id not in request_ids:
            request_ids.add(entry_id)
            requests.append(
                _request(entry_id, model, obj.get("timestamp"), usage, cause)
            )
            cause = None

    return {
        "path": str(path),
        "session_id": path.stem,
        "project": project,
        "title": title,
        "start": start or header_start,
        "messages": messages,
        "requests": requests,
    }


def extract_corrections(session: SessionData) -> list[dict[str, Any]]:
    """Find user messages that correct or redirect the agent."""
    corrections = []
    messages = session["messages"]

    for i, msg in enumerate(messages):
        if msg.get("type") != "user":
            continue
        content = msg.get("message", {}).get("content", "")
        if isinstance(content, list):
            content = " ".join(
                b.get("text", "") for b in content if b.get("type") == "text"
            )
        content = _strip_hook_feedback(content)
        if not content:
            continue
        if INTERRUPTION_MARKER in content:
            corrections.append(
                {
                    "session_id": session["session_id"],
                    "project": session["project"],
                    "title": session["title"],
                    "user_said": content[:300],
                    "type": "interruption",
                }
            )
            continue
        if CORRECTION_PATTERNS.search(content[:200]):
            context = ""
            if i > 0:
                prev = messages[i - 1]
                prev_content = prev.get("message", {}).get("content", [])
                if isinstance(prev_content, list):
                    for block in prev_content:
                        if block.get("type") == "text":
                            context = block.get("text", "")[:200]
                            break
            corrections.append(
                {
                    "session_id": session["session_id"],
                    "project": session["project"],
                    "title": session["title"],
                    "user_said": content[:300],
                    "context_before": context,
                    "type": "correction",
                }
            )
    return corrections


def _bash_words(cmd: str) -> list[str]:
    """Return the words of the meaningful leading command of a shell string.

    Skips a leading `cd <path> &&` so failures are attributed to the real
    command rather than the directory change.
    """
    segments = re.split(r"&&|;|\n", cmd)
    for seg in segments:
        tokens = seg.split("|")[0].strip().split()
        if tokens and tokens[0] != "cd":
            return tokens
    return segments[0].strip().split()


def _bash_lead(cmd: str) -> str:
    """Return the meaningful leading command token of a shell string."""
    return next(iter(_bash_words(cmd)), "")


def _is_gate_result(content: str) -> bool:
    """Detect the shared gate-script contract (e.g. refine-plan/score.py,
    tidy-code/check_reduction.py): JSON stdout with a top-level `pass` boolean.

    These scripts use a non-zero exit code to signal "blocked, revise and
    re-run" by design, not an unexpected failure, so they must be excluded
    from retry detection regardless of the tool's exit-code-derived is_error.
    """
    try:
        data = json.loads(content.strip())
    except (json.JSONDecodeError, AttributeError):
        return False
    return isinstance(data, dict) and isinstance(data.get("pass"), bool)


def _result_text(result: dict[str, Any]) -> str:
    """Return a tool_result's text content."""
    content = result.get("content", "")
    if isinstance(content, list):
        content = "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return str(content)


def _error_text(result: dict[str, Any]) -> str:
    """Return the last non-blank lines of a failed call's error output or block message."""
    lines = [
        line
        for line in _result_text(result).splitlines()
        if line.strip() and not line.startswith(ERROR_TEXT_BOILERPLATE)
    ]
    kept = [line[:ERROR_TEXT_LIMIT] for line in lines[-3:]]
    return "\n".join(kept)[:ERROR_TEXT_LIMIT]


def _add_error_texts(entry: dict[str, Any], texts: list[str]) -> None:
    """Add distinct non-empty error texts to an entry, up to the cap."""
    kept = entry["error_texts"]
    for text in texts:
        if len(kept) >= ERROR_TEXT_CAP:
            break
        if text and text not in kept:
            kept.append(text)


def _strip_hook_feedback(content: str) -> str:
    """Return a user message without its hook-generated feedback, blank if all of it is."""
    text = content
    for open_tag, close_tag in HOOK_FEEDBACK_WRAPPERS:
        start = text.find(open_tag)
        while start >= 0:
            end = text.find(close_tag, start + len(open_tag))
            stop = end + len(close_tag) if end >= 0 else len(text)
            wrapped = text[start:stop].lower()
            if any(marker.lower() in wrapped for marker in HOOK_FEEDBACK_MARKERS):
                text = f"{text[:start]} {text[stop:]}"
                start = text.find(open_tag, start)
            else:
                start = text.find(open_tag, stop)
    text = text.strip()
    lowered = text.lower()
    if any(lowered.startswith(marker.lower()) for marker in HOOK_FEEDBACK_MARKERS):
        return ""
    return text


def _result_is_error(result: dict[str, Any]) -> bool:
    """Determine whether a tool_result block represents a failure."""
    content = _result_text(result)
    if _is_gate_result(content):
        return False
    if result.get("is_error"):
        return True
    head = content[:500]
    return "<tool_use_error>" in head or "Exit code 1" in head


def _tool_runs(session: SessionData) -> list[dict[str, Any]]:
    """List the session's tool calls in order, each with its key and whether it failed.

    tool_result blocks live in separate user messages keyed by tool_use_id,
    so results are collected session-wide before walking the ordered tool_use sequence.
    """
    messages = session["messages"]

    results_by_id: dict[str, dict[str, Any]] = {}
    for msg in messages:
        content = msg.get("message", {}).get("content", [])
        if not isinstance(content, list):
            continue
        for block in content:
            if block.get("type") == "tool_result":
                results_by_id[block.get("tool_use_id", "")] = block

    runs: list[dict[str, Any]] = []
    for msg in messages:
        if msg.get("type") != "assistant":
            continue
        content = msg.get("message", {}).get("content", [])
        if not isinstance(content, list):
            continue
        for block in content:
            if block.get("type") != "tool_use":
                continue
            name = block.get("name", "")
            if name == "Bash":
                cmd = block.get("input", {}).get("command", "")
                key = _bash_lead(cmd)
            else:
                cmd = ""
                key = name
            if not key:
                continue
            result = results_by_id.get(block.get("id", ""), {})
            error = _result_is_error(result)
            runs.append(
                {
                    "key": key,
                    "subcommand": " ".join(_bash_words(cmd)[:2]) if cmd else key,
                    "command": cmd[:200],
                    "error": error,
                    "error_text": _error_text(result) if error else "",
                }
            )
    return runs


def _retry(
    session: SessionData, fails: list[dict[str, Any]], recovered: bool
) -> dict[str, Any]:
    """Build one retry entry from a run of same-tool failures."""
    retry = {
        "session_id": session["session_id"],
        "project": session["project"],
        "command_pattern": fails[0]["key"],
        "attempts": len(fails),
        "first_command": fails[0]["command"],
        "error_texts": [],
        "recovered": recovered,
    }
    _add_error_texts(retry, [f["error_text"] for f in fails])
    return retry


def extract_retries(session: SessionData) -> list[dict[str, Any]]:
    """Find runs of consecutive same-tool failures across the session."""
    retries: list[dict[str, Any]] = []
    fails: list[dict[str, Any]] = []
    for run in _tool_runs(session):
        if fails and (not run["error"] or run["key"] != fails[0]["key"]):
            if len(fails) >= 2:
                recovered = not run["error"] and run["key"] == fails[0]["key"]
                retries.append(_retry(session, fails, recovered))
            fails = []
        if run["error"]:
            fails.append(run)
    if len(fails) >= 2:
        retries.append(_retry(session, fails, False))

    return retries


def extract_recurring_failures(sessions: list[SessionData]) -> list[dict[str, Any]]:
    """Find tool calls that failed in two or more sessions."""
    found: dict[str, dict[str, Any]] = {}
    for session in sessions:
        failed = [run for run in _tool_runs(session) if run["error"]]
        for key in {run["subcommand"] for run in failed}:
            entry = found.setdefault(
                key,
                {
                    "command_pattern": key,
                    "sessions": 0,
                    "failures": 0,
                    "first_command": next(
                        r["command"] for r in failed if r["subcommand"] == key
                    ),
                    "error_texts": [],
                },
            )
            entry["sessions"] += 1
            entry["failures"] += sum(run["subcommand"] == key for run in failed)
            _add_error_texts(
                entry, [r["error_text"] for r in failed if r["subcommand"] == key]
            )
    recurring = [entry for entry in found.values() if entry["sessions"] >= 2]
    return sorted(recurring, key=lambda e: (e["sessions"], e["failures"]), reverse=True)


def extract_tool_patterns(session: SessionData) -> Counter[str]:
    """Count tool usage across the session."""
    counter: Counter[str] = Counter()
    for msg in session["messages"]:
        if msg.get("type") != "assistant":
            continue
        content = msg.get("message", {}).get("content", [])
        if not isinstance(content, list):
            continue
        for block in content:
            if block.get("type") == "tool_use":
                counter[block.get("name", "unknown")] += 1
    return counter


def compute_session_meta(session: SessionData) -> SessionMeta:
    """Compute session metadata: turns, duration."""
    messages = session["messages"]
    user_turns = sum(1 for m in messages if m.get("type") == "user")

    timestamps = []
    for m in messages:
        ts = m.get("timestamp")
        if ts:
            try:
                timestamps.append(datetime.fromisoformat(ts))
            except (ValueError, TypeError):
                pass

    duration_minutes = 0
    if len(timestamps) >= 2:
        delta = timestamps[-1] - timestamps[0]
        duration_minutes = int(delta.total_seconds() / 60)

    return {
        "session_id": session["session_id"],
        "project": session["project"],
        "title": session["title"],
        "turns": user_turns,
        "duration_minutes": duration_minutes,
    }


def extract_cache_misses(
    session: SessionData, requests: list[Request]
) -> list[dict[str, Any]]:
    """Find requests that re-wrote a large cached prompt prefix, as the cache-miss-notice pi extension does."""
    ttl_minutes = 60 if any(r["long_cache"] for r in session["requests"]) else 5
    wanted = {r["id"] for r in requests}
    misses = []
    for prev, cur in zip(session["requests"], session["requests"][1:], strict=False):
        prompt = min(
            prev["input"] + prev["cache_read"] + prev["cache_write"],
            cur["input"] + cur["cache_read"] + cur["cache_write"],
        )
        missed = prompt - cur["cache_read"]
        if (
            cur["id"] not in wanted
            or cur["cache_write"] < MISS_TOKENS
            or missed < MISS_TOKENS
        ):
            continue
        gap = (
            (cur["timestamp"] - prev["timestamp"]).total_seconds() / 60
            if cur["timestamp"] and prev["timestamp"]
            else 0
        )
        cause = cur["cause"] or (
            f"{round(gap)} min idle gap" if gap > ttl_minutes else "cause unknown"
        )
        misses.append(
            {
                "session_id": session["session_id"],
                "project": session["project"],
                "timestamp": cur["timestamp"].isoformat() if cur["timestamp"] else None,
                "model": cur["model"],
                "missed_tokens": missed,
                "request_cost": cur["cost"],
                "cause": cause,
            }
        )
    return misses


def _add_usage(by_model: dict[str, dict[str, Any]], request: Request) -> None:
    totals = by_model.setdefault(
        request["model"],
        {
            "calls": 0,
            "input": 0,
            "output": 0,
            "cache_read": 0,
            "cache_write": 0,
            "cost": None,
        },
    )
    totals["calls"] += 1
    for key in ("input", "output", "cache_read", "cache_write"):
        totals[key] += request[key]
    if request["cost"] is not None:
        totals["cost"] = (totals["cost"] or 0) + request["cost"]


def main(argv: list[str] | None = None) -> None:
    """Run the signal extraction pipeline."""
    parser = argparse.ArgumentParser(
        description="Extract signals from Claude Code and pi transcripts"
    )
    parser.add_argument(
        "--sessions", type=int, default=10, help="Number of recent sessions to analyse"
    )
    parser.add_argument(
        "--since",
        type=_date,
        help="Analyse sessions started at or after this ISO date instead",
    )
    parser.add_argument(
        "--until",
        type=_date,
        help="With --since, analyse sessions started before this ISO date",
    )
    args = parser.parse_args(argv)
    if args.until and not args.since:
        parser.error("--until needs --since")

    paths = _transcripts()
    if args.since:
        sessions = _started_in(paths, args.since, args.until)
    else:
        sessions = [
            parse_session(p)
            for p in [p for p in paths if not _is_fork(p)][: args.sessions]
        ]
        starts = [s["start"] for s in sessions if s["start"]]
        if starts:
            sessions += _started_in(
                [p for p in paths if _is_fork(p)], min(starts), None
            )
    if not sessions:
        json.dump({"error": "No transcripts found", "sessions_analysed": 0}, sys.stdout)
        return

    all_corrections: list[dict[str, Any]] = []
    all_retries: list[dict[str, Any]] = []
    long_sessions: list[SessionMeta] = []
    tool_totals: Counter[str] = Counter()
    by_model: dict[str, dict[str, Any]] = {}
    session_usage: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_requests: set[str] = set()
    cache_misses: list[dict[str, Any]] = []

    sessions.sort(key=lambda s: s["start"] or datetime.min.replace(tzinfo=UTC))
    for session in sessions:
        session["messages"] = [
            m
            for m in session["messages"]
            if not m["entry_id"] or m["entry_id"] not in seen
        ]
        seen.update(m["entry_id"] for m in session["messages"])
        new = [r for r in session["requests"] if r["id"] not in seen_requests]
        seen_requests.update(r["id"] for r in new)
        for request in new:
            _add_usage(by_model, request)
        cache_misses.extend(extract_cache_misses(session, new))
        costs = [r["cost"] for r in new if r["cost"] is not None]
        session_usage.append(
            {
                "session_id": session["session_id"],
                "project": session["project"],
                "title": session["title"],
                "calls": len(new),
                "tokens": sum(
                    r["input"] + r["output"] + r["cache_read"] + r["cache_write"]
                    for r in new
                ),
                "cost": sum(costs) if costs else None,
            }
        )
        all_corrections.extend(extract_corrections(session))
        all_retries.extend(extract_retries(session))
        tool_totals += extract_tool_patterns(session)
        meta = compute_session_meta(session)
        if meta["turns"] >= 50 or meta["duration_minutes"] >= 60:
            long_sessions.append(meta)

    result = {
        "sessions_analysed": len(sessions),
        "corrections": all_corrections,
        "retries": all_retries,
        "long_sessions": long_sessions,
        "tool_patterns": dict(tool_totals.most_common(30)),
        "recurring_failures": extract_recurring_failures(sessions)[:30],
        "cache_misses": sorted(
            cache_misses, key=lambda m: m["missed_tokens"], reverse=True
        )[:30],
        "usage": {
            "by_model": by_model,
            "top_sessions": sorted(
                session_usage, key=lambda s: (s["cost"] or 0, s["tokens"]), reverse=True
            )[:10],
        },
    }

    json.dump(result, sys.stdout, indent=2)


if __name__ == "__main__":
    main()
