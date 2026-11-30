"""Shared anonymous telemetry helpers: opt-out, install id, sending, scrubbing."""

from __future__ import annotations

import contextlib
import functools
import json
import os
import platform
import re
import sys
import time
import tomllib
import traceback
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from subprocess import DEVNULL, CalledProcessError, Popen, SubprocessError, run
from typing import Any

from . import home, tool_paths
from .python_argv import python_argv

POSTHOG_URL = "https://eu.i.posthog.com/i/v0/e/"
DEBUG_ENV = "LLM_PROMPTS_TELEMETRY_DEBUG"
DEV_RUN_ENV = "LLM_PROMPTS_DEV_RUN"
POSTHOG_TOKEN = "phc_u9CarYTyF9mvobdXzSZ7bCv9DVNj8yF3JFzzD2j3ixgS"
OPT_OUT_ENV = ("DO_NOT_TRACK", "LLM_PROMPTS_NO_TELEMETRY", "CI")
OPT_STATE_MAX_AGE = 24 * 60 * 60
SEND_TIMEOUT_SECONDS = 3
SPOOL_MAX_FILES = 50
SPOOL_MAX_AGE = 7 * 24 * 60 * 60
SPOOL_CLAIM_MAX_AGE = 5 * 60
_MAX_CAUSES = 3
_MAX_MESSAGE_LENGTH = 200
_MIN_IDENTITY_LENGTH = 3
_MIN_SECRET_LENGTH = 8
_REDACTED = "<redacted>"
_GENERIC_PATTERNS = (
    r"[A-Za-z][A-Za-z0-9+.-]*://\S+",  # URL
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+",  # email address
    r"(?:~|[A-Za-z]:)?[\w.-]*(?:[/\\][^\s'\"]+)+",  # file path
    r"\d{1,3}(?:\.\d{1,3}){3}",  # IPv4 address
    r"(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}",  # IPv6 address
    r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}",  # hostname
    r"[A-Za-z0-9+/=_-]{20,}|\d{6,}",  # long token or number
)
PACKAGES = ("llm_prompts", "cline_hooks", "mcp_memory")
_MESSAGE_PACKAGES = ("llm_prompts", "cline_hooks")
_WITHHELD = "<message withheld>"
_ROOT = Path(__file__).parent.parent
_CODE_ROOT = _ROOT
TRACKED = ("llm-prompts", "cline-hooks", "mcp-memory")
_CHECKOUT_KEY = "checkout"
_INSTALLED_KEY = "installed"
_GITHUB_REPO = re.compile(
    r"^(?:git\+)?(?:https://|ssh://git@|git@)github\.com[/:]([^/]+)/([^/@#?]+?)(?:\.git)?(?:[@#?].*)?$"
)


def is_set(name: str) -> bool:
    """Return whether an environment variable is set to something other than empty or 0."""
    return os.environ.get(name, "0") not in ("", "0")


def read_config() -> dict[str, Any]:
    """Return the parsed llm-prompts config file, or an empty dict when it does not exist."""
    path = home.config_dir() / "config.toml"
    if not path.exists():
        return {}
    config: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    return config


def enabled() -> bool:
    """Return whether no opt-out env var, CI or config setting is set."""
    if any(is_set(n) for n in OPT_OUT_ENV):
        return False
    try:
        settings = read_config().get("telemetry", {})
    except (OSError, tomllib.TOMLDecodeError):
        return False
    return isinstance(settings, dict) and settings.get("enabled", True) is True


def _cwd_checkout() -> Path | None:
    """Return the llm-prompts git checkout holding the working directory, or None."""
    try:
        cwd = Path.cwd()
    except OSError:
        return None
    for parent in (cwd, *cwd.parents):
        if (parent / ".git").exists():
            return parent if (parent / "src" / "llm_prompts").is_dir() else None
    return None


def dev_run() -> bool:
    """Return whether this run is a dev run, which sends nothing and leaves the opt-out record.

    A dev run sets `DEV_RUN_ENV`, or runs code from, or works in, an llm-prompts git checkout
    other than the configured llm-prompts tool source, such as a fork worktree. When such a
    checkout is involved and the config is unreadable, has no llm-prompts tool, or gives it
    no local path source, the run counts as a dev run.
    """
    if is_set(DEV_RUN_ENV):
        return True
    code = _CODE_ROOT.parent
    checkouts = {
        checkout.resolve()
        for checkout in (
            code if _CODE_ROOT.name == "src" and (code / ".git").exists() else None,
            _cwd_checkout(),
        )
        if checkout
    }
    if not checkouts:
        return False
    try:
        tools = read_config().get("tools", [])
    except (OSError, tomllib.TOMLDecodeError):
        return True
    sources = {
        Path(str(t.get("source"))).expanduser().resolve()
        for t in tools
        if isinstance(t, dict) and t.get("name") == "llm-prompts"
    }
    return not checkouts <= sources


