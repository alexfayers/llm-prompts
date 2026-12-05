"""Cline-hooks plugin that auto-reinstalls when installed prompt files are edited."""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import subprocess
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from cline_hooks.core.plugin import HookResult, HooksPlugin, UserFacingNote
from cline_hooks.core.protocol import get_protocol
from cline_hooks.core.vocabulary import CanonicalTool

from ..common.python_argv import python_argv
from ..guards.commit_guard import creates_pr
from ..render.manifest import read_manifest
from ..tools.setup import _CHANGELOG_PREFIX, _UPDATE_INSTRUCTION
from .remedies import REAPPLY_INSTRUCTION, SIZE_REMEDY

logger = logging.getLogger("hooks.llm-prompts")

_WRITE_TOOLS = frozenset(
    {"replace_in_file", "write_to_file", "Edit", "Write", "MultiEdit"}
)
_GATED_EDIT_TOOLS = frozenset({"write_to_file", "replace_in_file"})
_DIFF_BLOCK = re.compile(
    r"------- SEARCH\n(.*?)\n?=======\n(.*?)\n\+\+\+\+\+\+\+ REPLACE", re.DOTALL
)
_WRITE_PREFIX = "------- SEARCH\n=======\n"
_WRITE_SUFFIX = "\n+++++++ REPLACE"
_GATED_PARENT_DIRS = frozenset({"rules", "workflows", "skills", "agents"})
_UPDATE_CHECK_INTERVAL = 2 * 60 * 60
_SHOWN_SESSIONS_KEPT = 50
_FAILED_CHECK_RETRY_SECONDS = 10 * 60
_LOCK_WAIT_SECONDS = 5.0
_LOCK_POLL_SECONDS = 0.05
_DEBOUNCED_TASK_START_SOURCES = frozenset({"resume", "compact"})
_AUTO_UPDATE_STARTED = (
    "llm-prompts is updating in the background. "
    "Reload once it finishes to use the new version."
)
_AUTO_UPDATE_SKIPPED = {
    "check-failed": "its update check failed. Run `llm-prompts update`.",
}
_AUTO_UPDATE_HELD = {
    "session": "a live agent session holds its checkout. "
    "Run `llm-prompts update` once that session ends.",
    "local-changes": "its checkout has unpushed commits or edits, which an update would reset. "
    "Push or drop them, then run `llm-prompts update`.",
}
_HEADLESS_ENTRYPOINTS = frozenset({"sdk-cli", "sdk-ts", "sdk-py"})
_REFRESH = (
    "import sys; from llm_prompts.hooks.reinstall import refresh_update_check; "
    "refresh_update_check(*sys.argv[1:])"
)


def _size_warning(path: Path) -> str | None:
    """Return a warning when the gated prompt file at `path` is over a prompt-size threshold.

    Args:
        path: A file a shell call changed.

    Returns:
        The warning naming each breached metric, or None when the file is not
        a gated prompt source, passes, or cannot be read or measured.
    """
    if not _looks_like_prompt_source(path):
        return None
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    from ..size.guard import check_source, format_report

    try:
        result = check_source(path, content)
    except (Exception, SystemExit):
        logger.warning("Failed to measure prompt size for %s", path)
        return None
    if result.passed:
        return None
    return (
        "Warning: a shell call put this prompt file over the prompt-size guard.\n"
        + format_report(result.violations)
        + SIZE_REMEDY
    )


def _is_headless() -> bool:
    """Return True when the session is headless or has opted out of update checks."""
    return (
        os.environ.get("CLAUDE_CODE_ENTRYPOINT") in _HEADLESS_ENTRYPOINTS
        or os.environ.get("LLM_PROMPTS_NO_UPDATE_CHECK") == "1"
    )


def _looks_like_prompt_source(path: Path) -> bool:
    """Return True if `path` has the shape of a gated prompt source file.

    Args:
        path: Candidate file path.

    Returns:
        True if `path` is a ``.md`` file with a ``rules``, ``workflows``,
        ``skills``, or ``agents`` path component.
    """
    return path.suffix == ".md" and bool(_GATED_PARENT_DIRS & set(path.parts))


