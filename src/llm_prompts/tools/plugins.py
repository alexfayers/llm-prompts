"""Claude-plugin git sources: tracked checkouts, skill and agent discovery."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable, Collection
from pathlib import Path
from typing import Any

from .. import home
from ..common.exit_reason import Reason
from ..git.main_sync import UPSTREAM
from ..git.network import run_with_retries
from .setup import (
    GIT_TIMEOUT,
    _commit_subjects_between,
    _extract_git_url,
    _format_update_message,
    _remote_head,
    _run_parallel_ordered,
    redact_credentials,
)

_SKILLS_DIR = "skills"
_SKILL_FILE = "SKILL.md"
_AGENTS_DIR = "agents"
_PLUGIN_MANIFEST = Path(".claude-plugin") / "plugin.json"


def plugin_dir() -> Path:
    """Return the directory that holds the plugin git checkouts."""
    return home.config_dir() / "plugin-sources"


def _load_plugins(config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Load the plugins list from config, or from an already-read config.

    Returns:
        The ``[[plugins]]`` entries, or an empty list if config or the key is
        absent. Independent of the ``[[tools]]`` list, which is optional here.
    """
    from .setup import read_config

    plugins = (read_config() if config is None else config).get("plugins", [])
    if not isinstance(plugins, list):
        return []
    return plugins