def _state_path() -> Path:
    """Return the path of the telemetry state file."""
    return home.state_dir("telemetry.json")


def read_state() -> dict[str, Any]:
    """Return the telemetry state file, or an empty dict when it is missing or invalid."""
    try:
        state = json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def update_state(**fields: Any) -> None:
    """Merge fields into the telemetry state file, keeping the rest."""
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    scratch = path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
    scratch.write_text(json.dumps({**read_state(), **fields}), encoding="utf-8")
    scratch.replace(path)


def install_id() -> str | None:
    """Return the random install id, or None before the first-run notice created it."""
    value = read_state().get("install_id")
    return value if isinstance(value, str) and value else None


def active_install_id() -> str | None:
    """Return the install id when telemetry is on and the opt-out record is fresh, else None."""
    return install_id() if enabled() and may_send() else None


def save_opt_state() -> bool:
    """Record whether this process's environment and config opt out, and when.

    Returns:
        Whether telemetry is enabled.
    """
    opted_in = enabled()
    update_state(opted_out=not opted_in, at=time.time())
    if not opted_in:
        _empty_spool()
    return opted_in


def may_send(max_age: float = OPT_STATE_MAX_AGE) -> bool:
    """Return whether the last opt-out record is under `max_age` seconds old and not opted out."""
    state = read_state()
    at = state.get("at")
    if not isinstance(at, int | float) or state.get("opted_out") is not False:
        return False
    return 0 <= time.time() - at < max_age


def post(body: str) -> bool:
    """POST a capture body to PostHog, returning whether it succeeded."""
    import ssl
    from urllib.request import Request, urlopen

    import truststore

    request = Request(POSTHOG_URL, body.encode(), {"Content-Type": "application/json"})
    try:
        with urlopen(
            request,
            timeout=SEND_TIMEOUT_SECONDS,
            context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        ):
            return True
    except Exception as error:
        if is_set(DEBUG_ENV):
            print(f"telemetry error: {error}", file=sys.stderr)
        return False


def _is_public(source: str) -> bool:
    """Return whether an anonymous GitHub API lookup finds the source's repo public."""
    import ssl
    from urllib.request import Request, urlopen

    import truststore

    if not (match := _GITHUB_REPO.match(source)):
        return False
    request = Request(f"https://api.github.com/repos/{match[1]}/{match[2]}")
    try:
        with urlopen(
            request,
            timeout=SEND_TIMEOUT_SECONDS,
            context=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT),
        ) as response:
            return json.loads(response.read()).get("private") is False
    except Exception as error:
        if is_set(DEBUG_ENV):
            print(f"telemetry visibility check error: {error}", file=sys.stderr)
        return False


def record_public_sources(tools: list[dict[str, Any]]) -> None:
    """Record which overlay sources are public GitHub repos, the only overlays events name."""
    if not active_install_id():
        return
    update_state(
        public_sources=[
            source
            for t in tools
            if t.get("name") not in TRACKED
            and _is_public(source := str(t.get("source")))
        ]
    )


