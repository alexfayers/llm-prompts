"""Run ``llm-prompts update`` in the background at session start, when it is safe to."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from cline_hooks.plugins.checkout_lock import LOCK_TTL_SECONDS
from cline_hooks.state.paths import get_data_dir

from .. import home
from ..common import telemetry
from ..common.python_argv import python_argv
from ..git.main_sync import run_git
from .plugins import _checkout_dir
from .setup import _expand, _is_local_path, config_path, read_config

_CHECKOUT_LOCKS = get_data_dir() / "checkout-locks.json"
LOCK_FD_ENV = "LLM_PROMPTS_UPDATE_LOCK_FD"
UPDATED_EXCEPT = "Updated except: "
UPDATE_RUNNING = "Another llm-prompts update is running. Rerun once it finishes."
UPDATE_CHECKING = "An llm-prompts update check is running. Rerun in a few seconds."
_CHECK_MARKER = "check"


def state_dir() -> Path:
    """Return the folder holding the update lock, log and failure record."""
    return home.live_dir("state", "auto-update.lock").parent


def _failure_file() -> Path:
    return state_dir() / "auto-update-failed.json"


def record_failure(fingerprint: str, reason: str) -> None:
    """Remember that the automatic update failed at these installed versions."""
    state_dir().mkdir(parents=True, exist_ok=True)
    _failure_file().write_text(
        json.dumps({"fingerprint": fingerprint, "reason": reason}), encoding="utf-8"
    )


def failure(fingerprint: str) -> str | None:
    """Return why the automatic update failed at these installed versions, or None."""
    try:
        record = json.loads(_failure_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record.get("reason") if record.get("fingerprint") == fingerprint else None


def blocker(fingerprint: str) -> str | None:
    """Return the kind of what blocks an automatic update, or None when it may run.

    Args:
        fingerprint: The installed versions, as ``_installed_fingerprint`` returns them.
    """
    if not config_path().exists():
        return "off"
    settings = read_config().get("update", {})
    auto = settings.get("auto", True) if isinstance(settings, dict) else None
    if auto is not True:
        return "off"
    return "failed" if failure(fingerprint) is not None else None


def _log_path() -> Path:
    return state_dir() / "auto-update.log"


def log_blocked(outcome: str, reason: str = "") -> None:
    """Add a line naming what blocked the automatic update, and why, to the update log.

    Replaces the log's last line when it is already a blocked line, so only the latest stays.
    Leaves the log alone while another process runs an update, or when it cannot be written.
    """
    detail = f": {reason}" if reason else ""
    with suppress(OSError), lock() as held:
        if held:
            path = _log_path()
            lines = (
                path.read_text(encoding="utf-8").splitlines(keepends=True)
                if path.exists()
                else []
            )
            if lines and lines[-1].startswith("Blocked at "):
                lines.pop()
            lines.append(
                f"Blocked at {datetime.now(tz=UTC).isoformat()}: {outcome}{detail}\n"
            )
            path.write_text("".join(lines), encoding="utf-8")


def _log_blocker(blocked: str, fingerprint: str) -> None:
    reasons = {
        "off": "automatic updates are off in config.toml",
        "failed": f"the last automatic update failed: {failure(fingerprint)}",
    }
    log_blocked(blocked, reasons.get(blocked, ""))


def held_checkouts() -> list[tuple[str, str]]:
    """Return the kind and ``update --hold`` name of each checkout the automatic update leaves alone.

    A live session holds its tool or plugin checkout. A plugin update resets its
    checkout, so a plugin checkout with unpushed commits or edits is held too.
    """
    config = read_config()
    held = _held_git_dirs()
    checkouts: list[tuple[str, Path, Callable[[Path], bool] | None]] = [
        (str(tool.get("name")), _expand(str(tool["source"])), None)
        for tool in config.get("tools", [])
        if _is_local_path(str(tool.get("source", "")))
    ]
    plugins = config.get("plugins", [])
    checkouts += [
        (f"plugin:{plugin.get('name')}", checkout, _has_unpushed_changes)
        for plugin in plugins
        if isinstance(plugins, list) and isinstance(plugin, dict)
        if ((checkout := _checkout_dir(str(plugin.get("name", "")))) / ".git").is_dir()
    ]
    kinds = []
    for name, repo, has_changes in checkouts:
        git_dir = (repo / ".git").resolve()
        if any(path == git_dir or git_dir in path.parents for path in held):
            kinds.append(("session", name))
        elif has_changes is not None and has_changes(repo):
            kinds.append(("local-changes", name))
    return kinds


def _held_git_dirs() -> list[Path]:
    """Return the git dirs that live agent sessions hold, from cline-hooks' checkout locks."""
    try:
        locks = json.loads(_CHECKOUT_LOCKS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [
        Path(lock["git_dir"]).resolve()
        for lock in locks
        if isinstance(lock, dict) and _alive(lock)
    ]


def _alive(lock: dict[str, object]) -> bool:
    """Whether a checkout lock's session still runs, the way cline-hooks decides it."""
    pid, at = lock.get("pid"), lock.get("at")
    if not isinstance(at, (int, float)) or time.time() - at >= LOCK_TTL_SECONDS:
        return False
    if isinstance(pid, int):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            pass
    return True


def _has_unpushed_changes(repo: Path) -> bool:
    """Whether a plugin checkout holds edits, or commits no remote branch has."""
    status = run_git(repo, "status", "--porcelain")
    if status.returncode != 0 or status.stdout.strip():
        return True
    unpushed = run_git(repo, "rev-list", "HEAD", "--not", "--remotes")
    return unpushed.returncode != 0 or bool(unpushed.stdout.strip())


def _handed_over_lock(lock_path: Path) -> bool:
    """Whether this process inherited the open lock file from the process that holds the lock."""
    try:
        fd = int(os.environ[LOCK_FD_ENV])
        same_file = os.path.samestat(os.fstat(fd), lock_path.stat())
        if same_file:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return same_file
    except (KeyError, ValueError, OSError):
        return False


@contextmanager
def lock(check: bool = False) -> Iterator[bool]:
    """Yield True while this process holds the update lock, False if another holds it.

    With ``check``, the lock file marks the holder as an update check, which
    ``busy_message`` reports.

    The holder keeps the lock file open across exec and hands it to children
    through ``LOCK_FD_ENV``, so a restart in place or an ``update --auto`` child
    keeps the lock its parent took.
    """
    state_dir().mkdir(parents=True, exist_ok=True)
    lock_path = state_dir() / "auto-update.lock"
    if _handed_over_lock(lock_path):
        yield True
        return
    with lock_path.open("a") as lock_file:
        try:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        lock_file.truncate(0)
        lock_file.write(_CHECK_MARKER if check else "")
        lock_file.flush()
        os.set_inheritable(lock_file.fileno(), True)
        os.environ[LOCK_FD_ENV] = str(lock_file.fileno())
        try:
            yield True
        finally:
            os.environ.pop(LOCK_FD_ENV, None)


def busy_message() -> str:
    """Return the note for a command that found the update lock held, naming an update check."""
    with suppress(OSError):
        if (state_dir() / "auto-update.lock").read_text(
            encoding="utf-8"
        ) == _CHECK_MARKER:
            return UPDATE_CHECKING
    return UPDATE_RUNNING


def _fingerprint() -> str:
    """Return the installed versions, so a partial update is not retried at its new versions."""
    from ..cli import _installed_fingerprint

    return _installed_fingerprint()


def run(fingerprint: str, hold: Sequence[str] = ()) -> None:
    """Run ``llm-prompts update --auto`` once, logging its output and recording a failure.

    Reports what stopped it when it does not run.

    Args:
        fingerprint: The installed versions the update was started at.
        hold: Names of sources whose update check failed, kept at their installed versions
            with each checkout ``held_checkouts`` names.
    """
    from ..cli import PARTIAL_UPDATE_EXIT, _get_installed_version

    with telemetry.Run(_get_installed_version) as report, lock() as held:
        if not held:
            report.begin("update", ["--auto"])
            report.outcome, report.exit_reason = "stopped", "update_running"
            return
        if (blocked := blocker(fingerprint)) is not None:
            report.begin("update", ["--auto"])
            report.outcome, report.auto_update = "blocked", blocked
            _log_blocker(blocked, fingerprint)
            return
        held_now = held_checkouts()
        hold = [*dict.fromkeys([*hold, *(name for _, name in held_now)])]
        log = _log_path()
        started = f"Started at {datetime.now(tz=UTC).isoformat()}\n" + "".join(
            f"Held {name}: {kind}\n" for kind, name in held_now
        )
        log.write_text(started, encoding="utf-8")
        result = subprocess.run(
            [_script(), "update", "--auto", *(f"--hold={name}" for name in hold)],
            pass_fds=(int(os.environ[LOCK_FD_ENV]),),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )
        output = result.stdout + result.stderr
        log.write_text(started + output, encoding="utf-8")
        if result.returncode:
            lines = output.strip().splitlines()
            if result.returncode == PARTIAL_UPDATE_EXIT:
                lines = [x for x in lines if x.startswith(UPDATED_EXCEPT)] or lines
            record_failure(
                _fingerprint(), lines[-1] if lines else f"exit {result.returncode}"
            )
        else:
            _failure_file().unlink(missing_ok=True)


def _script() -> str:
    """Return the ``llm-prompts`` console script of this install, which ``update`` can re-exec."""
    beside = Path(sys.executable).with_name("llm-prompts")
    return (
        str(beside) if beside.exists() else shutil.which("llm-prompts") or "llm-prompts"
    )


def start(
    fingerprint: str, hold: Sequence[str] = ()
) -> tuple[str, list[tuple[str, str]]]:
    """Start ``run`` in a detached process unless something blocks it, holding each checkout it must leave alone.

    Returns:
        ``started``, or the blocker's kind, and the kind and hold name of each held checkout.
    """
    if (blocked := blocker(fingerprint)) is not None:
        _log_blocker(blocked, fingerprint)
        return blocked, []
    held = held_checkouts()
    subprocess.Popen(
        [
            *python_argv(),
            "-c",
            "import sys; from llm_prompts.tools.auto_update import run; run(sys.argv[1], sys.argv[2:])",
            fingerprint,
            *dict.fromkeys([*hold, *(name for _, name in held)]),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return "started", held