def _stringify_override(value: Any) -> str:
    """Convert a TOML scalar to its frontmatter-line string form.

    Args:
        value: A ``str``, ``bool``, ``int``, or ``float`` override value.

    Returns:
        The lowercase-stringified form for booleans, or ``str(value)`` otherwise.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _validate_plugins(plugins: list[dict[str, Any]]) -> list[str]:
    """Validate plugin entries.

    Args:
        plugins: Parsed ``[[plugins]]`` entries.

    Returns:
        Human-readable error strings; an empty list means all entries are valid.
    """
    errors: list[str] = []
    for plugin in plugins:
        name = str(plugin.get("name", "")).strip()
        if not name:
            errors.append(f"Plugin entry missing a name: {plugin}")
        source = str(plugin.get("source", ""))
        if not source or _extract_git_url(source) is None:
            errors.append(f"[{name}] plugin source must be a git URL: {source}")

        if "frontmatter_overrides" not in plugin:
            continue
        frontmatter_overrides = plugin["frontmatter_overrides"]
        if not isinstance(frontmatter_overrides, dict):
            errors.append(f"[{name}] frontmatter_overrides must be a table: {source}")
            continue
        for skill_name, overrides in frontmatter_overrides.items():
            if not isinstance(overrides, dict):
                errors.append(
                    f"[{name}] frontmatter_overrides.{skill_name} must be a table"
                )
                continue
            for key, value in overrides.items():
                if not isinstance(value, str | bool | int | float):
                    errors.append(
                        f"[{name}] frontmatter_overrides.{skill_name}.{key} must be "
                        f"a string, bool, int, or float: {value!r}"
                    )
    return [redact_credentials(error) for error in errors]


def _checkout_dir(name: str) -> Path:
    """Return the on-disk checkout directory for a plugin.

    Args:
        name: The plugin name.

    Returns:
        The path where the plugin's git checkout lives.
    """
    return plugin_dir() / name


def ensure_cloned(plugin: dict[str, Any]) -> Path | None:
    """Clone a plugin source if not already present, then checkout its ref.

    Args:
        plugin: A ``[[plugins]]`` entry with ``name``, ``source``, optional ``ref``.

    Returns:
        The checkout path, or ``None`` if git is unavailable or an operation
        failed (non-fatal: a broken plugin must not abort the whole install).
    """
    from ..common.console import log

    name = str(plugin["name"])
    dest = _checkout_dir(name)
    if (dest / ".git").is_dir():
        return dest

    if shutil.which("git") is None:
        log("warn", f"[{name}] git not available; skipping clone")
        return None

    url = _extract_git_url(str(plugin["source"]))
    if url is None:
        log("error", f"[{name}] plugin source is not a git URL: {plugin.get('source')}")
        return None

    dest.parent.mkdir(parents=True, exist_ok=True)
    result = run_with_retries(
        ["git", "clone", url, str(dest)],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        log("error", f"[{name}] clone failed: {result.stderr.strip()}")
        return None

    ref = plugin.get("ref")
    if ref:
        checkout = subprocess.run(
            ["git", "-C", str(dest), "checkout", str(ref)],
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT,
        )
        if checkout.returncode != 0:
            log(
                "error",
                f"[{name}] checkout of ref '{ref}' failed: {checkout.stderr.strip()}",
            )
            return None

    return dest


def _reset_target(checkout: Path, ref: str | None) -> str:
    """Determine the git ref to reset a checkout to.

    Args:
        checkout: The plugin checkout directory.
        ref: An explicit branch/tag/SHA, or ``None`` to track the remote default.

    Returns:
        The ref to pass to ``git reset --hard``.
    """
    if ref:
        return str(ref)
    result = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--abbrev-ref", "origin/HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    if result.returncode == 0 and result.stdout.strip():
        return result.stdout.strip()
    return "@{u}"


def _pull_one_plugin_source(plugin: dict[str, Any]) -> tuple[list[str], Reason | None]:
    """Refresh a single cloned plugin checkout to its upstream tip.

    Uses ``git fetch`` + ``git reset --hard`` (never pull/rebase) so the checkout
    survives upstream force-pushes and history rewrites. All git failures are
    non-fatal: a message is returned rather than raised.

    Args:
        plugin: A ``[[plugins]]`` entry with ``name``, ``source``, optional ``ref``.

    Returns:
        Message lines describing the update outcome, or an empty list when the
        checkout is missing or already up to date, and the reason code of a failure.
    """
    name = str(plugin.get("name", ""))
    checkout = _checkout_dir(name)
    if not (checkout / ".git").is_dir():
        return [], None

    before = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    ).stdout.strip()

    fetch = run_with_retries(
        ["git", "-C", str(checkout), "fetch", "--quiet"],
        check=False,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT,
    )
    if fetch.returncode != 0:
        return [f"[{name}] fetch failed: {fetch.stderr.strip()}"], "source_fetch_failed"

    target = _reset_target(checkout, plugin.get("ref"))
    reset = subprocess.run(
        ["git", "-C", str(checkout), "reset", "--hard", target, "--quiet"],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    if reset.returncode != 0:
        return [
            f"[{name}] update failed: {reset.stderr.strip()}"
        ], "source_merge_failed"

    after = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    ).stdout.strip()
    return [f"[{name}] updated to {after}"] if before != after else [], None


def pull_plugin_sources(hold: Collection[str] = ()) -> dict[str, Reason]:
    """Refresh every cloned plugin checkout, except those named in ``hold``, to its upstream tip, in parallel.

    All git failures are non-fatal: a note is printed and the other plugins are
    still processed. See :func:`_pull_one_plugin_source` for the per-checkout
    fetch/reset semantics.

    Returns:
        The reason code of each plugin that could not be refreshed, by name.
    """
    from functools import partial

    plugins = [p for p in _load_plugins() if p.get("name") not in hold]
    pulls: list[Callable[[], tuple[list[str], Reason | None]]] = [
        partial(_pull_one_plugin_source, plugin) for plugin in plugins
    ]
    failed: dict[str, Reason] = {}
    for plugin, (lines, failure) in zip(
        plugins, _run_parallel_ordered(pulls), strict=True
    ):
        for line in lines:
            print(line)
        if failure:
            failed[str(plugin.get("name", ""))] = failure
    return failed


def plugin_source_messages(plugin: dict[str, Any], fetch: bool = True) -> list[str]:
    """Return update-availability messages for a plugin checkout.

    Args:
        plugin: A ``[[plugins]]`` entry with ``name``, ``source``, optional ``ref``.
        fetch: Whether to fetch, or compare against the commit the last remote check resolved.

    Returns:
        Message lines describing an available update, or an empty list.
    """
    name = str(plugin.get("name", ""))
    checkout = _checkout_dir(name)
    if not (checkout / ".git").is_dir():
        return [f"[{name}] not cloned (run `llm-prompts update`)"]

    git_url = _extract_git_url(str(plugin.get("source", "")))
    if git_url is None:
        return []

    local = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    if local.returncode != 0:
        return []
    local_sha = local.stdout.strip()

    if fetch:
        remote_sha = _remote_head(git_url, plugin.get("ref"))
        if remote_sha not in (None, local_sha):
            run_with_retries(
                ["git", "-C", str(checkout), "fetch", "--quiet"],
                check=True,
                capture_output=True,
                timeout=GIT_TIMEOUT,
            )
        _record_resolved_target(checkout, remote_sha)
    else:
        remote_sha = _resolved_target(checkout)
    if remote_sha is None or remote_sha == local_sha:
        return []

    subjects = _commit_subjects_between(
        checkout,
        local_sha,
        remote_sha,
        _installed_pathspecs(plugin.get("skills")),
    )
    if subjects == []:
        return []
    return _format_update_message(name, subjects, local_sha[:8], remote_sha[:8])


def _record_resolved_target(checkout: Path, sha: str | None) -> None:
    """Record the commit the remote check resolved for a plugin checkout, or clear it when the ref resolved to nothing.

    Raises:
        subprocess.CalledProcessError: If the record cannot be written or cleared.
    """
    update = ["-d", UPSTREAM] if sha is None else [UPSTREAM, sha]
    subprocess.run(
        ["git", "-C", str(checkout), "update-ref", *update],
        capture_output=True,
        check=True,
        timeout=GIT_TIMEOUT,
    )


def _resolved_target(checkout: Path) -> str | None:
    """Return the commit the last remote check resolved for a plugin checkout, or ``None`` if it recorded none."""
    result = subprocess.run(
        [
            "git",
            "-C",
            str(checkout),
            "rev-parse",
            "--verify",
            "--quiet",
            f"{UPSTREAM}^{{commit}}",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def _installed_pathspecs(subset: list[str] | None) -> list[str]:
    """Return git pathspecs covering the plugin files that get installed.

    Args:
        subset: Optional list of skill names to keep; ``None`` or empty keeps all.

    Returns:
        Pathspecs suitable for ``git log -- <pathspec>...``.
    """
    if not subset:
        return [_SKILLS_DIR, _SKILL_FILE]
    return [f":(glob){_SKILLS_DIR}/**/{name}/**" for name in subset] + [_SKILL_FILE]


_IGNORED_COMPONENTS = ("commands", "hooks", ".mcp.json", ".lsp.json")


def discover_agents(checkout: Path) -> list[Path]:
    """Discover agent files within a plugin checkout.

    Args:
        checkout: The plugin's checkout directory.

    Returns:
        The Markdown files the ``agents`` key of ``.claude-plugin/plugin.json``
        names, as files or as directories searched recursively. The key replaces
        the default ``agents/`` directory, which is otherwise searched
        recursively. Files that resolve outside the checkout are left out.
    """
    declared: Any = _AGENTS_DIR
    try:
        declared = json.loads((checkout / _PLUGIN_MANIFEST).read_text("utf-8")).get(
            _AGENTS_DIR, _AGENTS_DIR
        )
    except (OSError, ValueError, AttributeError):
        pass
    root = checkout.resolve()
    files: list[Path] = []
    if isinstance(declared, str):
        declared = [declared]
    elif not isinstance(declared, list):
        return []
    for entry in declared:
        if not isinstance(entry, str):
            continue
        path = checkout / entry
        for agent in sorted(path.rglob("*.md")) if path.is_dir() else [path]:
            if (
                agent.suffix == ".md"
                and agent.is_file()
                and agent.resolve().is_relative_to(root)
                and agent not in files
            ):
                files.append(agent)
    return files


def discover_skills(checkout: Path, subset: list[str] | None) -> list[tuple[str, Path]]:
    """Discover skill directories within a plugin checkout.

    Args:
        checkout: The plugin's checkout directory.
        subset: Optional list of skill names to keep; ``None`` or empty keeps all.

    Returns:
        ``(name, directory)`` pairs, one per discovered skill. A skill's name is
        its leaf directory name. A root ``SKILL.md`` is used, named after the
        checkout, only when the ``skills/`` directory yields no skills.

    Raises:
        ValueError: If a name in ``subset`` matches no discovered skill.
    """
    from ..common.console import log

    skills: list[tuple[str, Path]] = []
    seen_names: set[str] = set()
    seen_files: set[Path] = set()

    def add(name: str, skill_dir: Path) -> None:
        resolved = (skill_dir / _SKILL_FILE).resolve()
        if name in seen_names:
            if resolved not in seen_files:
                log(
                    "warn",
                    f"Duplicate skill name '{name}' in {checkout.name}; skipping {skill_dir}",
                )
            return
        seen_names.add(name)
        seen_files.add(resolved)
        skills.append((name, skill_dir))

    skills_dir = checkout / _SKILLS_DIR
    if skills_dir.is_dir():
        for skill_file in sorted(skills_dir.rglob(_SKILL_FILE)):
            add(skill_file.parent.name, skill_file.parent)

    if not skills and (checkout / _SKILL_FILE).is_file():
        add(checkout.name, checkout)

    if not skills:
        log("warn", f"No skills (SKILL.md) found in {checkout.name}")

    for component in _IGNORED_COMPONENTS:
        if (checkout / component).exists():
            log(
                "debug",
                f"{checkout.name} contains '{component}', which is not yet supported",
            )

    if subset:
        available = {name for name, _ in skills}
        missing = [name for name in subset if name not in available]
        if missing:
            raise ValueError(
                f"Unknown skill name(s) {missing} for plugin '{checkout.name}'. "
                f"Available: {sorted(available)}"
            )
        skills = [(name, path) for name, path in skills if name in subset]

    return skills