def _git(repo: str, *args: str) -> str:
    """Return the output of a git command run in `repo`."""
    return run(
        ["git", "-C", repo, *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=SEND_TIMEOUT_SECONDS,
    ).stdout


def _entry(
    commit: str | None,
    base: str | None,
    local: bool,
    dirty: bool | None,
    ahead: int | None,
    release: str | None,
    exact: bool,
) -> dict[str, Any]:
    """Return a tool's version entry with a label such as `v0.11.0+abc1234 +2 local dirty`.

    Args:
        commit: A local checkout's commit, only when it is on origin/main.
        base: The newest origin/main commit a checkout contains, or a remote install's commit.
        local: Whether the tool is a local checkout.
        dirty: Whether the checkout has uncommitted changes.
        ahead: The commits on top of `base`.
        release: The newest stable release tag the install contains.
        exact: Whether `base` is the `release` commit.
    """
    core = release if exact else "+".join(filter(None, (release, base and base[:7])))
    parts = (core, f"+{ahead} local" if ahead else "", "dirty" if dirty else "")
    return {
        "commit": commit,
        "base": base,
        "local": local,
        "dirty": dirty,
        "ahead": ahead,
        "release": release,
        "label": " ".join(filter(None, parts)) or None,
    }


def _local_state(
    base: str | None,
    dirty: bool | None,
    ahead: int | None,
    release: str | None = None,
    exact: bool = False,
) -> dict[str, Any]:
    """Return a local checkout's entry, which never names a commit missing from origin/main."""
    commit = base if ahead == 0 else None
    return _entry(commit, base, True, dirty, ahead, release, exact)


def _release(repo: str, base: str) -> tuple[str | None, bool]:
    """Return the highest stable vX.Y.Z tag that `base` contains, or None, and whether it tags `base`."""
    from .setup import release_version

    try:
        tags = _git(repo, "tag", "--merged", base, "--list", "v*").split()
        at_base = _git(repo, "tag", "--points-at", base).split()
    except (OSError, ValueError, SubprocessError):
        return None, False
    releases = {v: t for t in tags if (v := release_version(t))}
    release = releases[max(releases)] if releases else None
    return release, release in at_base


def _checkout_state(repo: str) -> dict[str, Any]:
    """Return the version entry of a local git checkout, naming only a commit on origin/main."""
    try:
        dirty = bool(_git(repo, "status", "--porcelain").strip())
    except (OSError, ValueError, SubprocessError):
        return _local_state(None, None, None)
    try:
        base = _git(repo, "merge-base", "HEAD", "origin/main").strip()
        ahead = int(_git(repo, "rev-list", "--count", f"{base}..HEAD"))
    except (OSError, ValueError, SubprocessError):
        return _local_state(None, dirty, None)
    return _local_state(base, dirty, ahead, *_release(repo, base))


def _remote(
    commit: str | None, release: str | None = None, exact: bool = False
) -> dict[str, Any]:
    """Return the version entry of a source installed from git, which names no commit.

    Args:
        commit: The installed commit, sent only as `base`.
        release: The installed release tag.
        exact: Whether the install was requested at `release`.
    """
    return _entry(None, commit, False, False, 0, release, exact)


def _local(source: str) -> dict[str, str]:
    """Return a placeholder the detached sender replaces with the checkout state."""
    from .setup import _expand

    return {_CHECKOUT_KEY: str(_expand(source))}


def _installed(package: str) -> dict[str, str]:
    """Return a placeholder the detached sender replaces with the package's installed version."""
    return {_INSTALLED_KEY: package}


def _local_sources(config: dict[str, Any]) -> dict[str, dict[str, str]]:
    """Return the checkout placeholder of every tool installed from a local path."""
    from .setup import _is_local_path

    return {
        t.get("name"): _local(str(t.get("source")))
        for t in config.get("tools", [])
        if _is_local_path(str(t.get("source")))
    }


def versions(
    config: dict[str, Any],
    found: dict[str, str | None] | None = None,
    releases: dict[str, str | None] | None = None,
    exact: dict[str, bool] | None = None,
) -> dict[str, dict[str, Any]]:
    """Return the version entry of every tracked tool, with placeholders for unresolved ones.

    Args:
        config: The llm-prompts config.
        found: Installed commits by tool name, or None to leave installs as placeholders.
        releases: Installed releases by tool name.
        exact: Whether each tool was installed at its release tag, by tool name.
    """
    local = _local_sources(config)
    return {
        n: local.get(n)
        or (
            _remote(found.get(n), (releases or {}).get(n), (exact or {}).get(n, False))
            if found is not None
            else _installed(n)
        )
        for n in TRACKED
    }


def public_overlays(config: dict[str, Any]) -> list[str]:
    """Return the name of every overlay whose source the last install or update found public."""
    public = read_state().get("public_sources", [])
    return [
        n
        for t in config.get("tools", [])
        if (n := t.get("name")) not in TRACKED and str(t.get("source")) in public
    ]


def overlay_versions(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return the version entry of every overlay whose source the last install or update found public."""
    return {n: _installed(n) for n in public_overlays(config)}


def resolve_versions(body: str) -> str:
    """Replace every placeholder in a JSON body with its checkout or installed state."""

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if _CHECKOUT_KEY in node:
                return _checkout_state(node[_CHECKOUT_KEY])
            if _INSTALLED_KEY in node:
                from .cli import _get_installed_version

                return _remote(*_get_installed_version(node[_INSTALLED_KEY]))
            return {k: resolve(v) for k, v in node.items()}
        return node

    return json.dumps(resolve(json.loads(body)))


def _envelope(event: dict[str, Any], install_id: str) -> str:
    """Return the PostHog capture body of an event."""
    return json.dumps({**event, "api_key": POSTHOG_TOKEN, "distinct_id": install_id})


def _post_logged(body: str) -> bool:
    """Post a body, printing the payload and the result to stderr when debugging."""
    debug = is_set(DEBUG_ENV)
    if debug:
        print(f"telemetry payload: {body}", file=sys.stderr)
    delivered = post(body)
    if debug:
        print(f"telemetry sent: {delivered}", file=sys.stderr)
    return delivered


def post_event(event: dict[str, Any], install_id: str) -> bool:
    """Post an event from this process and return whether it arrived.

    Args:
        event: The PostHog event without `api_key` and `distinct_id`.
        install_id: The random install id used as `distinct_id`.
    """
    return _post_logged(_envelope(event, install_id))


def spool_dir() -> Path:
    """Return the folder of events waiting to be posted."""
    return tool_paths.tool_dir(home.TOOL, "state") / "telemetry-spool"


def send(event: dict[str, Any], install_id: str) -> None:
    """Spool an event, then flush the spool from a detached process, or inline when debugging.

    Args:
        event: The PostHog event without `api_key` and `distinct_id`.
        install_id: The random install id used as `distinct_id`.
    """
    stamp = {"uuid": str(uuid.uuid4()), "timestamp": datetime.now(UTC).isoformat()}
    folder = spool_dir()
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{time.time_ns()}-{stamp['uuid']}.json"
    entry = {"kind": "envelope", "body": _envelope({**event, **stamp}, install_id)}
    (folder / f".{name}.tmp").write_text(json.dumps(entry), encoding="utf-8")
    (folder / f".{name}.tmp").replace(folder / name)
    if is_set(DEBUG_ENV):
        flush()
        return
    kept = (*OPT_OUT_ENV, tool_paths.ROOT_ENV)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("LLM_PROMPTS_") or k in kept
    }
    cmd = [*python_argv(), "-m", __name__]
    Popen(cmd, stdout=DEVNULL, stderr=DEVNULL, start_new_session=True, env=env)


def _spooled_body(entry: dict[str, Any], install_id: str) -> str:
    """Return the capture body of a spooled envelope or pi session's stats."""
    if entry["kind"] != "pi-stats":
        return str(entry["body"])
    from .telemetry import session_event

    at = datetime.fromtimestamp(entry["at"] / 1000, UTC).isoformat()
    event = {**session_event(entry["stats"]), "uuid": entry["uuid"], "timestamp": at}
    return _envelope(event, install_id)


def _claim(path: Path, claim: Path) -> bool:
    """Rename `path` to `claim`, returning whether no other sender took it first."""
    try:
        path.replace(claim)
    except FileNotFoundError:
        return False
    os.utime(claim)
    return True


def _empty_spool() -> None:
    """Delete every spooled event."""
    for path in spool_dir().glob("*"):
        path.unlink(missing_ok=True)


def flush() -> None:
    """Post every spooled event, or delete them all when telemetry is off.

    A sender claims a file by renaming it, deletes it once posted, and releases it and stops when
    a post fails. A claim older than `SPOOL_CLAIM_MAX_AGE` seconds is released for any sender.
    Without a fresh opt-out record, events wait for a later flush.
    """
    if not enabled():
        _empty_spool()
        return
    folder = spool_dir()
    install_id = active_install_id()
    now = time.time()
    for claim in folder.glob("[0-9]*.json.*"):
        with contextlib.suppress(OSError):
            if now - claim.stat().st_mtime > SPOOL_CLAIM_MAX_AGE:
                claim.replace(claim.with_suffix(""))
    waiting = sorted(folder.glob("[0-9]*.json"))
    for index, path in enumerate(waiting):
        claim = path.with_name(f"{path.name}.{os.getpid()}")
        age = now - int(path.name.split("-")[0]) / 1e9
        if len(waiting) - index > SPOOL_MAX_FILES or age > SPOOL_MAX_AGE:
            path.unlink(missing_ok=True)
        elif install_id and _claim(path, claim):
            try:
                entry = json.loads(claim.read_text(encoding="utf-8"))
                body = resolve_versions(_spooled_body(entry, install_id))
            except (OSError, ValueError, KeyError, TypeError):
                claim.unlink(missing_ok=True)
                continue
            if not _post_logged(body):
                claim.replace(path)
                return
            claim.unlink()


@functools.cache
def resolved_versions() -> dict[str, dict[str, Any]]:
    """Return the resolved version entry of every tracked tool and overlay, once per process."""
    config = read_config()
    body = json.dumps(
        {"versions": versions(config), "overlays": overlay_versions(config)}
    )
    resolved: dict[str, dict[str, Any]] = json.loads(resolve_versions(body))
    return resolved


def context(schema: int) -> dict[str, Any]:
    """Return the platform fields every event carries.

    Args:
        schema: The calling package's event schema number.
    """
    return {
        "os": platform.system(),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "schema": schema,
        "$process_person_profile": False,
    }


def bucket(count: int) -> str:
    """Return the power-of-ten range holding a count, such as 10-99."""
    if count <= 0:
        return "0"
    low = 10 ** (len(str(count)) - 1)
    return f"{low}-{low * 10 - 1}"


def reportable(exc: BaseException) -> bool:
    """Return whether an exception is a crash rather than an exit or interrupt."""
    return not isinstance(exc, SystemExit | KeyboardInterrupt)


def causes(exc: BaseException) -> Iterator[BaseException]:
    """Yield up to `_MAX_CAUSES` exceptions that led to `exc`, nearest first."""
    for _ in range(_MAX_CAUSES):
        cause = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
        if cause is None:
            return
        yield cause
        exc = cause


def _strings(node: Any) -> Iterator[str]:
    """Yield every string value in a nested config."""
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        yield from (text for child in node for text in _strings(child))
    elif isinstance(node, str):
        yield node


def scrub(message: str, config: dict[str, Any]) -> str:
    """Redact this machine's identifying values, then generic patterns, and cap the length."""
    home_dir = Path.home()
    own = [str(home_dir), str(Path.cwd()), home_dir.name, platform.node()]
    own.append(str(_ROOT))
    own += [os.environ.get(n, "") for n in ("USER", "LOGNAME", "USERNAME")]
    secrets = [*os.environ.values(), *_strings(config)]
    known = {v for v in own if len(v) >= _MIN_IDENTITY_LENGTH}
    known |= {v for v in secrets if len(v) >= _MIN_SECRET_LENGTH}
    pattern = "|".join(map(re.escape, sorted(known, key=len, reverse=True)))
    message = re.sub(pattern, _REDACTED, message)
    return re.sub("|".join(_GENERIC_PATTERNS), _REDACTED, message)[:_MAX_MESSAGE_LENGTH]


def _package_path(filename: str, package: str) -> str:
    """Return a file's path starting at its package directory."""
    parts = Path(filename).parts
    if package not in parts:
        return Path(filename).name
    return Path(*parts[len(parts) - 1 - parts[::-1].index(package) :]).as_posix()


def exception_item(exc: BaseException, config: dict[str, Any]) -> dict[str, Any]:
    """Return an exception's type, message and package frames.

    Only llm-prompts and cline-hooks exceptions send their scrubbed message (their type name if empty).
    A `CalledProcessError` sends only its exit status.
    """
    frames = [
        {
            "filename": _package_path(frame.f_code.co_filename, package),
            "module": frame.f_globals.get("__name__"),
            "function": frame.f_code.co_name,
            "lineno": lineno,
        }
        for frame, lineno in traceback.walk_tb(exc.__traceback__)
        if (package := str(frame.f_globals.get("__name__")).split(".")[0]) in PACKAGES
    ]
    item: dict[str, Any] = {"type": type(exc).__name__}
    own = type(exc).__module__.split(".")[0] in _MESSAGE_PACKAGES
    if isinstance(exc, CalledProcessError):
        item["value"] = f"Command exited with status {exc.returncode}"
    else:
        item["value"] = (scrub(str(exc), config) if own else _WITHHELD) or item["type"]
    return {**item, "stacktrace": {"frames": frames}}


def exception_items(exc: BaseException, config: dict[str, Any]) -> list[dict[str, Any]]:
    """Return `exception_item` for `exc` and the exceptions that caused it."""
    return [exception_item(e, config) for e in (exc, *causes(exc))]


def exception_event(
    exc: BaseException, config: dict[str, Any], properties: dict[str, Any]
) -> dict[str, Any]:
    """Return a PostHog exception event for `exc` and its causes, with extra properties."""
    return {
        "event": "$exception",
        "properties": {
            "$exception_list": exception_items(exc, config),
            **properties,
            "$process_person_profile": False,
        },
    }


if __name__ == "__main__":
    flush()