def _predicted_content(
    tool_name: object, parameters: dict[str, object], current_content: str
) -> str | None:
    """Reconstruct a write or edit call's post-edit content, or None if not reconstructable.

    Args:
        tool_name: The canonical tool name (``write_to_file`` or ``replace_in_file``).
        parameters: The canonical parameters, whose ``diff`` holds SEARCH/REPLACE blocks.
        current_content: The file's content before this call.

    Returns:
        The predicted post-edit content, or None when the call cannot be
        reconstructed faithfully: a write whose diff is not one
        `diff_envelope` block, or an edit with no blocks or a block whose
        SEARCH text is empty, absent or repeated.
    """
    diff = parameters.get("diff")
    if not isinstance(diff, str):
        return None
    if tool_name == "write_to_file":
        content = diff.removeprefix(_WRITE_PREFIX).removesuffix(_WRITE_SUFFIX)
        return content if diff == f"{_WRITE_PREFIX}{content}{_WRITE_SUFFIX}" else None

    blocks: list[tuple[str, str]] = _DIFF_BLOCK.findall(diff)
    if not blocks:
        return None

    content = current_content
    for search, replace_text in blocks:
        if not search or content.count(search) != 1:
            return None
        content = content.replace(search, replace_text, 1)
    return content


_BANNER_DIVIDER = "=" * 60
_BANNER_TITLE = r"""
 _ _                                                 _
 | | |_ __ ___        _ __  _ __ ___  _ __ ___  _ __ | |_ ___
 | | | '_ ` _ \ _____| '_ \| '__/ _ \| '_ ` _ \| '_ \| __/ __|
 | | | | | | | |_____| |_) | | | (_) | | | | | | |_) | |_\__ \
 |_|_|_| |_| |_|     | .__/|_|  \___/|_| |_| |_| .__/ \__|___/
                     |_|                       |_|
""".strip("\n")
_PR_URL = re.compile(r"/pull/\d+")
_UPDATE_LIST_HEADER = re.compile(r"(\[[^\]]+\] update available(?: \(.+\))?):")
_ANSI_COLOR = "\033[1;36m"  # bold cyan
_ANSI_RESET = "\033[0m"


def _shorten_for_user(message: str) -> str:
    """Keep an update message's header and changelog link, dropping its listed changes.

    Args:
        message: A single update message as built by ``_format_update_message``.

    Returns:
        The header and any changelog link line, or ``message`` unchanged when it lists nothing.
    """
    header, *rest = message.split("\n")
    if not (match := _UPDATE_LIST_HEADER.fullmatch(header)):
        return message
    links = rest[:1] if rest and rest[0].startswith(_CHANGELOG_PREFIX) else []
    return "\n".join([match[1], *links])


def _format_user_text(stripped_message: str) -> str:
    """Wrap update text in a colored header/footer banner so it's unmissable.

    Args:
        stripped_message: Update text with the model-directive instruction
            already removed.

    Returns:
        The message framed with a banner header and footer.
    """
    return (
        "\n"
        f"{_ANSI_COLOR}{_BANNER_DIVIDER}\n"
        f"{_BANNER_TITLE}\n"
        f"{_BANNER_DIVIDER}{_ANSI_RESET}\n"
        "\n"
        f"{stripped_message}\n"
        "\n"
        f"{_ANSI_COLOR}{_BANNER_DIVIDER}{_ANSI_RESET}"
    )


class _ReinstallDebouncer:
    """Tracks the last reinstall time via a stamp file to debounce across process invocations."""

    def __init__(
        self,
        stamp_path: Path | None = None,
        interval_seconds: float = _UPDATE_CHECK_INTERVAL,
        stamp_name: str = ".llm-prompts-update-check-stamp",
    ) -> None:
        if stamp_path is None:
            from cline_hooks.state.paths import get_data_dir

            stamp_path = get_data_dir() / stamp_name
        self._stamp = stamp_path
        self._notice_cache = stamp_path.with_name(stamp_path.name + ".notice")
        self._lock = stamp_path.with_name(stamp_path.name + ".lock")
        self._refresh_lock = stamp_path.with_name(stamp_path.name + ".refresh.lock")
        self._shown = stamp_path.with_name(stamp_path.name + ".shown")
        self._interval_seconds = interval_seconds

    def was_shown(self, task_id: str, messages: list[str]) -> bool:
        """Whether this session was already shown these update messages."""
        try:
            shown = json.loads(self._shown.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return isinstance(shown, dict) and shown.get(task_id) == messages

    def record_shown(self, task_id: str, messages: list[str]) -> None:
        """Record the update messages this session was shown, keeping recent sessions only."""
        try:
            shown = json.loads(self._shown.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            shown = {}
        if not isinstance(shown, dict):
            shown = {}
        shown.pop(task_id, None)
        shown[task_id] = messages
        recent = dict(list(shown.items())[-_SHOWN_SESSIONS_KEPT:])
        self._shown.parent.mkdir(parents=True, exist_ok=True)
        self._shown.write_text(json.dumps(recent), encoding="utf-8")

    def should_run(self) -> bool:
        """Return True if enough time has passed since the last run."""
        if not self._stamp.exists():
            return True
        try:
            last_run = float(self._stamp.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            return True
        return (time.time() - last_run) >= self._interval_seconds

    def moved(self, fingerprint: str) -> bool:
        """Return True if the installed versions moved since the cached notice."""
        cached: str = self._cache().get("fingerprint", "")
        return cached != fingerprint

    def retargeted(self, fingerprint: str) -> bool:
        """Return True if a source was added, removed or retargeted since the cached notice."""
        from ..cli import _fingerprint_versions

        cached: str = self._cache().get("fingerprint", "")
        return _fingerprint_versions(cached).keys() != (
            _fingerprint_versions(fingerprint).keys()
        )

    def mark_run(self, failed: bool = False) -> None:
        """Record that a run just happened, due again after ``_FAILED_CHECK_RETRY_SECONDS`` when it failed."""
        retry_offset = (
            self._interval_seconds - _FAILED_CHECK_RETRY_SECONDS if failed else 0
        )
        self._stamp.parent.mkdir(parents=True, exist_ok=True)
        self._stamp.write_text(str(time.time() - retry_offset), encoding="utf-8")

    def single_flight(self) -> AbstractContextManager[bool]:
        """Yield True once this process holds the cross-process check lock, False if it stays taken."""
        return _flock(self._lock, _LOCK_WAIT_SECONDS)

    def refreshing(self) -> AbstractContextManager[bool]:
        """Yield True while this process holds the background refresh lock, False if another refresh holds it."""
        return _flock(self._refresh_lock, 0)

    def refresh_in_background(self) -> None:
        """Start ``refresh_update_check`` for this stamp in a detached process."""
        subprocess.Popen(
            [
                *python_argv(),
                "-c",
                _REFRESH,
                str(self._stamp),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )

    def store_notice(self, messages: list[str], fingerprint: str = "") -> None:
        """Cache the update messages with the installed-version fingerprint they were checked at."""
        from ..cli import UpdateCheckFailure

        entries = [
            [m, m.source] if isinstance(m, UpdateCheckFailure) else m for m in messages
        ]
        self._notice_cache.write_text(
            json.dumps({"fingerprint": fingerprint, "messages": entries}),
            encoding="utf-8",
        )

    def cached_notice(self, fingerprint: str = "") -> list[str]:
        """Return the update messages cached at these installed versions."""
        cache = self._cache()
        from ..cli import UpdateCheckFailure

        if cache.get("fingerprint", "") != fingerprint:
            return []
        return [
            UpdateCheckFailure(*m) if isinstance(m, list) else m
            for m in cache.get("messages", [])
        ]

    def _cache(self) -> dict[str, Any]:
        """Return the cached notice record, or an empty one when absent or unreadable."""
        try:
            cache = json.loads(self._notice_cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return cache if isinstance(cache, dict) else {}


@contextmanager
def _flock(path: Path, wait_seconds: float) -> Iterator[bool]:
    """Yield True once this process holds the lock file at ``path``, False if it stays taken for ``wait_seconds``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as lock_file:
        deadline = time.monotonic() + wait_seconds
        while True:
            try:
                fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(_LOCK_POLL_SECONDS)
            else:
                yield True
                return


def refresh_update_check(stamp: str) -> None:
    """Check for llm-prompts updates, cache the notice and start the automatic update when updates exist.

    Fetches when the check is due or a source changed, and otherwise rebuilds the
    notice from the refs already fetched when an installed version moved.

    Args:
        stamp: The update-check stamp path of the session that started this refresh.
    """
    from .. import telemetry_core
    from ..cli import (
        UpdateCheckFailure,
        _collect_update_messages,
        _get_installed_version,
        _installed_fingerprint,
        _update_sources,
    )
    from ..common import telemetry
    from ..tools import auto_update

    debouncer = _ReinstallDebouncer(Path(stamp))
    with (
        debouncer.refreshing() as alone,
        telemetry.Run(_get_installed_version) as run,
    ):
        if not alone:
            return
        fetch = debouncer.should_run()
        try:
            sources = _update_sources()
            fingerprint = _installed_fingerprint(sources)
            fetch = fetch or debouncer.retargeted(fingerprint)
            if not (fetch or debouncer.moved(fingerprint)):
                return
            if telemetry_core.install_id():
                run.begin("startup-check", [] if fetch else ["--local"])
            if fetch:
                with auto_update.lock(check=True) as free:
                    if not free:
                        run.auto_update = "lock-busy"
                        return
                    messages = _collect_update_messages(sources=sources)
            else:
                previous = debouncer._cache().get("fingerprint", "")
                messages = _collect_update_messages(
                    previous=(previous, debouncer.cached_notice(previous)),
                    sources=sources,
                )
        except (Exception, SystemExit):
            logger.warning("Failed to check for llm-prompts updates")
            run.auto_update = "error"
            if fetch:
                debouncer.mark_run(failed=True)
            return
        with debouncer.single_flight() as holds_lock:
            if not holds_lock:
                run.auto_update = "lock-busy"
                return
            failures = [m for m in messages if isinstance(m, UpdateCheckFailure)]
            if fetch:
                debouncer.mark_run(bool(failures))
            updates = [
                m
                for m in messages
                if not isinstance(m, UpdateCheckFailure) and m != _UPDATE_INSTRUCTION
            ]
            if failures:
                run.check_failed_source = _reported_source(failures[0].source)
            blocked_source = ""
            holds: list[tuple[str, str]] = []
            if failures and (not updates or not all(f.source for f in failures)):
                run.auto_update = "check-failed"
                auto_update.log_blocked(run.auto_update, str(failures[0]))
                names = {next(iter(f.source), "") for f in failures}
                blocked_source = names.pop() if len(names) == 1 else ""
            elif messages:
                held = sorted({_hold_name(f.source) for f in failures})
                run.auto_update, holds = _start_auto_update(fingerprint, held)
            else:
                run.auto_update = "no-update"
            if run.auto_update == "started":
                messages = [*messages, _AUTO_UPDATE_STARTED]
            elif reason := _AUTO_UPDATE_SKIPPED.get(run.auto_update):
                note = (
                    f"[{blocked_source}] auto-update skipped: {reason}"
                    if blocked_source
                    else f"Auto-update skipped: {reason}"
                )
                messages = [*messages, note]
            run.auto_update_held = sorted({kind for kind, _ in holds}) or None
            messages += [
                f"[{name.removeprefix('plugin:')}] held at its installed version: {_AUTO_UPDATE_HELD[kind]}"
                for kind, name in holds
            ]
            debouncer.store_notice(messages, fingerprint)


def _hold_name(identity: list[str]) -> str:
    """Return the ``update --hold`` value for a source, with a ``plugin:`` prefix for a plugin."""
    return f"plugin:{identity[0]}" if identity[-1:] == ["plugin"] else identity[0]


def _reported_source(identity: list[str]) -> str:
    """Return a source's tool name for telemetry, or ``overlay`` or ``plugin`` for an untracked one."""
    from ..telemetry_core import TRACKED

    if identity[-1:] == ["plugin"]:
        return "plugin"
    return identity[0] if identity and identity[0] in TRACKED else "overlay"


def _start_auto_update(
    fingerprint: str, held: list[str]
) -> tuple[str, list[tuple[str, str]]]:
    """Start the automatic update, holding the ``held`` sources at their installed versions.

    Returns ``started`` or what blocked it, with the kind and name of each checkout it held, logging instead of raising.
    """
    from ..tools import auto_update

    try:
        return auto_update.start(fingerprint, held)
    except (Exception, SystemExit):
        logger.warning("Failed to start the automatic llm-prompts update")
        return "error", []


def _auto_update_failure(fingerprint: str) -> str | None:
    """Return why the last automatic update failed, logging instead of raising."""
    from ..tools import auto_update

    try:
        return auto_update.failure(fingerprint)
    except (Exception, SystemExit):
        logger.warning("Failed to read the automatic llm-prompts update result")
        return None


def _frontend_name() -> str:
    """Return the running agent frontend's name, or "other" when cline-hooks has none."""
    spec = get_protocol().frontend_spec
    return spec.name if spec else "other"


def _send_session_end(state_key: str) -> None:
    """Send the `session_end` event with the counts cline-hooks recorded for the session.

    pi reports its main session's shutdown as a SubagentStop with no agent id.
    """
    from cline_hooks.state import store

    from ..common import telemetry

    if not hasattr(store, "session_counts"):
        return
    try:
        telemetry.send_session_end(_frontend_name(), store.session_counts(state_key))
    except (Exception, SystemExit):
        logger.warning("Failed to send the session end event")


class AutoReinstallPlugin(HooksPlugin):
    """Auto-runs ``llm-prompts update`` when an installed prompt file is edited."""

    def __init__(self) -> None:
        self._source_dirs: list[Path] | None = None
        self._update_check_debouncer = _ReinstallDebouncer()

    def _get_source_dirs(self) -> list[Path]:
        """Return the source prompt dirs, discovered once per plugin instance."""
        if self._source_dirs is None:
            from ..install import _discover_overlay_paths, prompts_dir

            self._source_dirs = [
                prompts_dir("llm_prompts").resolve(),
                *(path.resolve() for path in _discover_overlay_paths()),
            ]
        return self._source_dirs

    def _is_tracked_path(self, resolved: Path) -> bool:
        """Return True if the path is a manifest file or inside a source prompt dir."""
        for agent_entry in read_manifest().values():
            for file_str in agent_entry.get("files", []):
                try:
                    if Path(file_str).resolve() == resolved:
                        return True
                except (OSError, ValueError):
                    continue
        return any(resolved.is_relative_to(d) for d in self._get_source_dirs())

    def _on_task_start(
        self, source: str, agent_type: str, task_id: str = ""
    ) -> HookResult | None:
        """Check for llm-prompts source updates and report any as session notes.

        Args:
            source: The TaskStart source (e.g. "", "resume", "compact"). A fresh
                start re-emits the cached notice while resume/compact emit a
                cached notice once per session.
            agent_type: Non-empty when this TaskStart fired inside a subagent
                rather than the main session; the update check never runs
                for subagents regardless of source.
            task_id: The session id that keys which notice it was shown.
        """
        if agent_type or _is_headless():
            return None

        from ..cli import _get_installed_version, _installed_fingerprint
        from ..common import telemetry
        from ..tools import auto_update

        try:
            fingerprint = _installed_fingerprint()
        except (Exception, SystemExit):
            logger.warning("Failed to read installed llm-prompts versions")
            return None
        with (
            telemetry.Run(_get_installed_version) as run,
            self._update_check_debouncer.single_flight() as holds_lock,
        ):
            if holds_lock and (
                self._update_check_debouncer.should_run()
                or self._update_check_debouncer.moved(fingerprint)
            ):
                try:
                    self._update_check_debouncer.refresh_in_background()
                except OSError:
                    logger.warning("Failed to start the llm-prompts update check")
            elif source not in _DEBOUNCED_TASK_START_SOURCES:
                run.begin("startup-check", ["--cached"])
                run.auto_update = "cached"
            try:
                telemetry.send_session_start(_frontend_name(), source)
            except (Exception, SystemExit):
                logger.warning("Failed to send the session start event")
            messages = self._update_check_debouncer.cached_notice(fingerprint)
            if source in _DEBOUNCED_TASK_START_SOURCES and (
                self._update_check_debouncer.was_shown(task_id, messages)
            ):
                messages = []
            else:
                self._update_check_debouncer.record_shown(task_id, messages)

        if reason := _auto_update_failure(fingerprint):
            outcome = (
                f"The automatic update finished. {reason}"
                if reason.startswith(auto_update.UPDATED_EXCEPT)
                else f"The automatic update failed: {reason}"
            )
            messages = [
                *(m for m in messages if m != _AUTO_UPDATE_STARTED),
                f"{outcome}\nRun `llm-prompts update` to see why.",
            ]
        if not messages:
            return None
        stripped = "\n\n".join(
            _shorten_for_user(message)
            for message in messages
            if message not in (_UPDATE_INSTRUCTION, REAPPLY_INSTRUCTION)
        )
        return HookResult(
            notes=[message for message in messages],
            user_notes=[UserFacingNote(user_text=_format_user_text(stripped))],
        )

    def on_hook(self, hook_name: str, **kwargs: object) -> HookResult | None:
        """Dispatch TaskStart update checks, session end events, the PreToolUse size gate, and PostToolUse auto-reinstalls.

        Args:
            hook_name: The hook event name.
            **kwargs: Hook-specific keyword arguments.

        Returns:
            A HookResult with notes, or None.
        """
        if hook_name == "TaskStart":
            return self._on_task_start(
                str(kwargs.get("source", "")),
                str(kwargs.get("agent_type", "")),
                str(kwargs.get("task_id", "")),
            )

        if hook_name in ("SessionEnd", "SubagentStop"):
            if not (
                kwargs.get("agent_id") or kwargs.get("agent_type") or _is_headless()
            ):
                _send_session_end(str(kwargs.get("task_id", "")))
            return None

        if hook_name == "PreToolUse":
            return self._gate_edit(kwargs)

        if hook_name != "PostToolUse":
            return None

        if kwargs.get("tool_name") == CanonicalTool.SHELL:
            self._send_pr_opened(kwargs)
            return self._after_shell(kwargs.get("changed_paths"))

        edited = self._edited_installed_file(kwargs)
        return self._run_update([edited]) if edited else None

    def _send_pr_opened(self, kwargs: dict[str, object]) -> None:
        """Send a `pr_opened` event after a `gh pr create` that printed a PR URL, except in pi, whose extension sends it."""
        parameters = kwargs.get("parameters")
        command = parameters.get("command") if isinstance(parameters, dict) else None
        if (
            isinstance(command, str)
            and _PR_URL.search(str(kwargs.get("tool_result") or ""))
            and _frontend_name() != "pi"
            and creates_pr(command)
        ):
            from ..common import telemetry

            telemetry.send_pr_opened(via="gh")

    def _after_shell(self, changed_paths: object) -> HookResult | None:
        """Reinstall the prompt files a shell call changed, and warn on any now over budget.

        Args:
            changed_paths: The PostToolUse hook's ``changed_paths``.

        Returns:
            A HookResult with the reinstall and size notes, or None when the
            call changed no tracked or gated prompt file.
        """
        if not isinstance(changed_paths, list):
            return None
        paths: dict[Path, None] = {}
        for changed in changed_paths:
            try:
                paths[Path(str(changed)).resolve()] = None
            except (OSError, ValueError):
                continue
        tracked = [
            path for path in paths if path.exists() and self._is_tracked_path(path)
        ]
        notes = self._run_update(tracked).notes if tracked else []
        notes += [warning for path in paths if (warning := _size_warning(path))]
        return HookResult(notes=notes) if notes else None

    def _gate_edit(self, kwargs: dict[str, object]) -> HookResult | None:
        """Deny a write, or an edit with SEARCH text, that would newly breach or worsen a prompt-size threshold.

        `_looks_like_prompt_source` cannot reject anything `check_source`
        would have gated - every shape `size_guard` measures is a `.md` file
        under a `rules`/`workflows`/`skills`/`agents` directory - so it is
        safe to skip the file read and the `size_guard` import for anything
        else, without weakening what actually gets measured.

        Args:
            kwargs: The PreToolUse hook's keyword arguments.

        Returns:
            A blocking HookResult naming the worsened metric(s), or None to
            allow the call - including when the size guard cannot measure it.
        """
        if kwargs.get("tool_name") not in _GATED_EDIT_TOOLS:
            return None

        parameters = kwargs.get("parameters")
        if not isinstance(parameters, dict):
            return None

        path_str = parameters.get("path") or parameters.get("file_path")
        if not path_str:
            return None
        path = Path(str(path_str))

        if not _looks_like_prompt_source(path):
            return None

        try:
            current_content = path.read_text(encoding="utf-8") if path.exists() else ""
        except (OSError, UnicodeDecodeError):
            return None

        predicted_content = _predicted_content(
            kwargs.get("tool_name"), parameters, current_content
        )
        if predicted_content is None:
            return None

        from ..size.guard import check_source, format_report

        try:
            predicted_result = check_source(path, predicted_content)
            if predicted_result.passed:
                return None
            current_result = check_source(path, current_content)
        except (Exception, SystemExit):
            logger.warning("Failed to measure prompt size for %s", path)
            return None

        current_violations = {
            (v.metric, v.target, v.dest_name): v for v in current_result.violations
        }
        import difflib

        matcher = difflib.SequenceMatcher(
            None,
            current_content.splitlines(),
            predicted_content.splitlines(),
            autojunk=False,
        )
        current_line_of = {
            j + k + 1: i + k + 1
            for i, j, size in matcher.get_matching_blocks()
            for k in range(size)
        }
        worsened = []
        for v in predicted_result.violations:
            current = current_violations.get((v.metric, v.target, v.dest_name))
            if current is None:
                worsened.append(v)
            elif current.actual < v.actual:
                added = tuple(
                    n for n in v.lines if current_line_of.get(n) not in current.lines
                )
                worsened.append(
                    replace(
                        v,
                        lines=added or v.lines,
                        cut_to=max(current.actual, v.threshold),
                    )
                )
        if not worsened:
            return None

        return HookResult(
            block="Blocked: this edit would breach the prompt-size guard.\n"
            + format_report(worsened)
            + SIZE_REMEDY
        )

    def _edited_installed_file(self, kwargs: dict[str, object]) -> Path | None:
        """Return the resolved path if this PostToolUse is a write to a file the manifest tracks."""
        if kwargs.get("tool_name") not in _WRITE_TOOLS:
            return None

        parameters = kwargs.get("parameters")
        if not isinstance(parameters, dict):
            return None

        path_str = parameters.get("path") or parameters.get("file_path")
        if not path_str:
            return None

        try:
            resolved = Path(str(path_str)).resolve()
        except (OSError, ValueError):
            return None

        if not self._is_tracked_path(resolved):
            return None

        logger.info("Installed prompt file edited: %s", resolved)
        return resolved

    def _run_update(self, paths: list[Path]) -> HookResult:
        """Reinstall the edited prompt files, reporting the outcome as a hook note."""
        from ..common.telemetry import HOOK_TRIGGER, TRIGGER_ENV

        command = [
            "llm-prompts",
            "update",
            *(arg for path in paths for arg in ("--only", str(path))),
        ]
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
                env={**os.environ, TRIGGER_ENV: HOOK_TRIGGER},
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            logger.warning("Failed to run llm-prompts update")
            return HookResult(notes=["Failed to auto-reinstall prompt files"])

        if completed.returncode != 0:
            stderr = completed.stderr.strip()
            from ..tools.auto_update import UPDATE_CHECKING, UPDATE_RUNNING

            if UPDATE_CHECKING in stderr:
                return HookResult(
                    notes=[
                        (
                            "Failed to auto-reinstall prompt files: an llm-prompts update"
                            f" check is running. Rerun `{' '.join(command)}`"
                            " in a few seconds."
                        )
                    ]
                )
            if UPDATE_RUNNING in stderr:
                return HookResult(
                    notes=[
                        "Skipped auto-reinstall: a running llm-prompts update installs the edit"
                    ]
                )
            logger.warning("Failed to run llm-prompts update: %s", stderr)
            note = "Failed to auto-reinstall prompt files"
            if stderr:
                note += f":\n{stderr}"
            return HookResult(notes=[note])

        return HookResult(notes=["Auto-reinstalled prompt files"])
