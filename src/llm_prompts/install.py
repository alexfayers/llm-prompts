"""Install rules, workflows, skills, and prompts for each supported agent."""

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import (
    Callable,
    Collection,
    Container,
    Iterable,
    Iterator,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field
from functools import cache, partial, reduce
from importlib.metadata import (
    Distribution,
    distribution,
    distributions,
    packages_distributions,
)
from importlib.resources import files
from itertools import takewhile
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, NamedTuple, Self
from urllib.parse import urlparse
from urllib.request import url2pathname

from jinja2 import TemplateError

from . import console, telemetry_core
from .claude_models import catalogue
from .colors import paint
from .console import LogLevel, log
from .exit_reason import ExitReason
from .home import is_rooted, set_root, tilde, user_home
from .jsonfile import write_text_atomic
from .mcp import (
    CLAUDE_NAMING,
    PI_NAMING,
    McpSources,
    exclusions_resolver,
    pi_tool_name,
    read_only_tools,
)
from .overlay_merge import merge_agent_text, merged_seed_text
from .prompt_lint import CHECKS
from .render_template import (
    CLAUDE_CODE_PATHS,
    _read_text,
    _scoped_paths,
    clear_read_cache,
    frontmatter_list,
    load_vars,
    normalize_whitespace,
    parse_frontmatter,
    render_skill_part,
    render_template,
    resolve_frontmatter,
    resolve_source_file,
    split_frontmatter,
    strip_gating_keys,
    substitute_template,
    substitute_variables,
)
from .services import services
from .setup import (
    _extract_git_url,
    _is_local_path,
    _load_config,
    _running_as_installed_tool,
    _uv_tools_dir,
    package_name,
    read_config,
)

if TYPE_CHECKING:
    from .manifest import AgentManifest, ClaudePermissionState

_LOAD_WHEN_KINDS = ("env", "tool")
_REMOVED_GATE = "requires_"
_DEPRECATED_GATES = {"requires_env": "env", "requires_command": "tool"}
_TARGET_GATING_KEYS = {
    "load_when",
    "targets",
    "exclude_targets",
    "extra_variants",
}

InstallFailure = Literal["size_guard_failed", "pi_package_failed", "install_failed"]


class InstallFailed(str):
    """An `InstallFailure` kind that also names the first pi step that failed."""

    pi_step: str | None

    def __new__(cls, kind: InstallFailure, pi_step: str | None = None) -> Self:
        """Return the failure ``kind``, carrying ``pi_step``: a package name, ``cline-hooks`` or None."""
        failure = super().__new__(cls, kind)
        failure.pi_step = pi_step
        return failure


_MAX_SUMMARY_NAMES = 8
_changes: dict[tuple[str, str], dict[str, set[str]]] = {}
_current_target = ""


@contextlib.contextmanager
def _target_scope(target: str) -> Iterator[None]:
    """Attribute the changes recorded inside the block to ``target``."""
    global _current_target
    previous, _current_target = _current_target, target
    try:
        yield
    finally:
        _current_target = previous


def _record_change(action: str, group: str, name: str) -> None:
    """Remember a change for the end-of-run summary, per action and group."""
    targets = _changes.setdefault((action, group), {}).setdefault(name, set())
    if _current_target:
        targets.add(_current_target)


def _log_changes() -> None:
    """Log one line per action and group, naming what changed across all targets."""
    for (action, group), names in _changes.items():
        targets = set().union(*names.values())
        shown = sorted(names)[:_MAX_SUMMARY_NAMES]
        hidden = len(names) - len(shown)
        where = (
            ""
            if not targets
            else f" ({len(targets)} agents)"
            if len(targets) > 1
            else f" ({next(iter(targets))})"
        )
        more = f" and {hidden} more" if hidden else ""
        log("success", f"{action} {group}: {', '.join(shown)}{more}{where}")
    _changes.clear()


_PI_PACKAGE = "@earendil-works/pi-coding-agent"


def _run_tool(
    args: list[str],
    env: dict[str, str] | None = None,
    *,
    progress_on_stderr: bool = False,
) -> int:
    """Run a companion tool, showing its stdout only with --verbose or on failure.

    Its stderr is shown as a warning, or at the stdout level when progress_on_stderr is set.

    Args:
        args: Command line to run.
        env: Environment for the command, or None to inherit.
        progress_on_stderr: Show stderr like stdout, for a tool such as npm
            that writes notices to stderr.

    Returns:
        The tool's exit code.
    """
    result = subprocess.run(args, env=env, check=False, capture_output=True, text=True)
    stdout_level: LogLevel = "warn" if result.returncode else "debug"
    stdout_lines = (result.stdout or "").splitlines()
    stderr_lines = (result.stderr or "").splitlines()
    for line in stdout_lines:
        log(stdout_level, line)
    for line in stderr_lines:
        log(stdout_level if progress_on_stderr else "warn", line)
    if result.returncode and not (stdout_lines or stderr_lines):
        log("warn", f"{shlex.join(args)} failed with exit code {result.returncode}")
    return result.returncode


def _path_without_venvs() -> str:
    """Return `PATH` without virtual environment scripts directories."""
    return os.pathsep.join(
        entry
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not (Path(entry).resolve().parent / "pyvenv.cfg").exists()
    )


def user_binary(name: str) -> str | None:
    """Find a companion tool of the user-wide install, never one in a project venv.

    Args:
        name: The tool's executable name.

    Returns:
        The tool's path, or None where the user-wide install lacks it. An
        outdated cline-hooks lacking the user-wide lookup falls back to `PATH`
        without virtual environment scripts directories.
    """
    try:
        from cline_hooks.core.user_install import resolve_user_binary
    except ModuleNotFoundError as error:
        if error.name != "cline_hooks.core.user_install":
            raise
        return shutil.which(name, path=_path_without_venvs())
    binary = resolve_user_binary(name)
    return str(binary) if binary else None


def _pi_agent_dir() -> Path:
    """Return pi's config directory.

    Returns:
        ``$PI_CODING_AGENT_DIR`` where set and no install root is given, else
        ``~/.pi/agent`` under the home directory.
    """
    override = os.environ.get("PI_CODING_AGENT_DIR")
    return (
        Path(override).expanduser()
        if override and not is_rooted()
        else user_home() / ".pi" / "agent"
    )


def _opencode_config_dir() -> Path:
    """Return opencode's global config directory.

    Returns:
        ``$OPENCODE_CONFIG_DIR``, else ``$XDG_CONFIG_HOME/opencode``, where set
        and no install root is given, else ``~/.config/opencode`` under the
        home directory.
    """
    if not is_rooted():
        if override := os.environ.get("OPENCODE_CONFIG_DIR"):
            return Path(override).expanduser()
        if xdg := os.environ.get("XDG_CONFIG_HOME"):
            return Path(xdg).expanduser() / "opencode"
    return user_home() / ".config" / "opencode"


def _get_dirs() -> dict[str, dict[str, Path]]:
    """Build destination directories used during installation.

    Returns:
        Mapping of agent names to their content directories.
    """
    home = user_home()
    pi_agent = _pi_agent_dir()
    opencode = _opencode_config_dir()
    return {
        "kiro": {
            "rules": home / ".kiro" / "steering",
        },
        "claude-code": {
            "rules": home / ".claude" / "rules",
            "agents": home / ".claude" / "agents",
        },
        "codex": {
            "rules": home / ".codex",
            "skills": home / ".codex" / "skills",
        },
        "antigravity": {
            "rules": home / ".gemini" / "config",
            "skills": home / ".gemini" / "config" / "skills",
        },
        "opencode": {
            "rules": opencode,
            "skills": opencode / "skills",
        },
        "pi": {
            "rules": pi_agent,
            "skills": pi_agent / "skills",
            "agents": pi_agent / "agents",
            "workflows": pi_agent / "prompts",
        },
    }


def content_subdirs(agent_name: str) -> list[str]:
    """Return the rules/workflows content subdirs installed for an agent.

    Args:
        agent_name: Agent name.

    Returns:
        ``rules``, plus ``workflows`` for the agents that install workflows.
    """
    return [s for s in ("rules", "workflows") if s in _get_dirs()[agent_name]]


def _skills_parent(dirs: dict[str, dict[str, Path]], agent: str) -> Path:
    """Return the directory whose ``skills`` subdir holds an agent's skills.

    Agents with an explicit ``skills`` destination (e.g. codex) use its parent;
    others derive it from the ``rules`` directory's parent.

    Args:
        dirs: Destination directory mapping from ``_get_dirs``.
        agent: Agent name.

    Returns:
        Parent directory that contains the agent's ``skills`` subdirectory.
    """
    agent_dirs = dirs[agent]
    if "skills" in agent_dirs:
        return agent_dirs["skills"].parent
    return agent_dirs["rules"].parent


def _get_cline_symlinks() -> list[Path]:
    """Return the directory symlinks older versions created for Cline.

    Returns:
        Symlink paths, for removal on uninstall.
    """
    home = user_home()
    cline_base = (
        (home / "Cline") if sys.platform == "linux" else (home / "Documents" / "Cline")
    )
    return [cline_base / "Rules", cline_base / "Workflows"]


def _write_text(path: Path, content: str) -> None:
    """Write UTF-8 text to disk.

    Args:
        path: Destination path.
        content: Text to write.
    """
    path.write_text(content, encoding="utf-8")


def _env_var_set(name: str) -> bool:
    """Check whether an env var is set in the process env or Claude Code settings.

    Args:
        name: Environment variable name.

    Returns:
        True if the variable has a truthy value in ``os.environ`` or in the
        ``env`` block of ``~/.claude/settings.json``.
    """
    if os.environ.get(name):
        return True
    settings_path = user_home() / ".claude" / "settings.json"
    if not settings_path.exists():
        return False
    try:
        settings = json.loads(_read_text(settings_path))
    except (json.JSONDecodeError, OSError):
        return False
    return bool(settings.get("env", {}).get(name))


def _override_key(target: str, key: str) -> str:
    """Return the frontmatter key that overrides ``key`` for one target.

    Args:
        target: Target agent name.
        key: Frontmatter key being overridden.

    Returns:
        ``<target>_<key>``, with hyphens in the target name as underscores.
    """
    return f"{target.replace('-', '_')}_{key}"


def _gating_value(frontmatter: dict[str, str], key: str, target: str) -> str:
    """Return a gating key's value, honouring a target-specific override.

    Args:
        frontmatter: Parsed frontmatter key-value pairs.
        key: Gating key.
        target: Target agent name whose override wins when set.

    Returns:
        The override's value if present, else the base key's, else empty.
    """
    return frontmatter.get(_override_key(target, key), frontmatter.get(key, ""))


_ASSUMED_COMMANDS: set[str] = set()


@contextlib.contextmanager
def assume_commands(*commands: str) -> Iterator[None]:
    """Treat the given commands as on PATH for ``load_when: tool:`` gates.

    Args:
        *commands: Command names to treat as present.

    Yields:
        Control, with the commands assumed present until the block exits.
    """
    added = set(commands) - _ASSUMED_COMMANDS
    _ASSUMED_COMMANDS.update(added)
    try:
        yield
    finally:
        _ASSUMED_COMMANDS.difference_update(added)


def _command_on_path(command: str) -> bool:
    """Report whether a command is on PATH or assumed present."""
    return command in _ASSUMED_COMMANDS or shutil.which(command) is not None


def _passes_gate(src: Path, *, deferred: bool = False, target: str = "") -> bool:
    """Check a source file's ``load_when`` and ``source_file`` gates, if present.

    Args:
        src: Source file path.
        deferred: The source is a pi rule, whose session can check a condition.
        target: Target agent name whose ``<target>_load_when`` overrides
            ``load_when``.

    Returns:
        False if the file should be skipped.
    """
    try:
        content = _read_text(src)
    except OSError:
        return True
    _, frontmatter = parse_frontmatter(content)
    declared = _migrated(frontmatter)
    declared["load_when"] = _gating_value(declared, "load_when", target)
    return _requirements_met(declared, deferred=deferred)


def _requirements_met(declared: dict[str, Any], *, deferred: bool = False) -> bool:
    """Check the ``load_when`` and ``source_file`` gates among a set of declared keys.

    Args:
        declared: Frontmatter or pi package entry keys.
        deferred: The keys are a pi rule's, whose session can check a condition.

    Returns:
        True if any ``source_file`` glob matches a file, and every ``load_when``
        condition decided at install time holds: ``env:<NAME>`` when the
        variable is set, ``tool:<command>`` when the command is on PATH.
    """
    if "source_file" in declared and resolve_source_file(declared) is None:
        return False
    install, _ = _split_conditions(declared, deferred=deferred)
    return all(
        _env_var_set(name) if kind == "env" else _command_on_path(name)
        for kind, _, name in (c.partition(":") for c in install)
    )


def _conditions(value: Any) -> list[str]:
    """Split a ``load_when`` or ``roles`` value, one item or a ``[a, b]`` list, into items.

    Args:
        value: A string, or a list of strings, as declared.

    Returns:
        The items, stripped of quotes, in source order.
    """
    values = value if isinstance(value, list) else [value]
    items = (
        c.strip().strip("'\"")
        for v in values
        for c in str(v).strip().strip("[]").split(",")
    )
    return [c for c in items if c]


def _lead_only(declared: dict[str, Any]) -> bool:
    """Return whether a source declares no roles, or only ``lead``."""
    return set(_conditions(declared.get("roles", []))) <= {"lead"}


def _split_conditions(
    declared: dict[str, Any], *, deferred: bool
) -> tuple[list[str], str | None]:
    """Split ``load_when`` into the conditions decided at install time and the one left to the session.

    A pi rule with no roles or only ``lead`` leaves a single condition to the
    session. With more conditions, the session gets the one that is not
    ``env:`` or ``tool:``, if any. Everywhere else, ``env:`` and ``tool:`` are
    decided at install time and other kinds are not checked.

    Args:
        declared: Frontmatter or pi package entry keys.
        deferred: The keys are a pi rule's, whose session can check a condition.

    Returns:
        The ``env:`` and ``tool:`` conditions to check now, and the session's
        condition or None.
    """
    conditions = _conditions(declared.get("load_when", []))
    session = deferred and _lead_only(declared)
    if session and len(conditions) == 1:
        return [], conditions[0]
    install = [c for c in conditions if c.partition(":")[0] in _LOAD_WHEN_KINDS]
    rest = [c for c in conditions if c not in install]
    return install, rest[0] if session and rest else None


def _target_names(src: Path, key: str, target: str = "") -> set[str]:
    """Return the agent names listed under a comma-separated frontmatter key.

    Args:
        src: Source file path.
        key: Frontmatter key holding the comma-separated agent names.
        target: Target agent name whose key override applies.

    Returns:
        Set of agent names; empty if the key is absent.
    """
    try:
        content = _read_text(src)
    except OSError:
        return set()
    _, frontmatter = parse_frontmatter(content)
    return {
        name.strip()
        for name in _gating_value(frontmatter, key, target).split(",")
        if name.strip()
    }


def _targets_agent(src: Path, name: str) -> bool:
    """Return whether a source file installs to the named agent.

    ``targets`` lists the only agents to install to; ``exclude_targets`` lists
    agents to skip. Neither key means every agent.

    Args:
        src: Source file path.
        name: Agent name.

    Returns:
        True if the file installs to ``name``.
    """
    included = _target_names(src, "targets", name)
    return (not included or name in included) and name not in _target_names(
        src, "exclude_targets", name
    )


def _dist_prompts_dir(dist: Distribution, module: str) -> Path | None:
    """Return the prompts directory of the local checkout ``dist`` was installed from, if any."""
    raw_direct_url = dist.read_text("direct_url.json")
    direct_url = json.loads(raw_direct_url) if raw_direct_url else {}
    if "dir_info" not in direct_url:
        return None
    root = Path(url2pathname(urlparse(direct_url["url"]).path))
    return next(
        (
            candidate
            for candidate in (
                root / "src" / module / "prompts",
                root / module / "prompts",
            )
            if candidate.is_dir()
        ),
        None,
    )


@cache
def prompts_dir(module: str) -> Path:
    """Return a package's prompts directory, from its checkout if installed from one.

    Args:
        module: The importable package name.

    Returns:
        The prompts directory in the local checkout the package was installed
        from, or the one inside the installed package.
    """
    for dist_name in packages_distributions().get(module, []):
        if checkout := _dist_prompts_dir(distribution(dist_name), module):
            return checkout
    return Path(str(files(module) / "prompts"))


def _discover_overlay_paths(*, quiet: bool = False) -> list[Path]:
    """Discover overlay directories from installed packages via entry_points.

    Packages declare an ``llm_prompts`` entry point group where each entry
    point value is the package name. The prompts directory is resolved via
    ``prompts_dir(<package>)``.

    Args:
        quiet: Skip logging each successfully discovered overlay.

    Returns:
        List of overlay directory paths from installed packages.
    """
    from importlib.metadata import entry_points

    paths: list[Path] = []
    for ep in entry_points(group="llm_prompts"):
        try:
            overlay_path = prompts_dir(ep.value)
            if overlay_path.is_dir():
                if not quiet:
                    log("info", f"[overlay] Discovered '{ep.name}' at {overlay_path}")
                paths.append(overlay_path)
            else:
                log(
                    "warn", f"[overlay] '{ep.name}' path does not exist: {overlay_path}"
                )
        except Exception as e:
            log("error", f"[overlay] Failed to load '{ep.name}': {e}")
    return paths


def _rendered_content(src: Path, vars_path: Path, target: str) -> str:
    """Render a shared source file's content for one target, without writing it.

    Args:
        src: Source template path.
        vars_path: Variables JSON path.
        target: Render target.

    Returns:
        Rendered content, as it would be installed.
    """
    return render_template(str(src), str(vars_path), target)


def _install_rendered(
    src: Path,
    dest: Path,
    vars_path: Path,
    target: str,
    label: str,
    group: str = "files",
) -> None:
    """Render and install a templated file.

    Args:
        src: Source template path.
        dest: Destination file path.
        vars_path: Variables JSON path.
        target: Render target.
        label: Log label for this file.
        group: Summary group this file belongs to.
    """
    try:
        output = _rendered_content(src, vars_path, target)
    except Exception as e:
        log("error", f"Failed to render {label}: {e}")
        return

    _write_if_changed(dest, output, label, group)


def _write_if_changed(
    dest: Path, output: str, label: str, group: str = "files"
) -> None:
    """Write output to dest only if it differs, recording the action taken.

    Args:
        dest: Destination file path.
        output: Content to write.
        label: Log label for this file.
        group: Summary group this file belongs to.
    """
    if dest.exists():
        if _read_text(dest) == output:
            log("debug", f"{label} is up to date. Skipping.")
            return
        action = "Updated"
    else:
        action = "Installed"

    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        write_text_atomic(dest.resolve(), output)
        log("debug", f"{action} {label}")
        _record_change(
            action, group, dest.parent.name if dest.name == "SKILL.md" else dest.name
        )
    except Exception as e:
        log("error", f"Failed to install {label}: {e}")


def _linked_content(src: Path) -> str:
    """Return an agent-specific source file's content, without writing it.

    Only the gating frontmatter keys are stripped; everything else, including
    the rest of the frontmatter, is carried verbatim - agent-specific sources
    never go through variable substitution or per-target rendering.

    Args:
        src: Source file path.

    Returns:
        Content as it would be installed.
    """
    return strip_gating_keys(_read_text(src), _GATING_FRONTMATTER_KEYS)


def _install_linked(src: Path, dest: Path, label: str, group: str = "files") -> None:
    """Install a file by copying source content to destination.

    Args:
        src: Source file path.
        dest: Destination file path.
        label: Log label for this file.
        group: Summary group this file belongs to.
    """
    src_content = _linked_content(src)
    if dest.exists() and not dest.is_symlink():
        if _read_text(dest) == src_content:
            log("debug", f"{label} is up to date. Skipping.")
            return
        action = "Updated"
    else:
        if dest.is_symlink() and dest.resolve() == src.resolve():
            log("debug", f"{label} is up to date. Skipping.")
            return
        action = "Installed" if not dest.exists() else "Updated"

    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        _write_text(dest, src_content)
        log("debug", f"{action} {label}")
        _record_change(action, group, dest.name)
    except Exception as e:
        log("error", f"Failed to install {label}: {e}")


@dataclass(frozen=True)
class _AllExcept:
    """Skip set holding every source except ``kept``."""

    kept: frozenset[Path]

    def __contains__(self, item: object) -> bool:
        return item not in self.kept


@dataclass
class _Agent:
    """Agent installation configuration."""

    name: str
    root_dir: Path
    dirs: dict[str, dict[str, Path]]

    def vars_path(self) -> Path:
        """Return the path to the agent's variables JSON file."""
        return self.root_dir / self.name / "vars.json"

    def agent_src(self, subdir: str) -> Path:
        """Return the path to agent-specific source files for a content subdir."""
        return self.root_dir / self.name / subdir

    def dest_dir(self, subdir: str) -> Path:
        """Return the destination directory for a content subdir."""
        return self.dirs[self.name][subdir]

    def dest_name(self, src: Path, subdir: str) -> str:
        """Return the destination filename for a source file."""
        return src.name

    def joins_rule(self, src: Path) -> bool:
        """Return whether a rule source is joined into the agent's single rules file."""
        return False

    def install_rules(
        self,
        shared_src: Path,
        overlay_srcs: list[Path],
        overlay_agent_srcs: list[Path],
        skip_set: Container[Path] = frozenset(),
        previous_manifest: "dict[str, AgentManifest] | None" = None,
    ) -> set[str]:
        """Install rule content, returning the destination filenames written.

        Args:
            shared_src: Base shared rules source directory.
            overlay_srcs: Overlay shared rules directories in priority order.
            overlay_agent_srcs: Overlay agent-specific rules directories.
            skip_set: Resolved source paths to leave untouched.
            previous_manifest: The manifest from the previous installation.

        Returns:
            Set of destination filenames that were installed.
        """
        return _install_content(
            self,
            "rules",
            shared_src,
            overlay_srcs,
            overlay_agent_srcs,
            skip_set,
            previous_manifest,
        )


class _CodexAgent(_Agent):
    """Codex agent that concatenates all rules into a single AGENTS.md file."""

    AGENTS_MD: ClassVar[str] = "AGENTS.md"

    def joins_rule(self, src: Path) -> bool:
        return True

    def files_kept(
        self,
        dest: Path,
        rule_names: list[str],
        skip_set: Container[Path],
        previous_manifest: "dict[str, AgentManifest] | None",
        *,
        incomplete: bool,
    ) -> set[str] | None:
        """Return the filenames to leave as they are instead of writing the joined file.

        Args:
            dest: The joined rules file.
            rule_names: Filenames of the rules joined into ``dest``.
            skip_set: Resolved source paths to leave untouched.
            previous_manifest: The manifest from the previous installation.
            incomplete: Whether a rule is held back or failed to render.

        Returns:
            Filenames to leave untouched, or ``None`` to write the file.
        """
        return {self.AGENTS_MD} if incomplete and dest.exists() else None

    def install_rules(
        self,
        shared_src: Path,
        overlay_srcs: list[Path],
        overlay_agent_srcs: list[Path],
        skip_set: Container[Path] = frozenset(),
        previous_manifest: "dict[str, AgentManifest] | None" = None,
    ) -> set[str]:
        from .manifest import read_rendered_rule, write_rendered_rules

        dest_dir = self.dest_dir("rules")
        vars_path = self.vars_path()
        dest = dest_dir / self.AGENTS_MD

        log("debug", f"[{self.name}] Installing rules...")
        collected = _collect_content_srcs(
            self, "rules", shared_src, overlay_srcs, overlay_agent_srcs
        )

        rules: dict[str, str] = {}
        held_back: list[str] = []
        joined = sorted(
            (name, src) for name, src, _ in collected if self.joins_rule(src)
        )
        for name, src in joined:
            if src.resolve() in skip_set:
                cached = read_rendered_rule(self.name, name)
                if cached is not None:
                    rules[name] = cached
                    continue
                if not isinstance(skip_set, _AllExcept):
                    held_back.append(name)
                    continue
            try:
                rules[name] = render_template(str(src), str(vars_path), self.name)
            except Exception as e:
                log("error", f"Failed to render rules/{src.name}: {e}")

        for name in held_back:
            log(
                "warn",
                f"[{self.name}] Held back {self.AGENTS_MD}: "
                f"rules/{name} skipped with no cached copy",
            )
        names = [name for name, _ in joined]
        kept = self.files_kept(
            dest,
            names,
            skip_set,
            previous_manifest,
            incomplete=bool(held_back or len(rules) < len(joined)),
        )
        if kept is not None:
            return kept

        output = normalize_whitespace("\n\n".join(rules.values()))

        dest_dir.mkdir(parents=True, exist_ok=True)
        _write_if_changed(dest, output, self.AGENTS_MD, "rules")
        if not dest.is_file() or dest.read_text(encoding="utf-8") != output:
            kept = self.files_kept(
                dest, names, skip_set, previous_manifest, incomplete=True
            )
            return {self.AGENTS_MD} if kept is None else kept
        write_rendered_rules(self.name, rules)
        return {self.AGENTS_MD}


class _AntigravityAgent(_CodexAgent):
    """Antigravity agent that concatenates all rules into a single AGENTS.md file."""

    AGENTS_MD: ClassVar[str] = "AGENTS.md"


class _OpencodeAgent(_CodexAgent):
    """Opencode agent that concatenates all rules into its global AGENTS.md file."""

    AGENTS_MD: ClassVar[str] = "AGENTS.md"


class _ClaudeAgent(_CodexAgent):
    """Claude Code agent that joins its always-loaded rules into one file.

    Rules scoped with ``paths`` or ``claude_code_paths`` stay separate files,
    so Claude Code keeps loading them only for matching files.
    """

    AGENTS_MD: ClassVar[str] = "llm-prompts.md"

    def joins_rule(self, src: Path) -> bool:
        return not _scoped_paths(
            parse_frontmatter(_read_text(src))[1], CLAUDE_CODE_PATHS
        )

    def _previous_files(
        self, previous_manifest: "dict[str, AgentManifest] | None"
    ) -> set[Path]:
        entry = (previous_manifest or {}).get(self.name, {})
        return {Path(f) for f in entry.get("files", [])}

    def files_kept(
        self,
        dest: Path,
        rule_names: list[str],
        skip_set: Container[Path],
        previous_manifest: "dict[str, AgentManifest] | None",
        *,
        incomplete: bool,
    ) -> set[str] | None:
        previous = self._previous_files(previous_manifest)
        if dest in previous and dest.exists():
            return {dest.name} if incomplete else None
        legacy = {
            n
            for n in rule_names
            if (dest.parent / n) in previous and (dest.parent / n).is_file()
        }
        if isinstance(skip_set, _AllExcept) or (incomplete and legacy):
            return legacy
        return None

    def install_rules(
        self,
        shared_src: Path,
        overlay_srcs: list[Path],
        overlay_agent_srcs: list[Path],
        skip_set: Container[Path] = frozenset(),
        previous_manifest: "dict[str, AgentManifest] | None" = None,
    ) -> set[str]:
        bundle = self.dest_dir("rules") / self.AGENTS_MD
        if any(
            name.casefold() == self.AGENTS_MD.casefold()
            for name, _, _ in _collect_content_srcs(
                self, "rules", shared_src, overlay_srcs, overlay_agent_srcs
            )
        ):
            raise RuntimeError(
                f"rules/{self.AGENTS_MD} is the name of the joined rules file. "
                "Rename the rule."
            )
        if (bundle.is_symlink() or bundle.exists()) and bundle not in (
            self._previous_files(previous_manifest)
        ):
            raise RuntimeError(
                f"{bundle} exists and was not installed by llm-prompts. "
                "Move or delete it, then run the command again."
            )
        args = (shared_src, overlay_srcs, overlay_agent_srcs, skip_set)
        bundled = super().install_rules(*args, previous_manifest)
        return bundled | _install_content(
            self,
            "rules",
            *args,
            previous_manifest,
            include_joined=self.AGENTS_MD not in bundled,
        )


class _PiAgent(_CodexAgent):
    """Pi agent that concatenates all rules into its global AGENTS.md file."""

    AGENTS_MD: ClassVar[str] = "AGENTS.md"
    DELEGATE_AGENTS_MD: ClassVar[str] = "AGENTS.delegate.md"
    READER_AGENTS_MD: ClassVar[str] = "AGENTS.reader.md"
    WRITER_AGENTS_MD: ClassVar[str] = "AGENTS.writer.md"


REMOVED_AGENTS = ("cline", "copilot")
AGENT_CLASSES: dict[str, type[_Agent]] = {
    "kiro": _Agent,
    "claude-code": _ClaudeAgent,
    "codex": _CodexAgent,
    "antigravity": _AntigravityAgent,
    "opencode": _OpencodeAgent,
    "pi": _PiAgent,
}

# Frontmatter keys consumed by the installer's own gating logic
# (_passes_gate, _targets_agent), with their per-target overrides.
# These are stripped from agent-specific files before install so they never
# leak into the installed copy.
_GATING_FRONTMATTER_KEYS = {
    *_DEPRECATED_GATES,
    "audience",
    "generate_variants",
    "load_when",
    "roles",
    "rules",
    *_TARGET_GATING_KEYS,
    *(_override_key(t, k) for t in AGENT_CLASSES for k in _TARGET_GATING_KEYS),
}

_AGENT_ROLES = tuple(
    sorted(
        {
            frontmatter["name"]
            for source in (Path(__file__).parent / "prompts").glob("*/agents/*.md")
            if (frontmatter := parse_frontmatter(source.read_text(encoding="utf-8"))[1])
            and frontmatter.get("omitClaudeMd") != "true"
        }
    )
)
_RULE_ROLES = frozenset({"lead", *_AGENT_ROLES})
_MAIN_AUDIENCE = "main"
_WRITER_AUDIENCE = "writer"
_AUDIENCES = (_MAIN_AUDIENCE, _WRITER_AUDIENCE)
_LOAD_WHEN_PREFIX = "when:"
_PATHS_PREFIX = "paths:"
_MAIN_ONLY_KEY = "audience:main"
_CONDITIONAL_RULES_FILE = "conditional-rules.json"
_TELEMETRY_SPOOL_FILE = "telemetry-spool.json"
_PROMPT_LINT_FILE = "prompt-lint.json"


def _migrated(declared: dict[str, Any], label: str = "") -> dict[str, Any]:
    """Add a deprecated ``requires_env`` or ``requires_command`` key to ``load_when``.

    Args:
        declared: Frontmatter or pi package entry keys, with string or list values.
        label: Source name to log a deprecation warning for; empty logs none.

    Returns:
        The keys with each deprecated gate appended to the ``load_when``
        conditions as ``env:<NAME>`` or ``tool:<command>``.
    """
    migrated = dict(declared)
    added: list[str] = []
    listed = False
    for key, kind in _DEPRECATED_GATES.items():
        value = migrated.pop(key, None)
        if value is not None and (conditions := _conditions(value)):
            listed = isinstance(value, list)
            added.append(f"{kind}:{conditions[0]}")
    if not added:
        return migrated
    conditions = [*_conditions(migrated.get("load_when", [])), *added]
    text = conditions[0] if len(conditions) == 1 else f"[{', '.join(conditions)}]"
    migrated["load_when"] = [text] if listed else text
    if label:
        keys = [k for k in _DEPRECATED_GATES if k in declared]
        verb = "are" if len(keys) > 1 else "is"
        log(
            "warn",
            f"{label}: {', '.join(keys)} {verb} deprecated - use load_when: {text}",
        )
    return migrated


def _frontmatter_values(content: str, label: str = "") -> dict[str, list[str]]:
    """Return a source's raw frontmatter values by key.

    Args:
        content: Source content, frontmatter intact.
        label: Source name to log a deprecation warning for; empty logs none.

    Returns:
        Every value declared for each key, in source order, after
        ``_migrated``.
    """
    split = split_frontmatter(content)
    values: dict[str, list[str]] = {}
    for line in split[0] if split else []:
        key, _, value = line.partition(":")
        values.setdefault(key.strip(), []).append(value.strip())
    return _migrated(values, label)


def _declared_condition(declared: dict[str, list[str]], label: str) -> None:
    """Validate the ``audience``, ``paths`` and ``load_when`` keys of a source.

    Args:
        declared: Every value declared for each key.
        label: Source name for error messages.

    Raises:
        ValueError: A removed ``requires_*`` key is declared, ``audience`` is
            not ``main`` or ``writer``, or is combined with ``paths``, or ``load_when`` is
            empty, has ``env:`` or ``tool:`` without a value, is combined with
            ``paths`` or ``audience: writer``, or has more than one other condition, or one with
            ``roles`` other than ``lead``. A ``<target>_load_when`` follows
            the same rules, and may also be ``[]``.
    """
    if removed := sorted(k for k in declared if _REMOVED_GATE in k):
        raise ValueError(
            f"{label}: {', '.join(removed)} is no longer supported - use "
            "load_when: env:<NAME> or load_when: tool:<command>"
        )
    audience = declared.get("audience", [])
    if audience and audience[0] not in _AUDIENCES:
        raise ValueError(
            f"{label}: invalid audience '{audience[0]}' - use "
            + " or ".join(f"'{a}'" for a in _AUDIENCES)
        )
    if audience and "paths" in declared:
        raise ValueError(f"{label}: audience cannot be combined with paths")
    overrides = [_override_key(t, "load_when") for t in AGENT_CLASSES]
    for key in (k for k in ("load_when", *overrides) if k in declared):
        if key != "load_when" and declared[key] == ["[]"]:
            continue
        conditions = _conditions(declared[key])
        split = [c.partition(":") for c in conditions]
        if not conditions or any(k in _LOAD_WHEN_KINDS and not v for k, _, v in split):
            raise ValueError(
                f"{label}: invalid {key} '{', '.join(declared[key])}' - use "
                + ", ".join(f"{k}:<value>" for k in _LOAD_WHEN_KINDS)
                + " or a list of conditions"
            )
        if "paths" in declared:
            raise ValueError(f"{label}: {key} cannot be combined with paths")
        if audience == [_WRITER_AUDIENCE]:
            raise ValueError(f"{label}: {key} cannot be combined with audience: writer")
        other = [
            c for c, (k, _, _) in zip(conditions, split) if k not in _LOAD_WHEN_KINDS
        ]
        if len(other) > 1 or (other and not _lead_only(declared)):
            raise ValueError(
                f"{label}: {key} allows one condition other than env: or tool:, "
                "and only with no roles or roles: lead"
            )


def _validate_rule_conditions(root_dir: Path, overlay_dirs: list[Path]) -> None:
    """Validate the conditions of every rule, skill and agent source and pi package.

    Args:
        root_dir: Core prompts directory.
        overlay_dirs: Overlay prompts directories.

    Raises:
        ValueError: A source's condition frontmatter is invalid.
    """
    errors: list[str] = []
    for base in (root_dir, *overlay_dirs):
        sources = [
            *base.glob("*/rules/*.md"),
            *base.glob("*/skills/*/SKILL.md"),
            *base.glob("*/agents/*.md"),
        ]
        declared = [
            (_frontmatter_values(_read_text(src), str(src)), str(src))
            for src in sorted(sources)
        ]
        settings = base / "pi" / "settings.json"
        if settings.is_file():
            entries = json.loads(_read_text(settings)).get("packages", [])
            label = str(settings)
            declared += [
                (
                    _migrated(
                        {
                            k: v if isinstance(v, list) else [str(v)]
                            for k, v in entry.items()
                        },
                        label,
                    ),
                    label,
                )
                for entry in entries
                if isinstance(entry, dict)
            ]
        for values, label in declared:
            try:
                _declared_condition(values, label)
            except ValueError as e:
                errors.append(str(e))
            if label == str(settings) and any(
                c.partition(":")[0] not in _LOAD_WHEN_KINDS
                for c in _conditions(values.get("load_when", []))
            ):
                errors.append(
                    f"{label}: a package's load_when allows only env: and tool:"
                )
    if errors:
        raise ValueError("; ".join(errors))


def _parse_roles(content: str, label: str) -> frozenset[str]:
    """Read the Pi roles a rule is selected for from its ``roles`` frontmatter.

    Args:
        content: Rule content after template substitution, frontmatter intact.
        label: Rule name for error messages.

    Returns:
        ``{"when:<condition>"}``, plus ``main`` when ``audience: main`` keeps the
        rule out of delegates, when ``_split_conditions`` leaves a condition to
        the session, else the declared roles, or ``{"core"}`` when it declares
        none or declares ``all``, plus the audience (``main`` or ``writer``),
        plus ``paths:<glob>`` for each ``paths`` glob.

    Raises:
        ValueError: ``roles`` is empty, malformed, or names an unknown role
            (``core`` is the default and cannot be declared), or
            ``_declared_condition`` rejects the rule.
    """
    declared = _frontmatter_values(content)
    _declared_condition(declared, label)
    audience = declared.get("audience", [])
    extra = frozenset(audience[:1])
    _, condition = _split_conditions(declared, deferred=True)
    if condition:
        return frozenset({_LOAD_WHEN_PREFIX + condition}) | extra
    roles_value = declared.get("roles", [])
    paths = [
        _PATHS_PREFIX + p.strip()
        for value in declared.get("paths", [])
        for p in value.strip("'\"").split(",")
        if p.strip()
    ]
    extra |= frozenset(paths)
    if not roles_value:
        return frozenset({"core"}) | extra
    tokens = [t.strip() for t in roles_value[0].strip("'\"").split(",")]
    if tokens == ["all"]:
        return frozenset({"core"}) | extra
    roles = frozenset(tokens)
    if "" in roles or not roles <= _RULE_ROLES:
        raise ValueError(
            f"{label}: invalid roles '{roles_value[0]}' - "
            f"use 'all' (or omit roles) for a core rule, or any of {sorted(_RULE_ROLES)}"
        )
    return roles | extra


_CODEX_DOC_LIMIT = 32768
_CODEX_DOC_LIMIT_RAISED = 65536
_CODEX_REVIEW_SKILL = "ask-codex"


def _ensure_codex_doc_limit(config_path: Path, agents_md_path: Path) -> None:
    """Raise Codex's project_doc_max_bytes when AGENTS.md would be truncated.

    Codex truncates instruction files at ``project_doc_max_bytes`` (default
    32768). When the generated ``AGENTS.md`` exceeds that and the config does not
    already set the key, insert it before the first table header so the full file
    is loaded.

    Args:
        config_path: Path to ``~/.codex/config.toml``.
        agents_md_path: Path to the generated ``AGENTS.md``.
    """
    import tomllib

    if not agents_md_path.exists() or not config_path.exists():
        return
    if agents_md_path.stat().st_size <= _CODEX_DOC_LIMIT:
        return

    text = _read_text(config_path)
    try:
        if "project_doc_max_bytes" in tomllib.loads(text):
            return
    except tomllib.TOMLDecodeError:
        log("warn", f"Could not parse {config_path}; skipping doc-limit update.")
        return

    lines = text.splitlines(keepends=True)
    new_line = f"project_doc_max_bytes = {_CODEX_DOC_LIMIT_RAISED}\n"
    insert_at = next(
        (i for i, line in enumerate(lines) if line.lstrip().startswith("[")),
        len(lines),
    )
    lines.insert(insert_at, new_line)
    _write_text(config_path, "".join(lines))
    log("success", f"Set project_doc_max_bytes = {_CODEX_DOC_LIMIT_RAISED} in config.")


def _codex_review_servers(root_dir: Path, overlay_dirs: Sequence[Path]) -> set[str]:
    """Return the MCP servers the reviewer agent may use read-only.

    Args:
        root_dir: This package's own prompts directory.
        overlay_dirs: Overlay prompts directories in priority order.
    """
    reviewer = next(
        (
            text
            for name, _, text in _agent_sources(
                _agent_source_dirs(root_dir, overlay_dirs, "codex")
            )
            if name == "reviewer.md"
        ),
        "",
    )
    return set(
        frontmatter_list(parse_frontmatter(reviewer)[1].get("mcp_read_only", ""))
    )


def _write_codex_review_profile(
    codex_dir: Path, profile_name: str, read_only_servers: set[str]
) -> Path | None:
    """Write a codex profile allowing only the read-only tools of the given MCP servers.

    Args:
        codex_dir: The ``~/.codex`` directory.
        profile_name: Profile name, used as ``<name>.config.toml``.
        read_only_servers: MCP servers whose read-only tools stay enabled.

    Returns:
        Path of the written profile, or None if config.toml is missing or unparsable.
    """
    import tomllib

    config_path = codex_dir / "config.toml"
    if not config_path.exists():
        return None
    try:
        config = tomllib.loads(_read_text(config_path))
    except tomllib.TOMLDecodeError:
        log("warn", f"Could not parse {config_path}; skipping review profile.")
        return None

    tables = []
    for section in ("mcp_servers", "plugins"):
        for name, entry in config.get(section, {}).items():
            tools = (
                read_only_tools(entry)
                if section == "mcp_servers" and name in read_only_servers
                else []
            )
            if tools:
                setting = f"enabled_tools = {json.dumps(tools)}"
            else:
                setting = "enabled = false"
                if name in read_only_servers:
                    log(
                        "warn",
                        f"Could not read MCP server {name}'s tool annotations; the review profile disables it.",
                    )
            tables.append(f"[{section}.{json.dumps(name)}]\n{setting}\n")
    profile_path = codex_dir / f"{profile_name}.config.toml"
    _write_text(profile_path, "\n".join(tables))
    return profile_path


def _check_unmanaged(
    dest_dir: Path, managed: set[str], label: str, *, is_dir: bool = False
) -> None:
    """Warn about files or directories in dest_dir that are not in the managed set.

    Args:
        dest_dir: Destination directory to inspect.
        managed: Set of filenames/directory names that were installed.
        label: Human-readable label for log messages.
        is_dir: If True, check subdirectories; otherwise check files.
    """
    if not dest_dir.exists():
        return
    kind = "directory" if is_dir else "file"
    for item in sorted(dest_dir.iterdir()):
        if is_dir and not item.is_dir():
            continue
        if not is_dir and not item.is_file():
            continue
        if item.name not in managed:
            log("debug", f"Non-managed {kind} in {label}: {item.name}")


def _collect_content_srcs(
    agent: _Agent,
    subdir: str,
    shared_src: Path,
    overlay_srcs: list[Path],
    overlay_agent_srcs: list[Path],
) -> list[tuple[str, Path, bool]]:
    """Collect content sources in overlay-priority order, first-wins per dest name.

    Args:
        agent: Agent configuration.
        subdir: Content subdirectory name (e.g. 'rules' or 'workflows').
        shared_src: Base shared source directory.
        overlay_srcs: Overlay shared source directories in priority order (first wins).
        overlay_agent_srcs: Overlay agent-specific source directories in priority order.

    Returns:
        List of (dest_name, source_path, is_agent_specific) tuples. Agent-specific
        sources are copied verbatim; the rest are rendered.
    """
    collected: list[tuple[str, Path, bool]] = []
    seen: set[str] = set()

    def add(src: Path, name: str, *, agent_specific: bool) -> None:
        if name in seen:
            return
        if not _passes_gate(src, deferred=agent.name == "pi" and subdir == "rules"):
            log("debug", f"Skipping {name}: requires gate not satisfied.")
            return
        if not _targets_agent(src, agent.name):
            log("debug", f"Skipping {name}: excluded for {agent.name}.")
            return
        collected.append((name, src, agent_specific))
        seen.add(name)

    for overlay_src in overlay_srcs:
        if overlay_src.exists():
            for src in sorted(overlay_src.glob("*.md")):
                add(src, agent.dest_name(src, subdir), agent_specific=False)

    for src in sorted(shared_src.glob("*.md")):
        add(src, agent.dest_name(src, subdir), agent_specific=False)

    agent_src = agent.agent_src(subdir)
    if agent_src.exists():
        for src in sorted(agent_src.glob("*.md")):
            if not (shared_src / src.name).exists():
                add(src, src.name, agent_specific=True)

    for overlay_agent_src in overlay_agent_srcs:
        if overlay_agent_src.exists():
            for src in sorted(overlay_agent_src.glob("*.md")):
                add(src, agent.dest_name(src, subdir), agent_specific=False)

    return collected


def _install_content(
    agent: _Agent,
    subdir: str,
    shared_src: Path,
    overlay_srcs: list[Path],
    overlay_agent_srcs: list[Path],
    skip_set: Container[Path] = frozenset(),
    previous_manifest: "dict[str, AgentManifest] | None" = None,
    *,
    include_joined: bool = False,
) -> set[str]:
    """Install shared and agent-specific content for one agent and content type.

    Args:
        agent: Agent configuration.
        subdir: Content subdirectory name (e.g. 'rules' or 'workflows').
        shared_src: Base shared source directory.
        overlay_srcs: Overlay shared source directories in priority order (first wins).
        overlay_agent_srcs: Overlay agent-specific source directories in priority order.
        skip_set: Resolved source paths to leave untouched.
        previous_manifest: The manifest from the previous installation.
        include_joined: Install the rules the agent joins into one file as separate files too.

    Returns:
        Set of destination filenames that were installed.
    """
    previous_manifest = previous_manifest if previous_manifest is not None else {}
    dest_dir = agent.dest_dir(subdir)
    vars_path = agent.vars_path()
    target = agent.name

    log("debug", f"[{target}] Installing {subdir}...")
    dest_dir.mkdir(parents=True, exist_ok=True)

    collected = _collect_content_srcs(
        agent, subdir, shared_src, overlay_srcs, overlay_agent_srcs
    )
    managed: set[str] = set()
    for name, src, agent_specific in collected:
        if subdir == "rules" and agent.joins_rule(src) and not include_joined:
            continue
        if src.resolve() in skip_set:
            if _carry_forward(
                target,
                dest_dir / name,
                f"{subdir}/{name}",
                previous_manifest,
                quiet=isinstance(skip_set, _AllExcept),
            ):
                managed.add(name)
            continue
        if agent_specific:
            _install_linked(src, dest_dir / name, f"{subdir}/{name}", subdir)
        else:
            _install_rendered(
                src, dest_dir / name, vars_path, target, f"{subdir}/{name}", subdir
            )
        managed.add(name)

    return managed


def _resolve_skill_dirs(
    candidate_dirs: list[Path], gate: Callable[[Path], bool]
) -> list[tuple[str, Path]]:
    """Resolve the skill directories across candidate dirs, first-occurrence wins, keeping those ``gate`` accepts."""
    return _resolve_priority_sources(
        candidate_dirs,
        lambda d: [p for p in sorted(d.iterdir()) if p.is_dir()],
        lambda p: p.name,
        gate,
    )


def _resolve_priority_sources(
    candidate_dirs: list[Path],
    list_children: Callable[[Path], list[Path]],
    dest_name: Callable[[Path], str],
    gate: Callable[[Path], bool] | None = None,
) -> list[tuple[str, Path]]:
    """Resolve name collisions across candidate dirs, first-occurrence wins.

    Args:
        candidate_dirs: Source directories in priority order (first wins).
        list_children: Returns the candidate source paths within a dir.
        dest_name: Maps a source path to its destination name.
        gate: Optional predicate; a source returning False is skipped.

    Returns:
        (dest_name, source_path) tuples, deduped first-wins, in encounter order.
    """
    resolved: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for directory in candidate_dirs:
        if not directory.exists():
            continue
        for src in list_children(directory):
            name = dest_name(src)
            if name in seen:
                continue
            if gate is not None and not gate(src):
                continue
            resolved.append((name, src))
            seen.add(name)
    return resolved


def _agent_sources(
    candidate_dirs: list[Path], plugin_agents: Sequence[Path] = ()
) -> list[tuple[str, Path, str]]:
    """Resolve agent sources by filename, merging the same-named file of each directory.

    Args:
        candidate_dirs: Source agent directories in priority order (first wins).
        plugin_agents: Plugin agent files in config order, after every
            candidate. A plugin agent is never merged into a candidate's.

    Returns:
        ``(filename, first-wins source path, merged source text)`` per agent.
    """
    sources = [
        (
            name,
            src,
            reduce(
                merge_agent_text,
                (
                    _read_text(candidate / name)
                    for candidate in reversed(candidate_dirs)
                    if (candidate / name).is_file()
                ),
            ),
        )
        for name, src in _resolve_priority_sources(
            candidate_dirs, lambda d: sorted(d.glob("*.md")), lambda p: p.name
        )
    ]
    seen = {name for name, _, _ in sources}
    for src in plugin_agents:
        if src.name not in seen:
            seen.add(src.name)
            sources.append((src.name, src, _read_text(src)))
    return sources


def _install_symlink(
    source: Path, dest: Path, label: str, managed: set[str]
) -> str | None:
    """Install ``source`` as a symlink at ``dest``, replacing any existing entry.

    Idempotent: an already-correct symlink is left untouched. A pre-existing
    regular file/dir at ``dest`` is replaced. Records ``dest.name`` in ``managed``.

    Args:
        source: Source path the symlink should point to.
        dest: Destination symlink path.
        label: Human-readable artifact label used in log messages.
        managed: Set to accumulate the installed destination name into.

    Returns:
        The action taken, or None when the symlink was already correct or failed.
    """
    name = dest.name
    try:
        if dest.is_symlink() and dest.resolve() == source.resolve():
            log("debug", f"{label} '{name}' is up to date. Skipping.")
            managed.add(name)
            return None
        already_existed = dest.exists() or dest.is_symlink()
        if already_existed:
            if dest.is_symlink() or dest.is_file():
                dest.unlink()
            else:
                shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.symlink_to(source)
        managed.add(name)
        action = "Updated" if already_existed else "Installed"
        log("debug", f"{action} {label}: {name}")
        return action
    except Exception as e:
        log("error", f"Failed to install {label} '{name}': {e}")
    return None


def _apply_frontmatter_overrides(content: str, overrides: dict[str, str]) -> str:
    """Rewrite matching frontmatter keys with override values, preserving the rest.

    Replaces each key present in both ``content``'s frontmatter and ``overrides``;
    appends any override key absent from the frontmatter. All other frontmatter
    lines and the body are carried verbatim. Synthesizes a frontmatter block if
    ``content`` has none.

    Args:
        content: Source ``SKILL.md`` content.
        overrides: Frontmatter key/value overrides, values already stringified.

    Returns:
        Content with the overrides applied.
    """
    split = split_frontmatter(content)
    frontmatter_lines, body = split if split is not None else ([], content)

    remaining = dict(overrides)
    lines = []
    for line in frontmatter_lines:
        key = line.partition(": ")[0].strip()
        if key in remaining:
            lines.append(f"{key}: {remaining.pop(key)}")
        else:
            lines.append(line)
    for key, value in remaining.items():
        lines.append(f"{key}: {value}")

    return "---\n" + "\n".join(lines) + "\n---\n" + body


def _link_layered_dir(
    layers: Sequence[Path],
    dest: Path,
    label: str,
    reserved: Sequence[str] = (),
    render_part: Callable[[str], str] | None = None,
) -> bool:
    """Symlink the entries of the layers into ``dest``, merging directories held by several.

    A later layer overrides an earlier one at the same relative path. Entries of
    ``dest`` that no layer holds are pruned, except ``reserved`` ones.

    Args:
        layers: Source directories, lowest priority first.
        dest: Destination directory.
        label: Human-readable label for log messages.
        reserved: Entry names to leave alone in ``dest``.
        render_part: Renders each ``*.md`` file, at any depth, into ``dest``
            instead of symlinking it.

    Returns:
        Whether any entry was added, replaced or pruned.
    """
    changed = False
    names = {
        e.name
        for layer in layers
        for e in layer.iterdir()
        if e.name != "__pycache__" and e.suffix != ".pyc"
    } - set(reserved)
    for name in names:
        entries = [layer / name for layer in layers if (layer / name).exists()]
        directories = list(takewhile(Path.is_dir, reversed(entries)))[::-1]
        if render_part and entries[-1].suffix == ".md" and entries[-1].is_file():
            rendered = render_part(_read_text(entries[-1]))
            target = dest / name
            if target.is_symlink():
                target.unlink()
            elif target.is_dir():
                shutil.rmtree(target)
            if not target.exists() or _read_text(target) != rendered:
                _write_text(target, rendered)
                changed = True
            continue
        if len(directories) < 2 and not (render_part and entries[-1].is_dir()):
            action = _install_symlink(
                entries[-1], dest / name, f"{label} sibling", set()
            )
            changed = changed or action is not None
            continue
        if (dest / name).is_symlink() or (dest / name).is_file():
            (dest / name).unlink()
        (dest / name).mkdir(exist_ok=True)
        changed = (
            _link_layered_dir(directories, dest / name, label, render_part=render_part)
            or changed
        )
    for existing in dest.iterdir():
        if existing.name in names or existing.name in reserved:
            continue
        if existing.is_symlink() or existing.is_file():
            existing.unlink()
        else:
            shutil.rmtree(existing)
        changed = True
    return changed


def _skill_layers(
    candidate_dirs: Sequence[Path], name: str, gate: Callable[[Path], bool]
) -> list[Path]:
    """List the directories that make up one skill, lowest priority first.

    Args:
        candidate_dirs: Skill parent directories in priority order (first wins).
        name: Skill directory name.
        gate: Predicate a layer holding a ``SKILL.md`` must satisfy.
    """
    return [
        layer
        for candidate in reversed(candidate_dirs)
        if (layer := candidate / name).is_dir()
        and (not (layer / "SKILL.md").is_file() or gate(layer))
    ]


def _skill_part_files(layers: Sequence[Path]) -> list[Path]:
    """List the part files a skill installs, a later layer overriding an earlier one.

    Args:
        layers: Skill's source directories, lowest priority first.
    """
    return list(
        {
            part.relative_to(layer): part
            for layer in layers
            for part in sorted(layer.rglob("*.md"))
            if part.relative_to(layer).as_posix() != "SKILL.md" and part.is_file()
        }.values()
    )


def _materialize_skill_dir(
    layers: Sequence[Path],
    dest: Path,
    content: str,
    label: str,
    managed: set[str],
    render_part: Callable[[str], str] | None = None,
) -> None:
    """Materialize a skill as a real directory with a rewritten ``SKILL.md``.

    ``dest`` becomes a real directory (converted from a symlink/file if needed)
    containing ``content`` as its ``SKILL.md`` plus every other top-level entry
    of ``layers`` symlinked in, so siblings keep tracking upstream. A later
    layer overrides an earlier one at the same relative path. Any entry in
    ``dest`` no longer present is pruned, since manifest cleanup never inspects
    a skill directory's contents.

    Args:
        layers: Skill's source directories, lowest priority first.
        dest: Destination skill directory.
        content: Content to write as ``dest``'s ``SKILL.md``.
        label: Human-readable label for log/error messages.
        managed: Set to accumulate the installed destination name into.
        render_part: Renders each ``*.md`` part, at any depth, instead of symlinking it.
    """
    name = dest.name
    try:
        if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
            dest.unlink()
        dest.mkdir(parents=True, exist_ok=True)

        is_new = not (dest / "SKILL.md").exists()
        _write_if_changed(
            dest / "SKILL.md", content, f"{label} '{name}' SKILL.md", "skills"
        )

        if (
            _link_layered_dir(layers, dest, label, ["SKILL.md"], render_part)
            and not is_new
        ):
            _record_change("Updated", "skills", name)

        managed.add(name)
    except Exception as e:
        log("error", f"Failed to materialize {label} '{name}': {e}")


def _materialize_override_skill(
    source: Path, dest: Path, overrides: dict[str, str], managed: set[str]
) -> None:
    """Install a plugin skill as a real directory with a patched ``SKILL.md``.

    Args:
        source: Plugin skill's checkout directory.
        dest: Destination skill directory.
        overrides: Frontmatter key/value overrides, values already stringified.
        managed: Set to accumulate the installed destination name into.
    """
    patched = _apply_frontmatter_overrides(_read_text(source / "SKILL.md"), overrides)
    _materialize_skill_dir([source], dest, patched, "plugin skill", managed)


def _builtin_skill_vars(vars_path: Path) -> dict[str, str]:
    """Load a target agent's variables JSON for built-in skill substitution.

    Args:
        vars_path: Variables JSON path.

    Returns:
        Parsed variables mapping, empty if the file is missing.
    """
    if not vars_path.exists():
        return {}
    return load_vars(vars_path)


def _materialize_builtin_skill(
    source: Path,
    dest: Path,
    vars_path: Path,
    managed: set[str],
    agent_name: str = "",
    skip_set: Container[Path] = frozenset(),
    previous_manifest: "dict[str, AgentManifest] | None" = None,
    layers: Sequence[Path] = (),
) -> None:
    """Install a built-in/overlay skill as a real directory with variables substituted.

    Only ``substitute_variables`` is applied to ``SKILL.md`` - never
    ``render_template``, which returns body only and would strip the
    frontmatter a skill needs to register.

    Args:
        source: Skill's source directory.
        dest: Destination skill directory.
        vars_path: Variables JSON path for the target agent.
        managed: Set to accumulate the installed destination name into.
        agent_name: Target agent name, used for the size-guard skip decision.
        skip_set: Resolved source paths to leave untouched.
        previous_manifest: The manifest from the previous installation.
        layers: Skill directories to merge, lowest priority first.
    """
    previous_manifest = previous_manifest if previous_manifest is not None else {}
    skill_md = source / "SKILL.md"
    if skill_md.resolve() in skip_set or (
        not isinstance(skip_set, _AllExcept)
        and any(
            part.resolve() in skip_set for part in _skill_part_files(layers or [source])
        )
    ):
        if _carry_forward(
            agent_name,
            dest,
            f"skill {dest.name}",
            previous_manifest,
            quiet=isinstance(skip_set, _AllExcept),
        ):
            managed.add(dest.name)
        return
    raw = _read_text(skill_md)
    variables = {**_builtin_skill_vars(vars_path), "SKILL_DIR": str(dest.absolute())}
    try:
        substituted = strip_gating_keys(
            substitute_variables(raw, variables),
            _GATING_FRONTMATTER_KEYS,
        )
    except TemplateError as e:
        log("error", f"Failed to render skill '{source.name}': {e}")
        return
    _materialize_skill_dir(
        layers or [source],
        dest,
        substituted,
        "skill",
        managed,
        lambda part: render_skill_part(part, variables),
    )


def _install_skills(
    candidate_dirs: list[Path],
    skills_parent: Path,
    agent_name: str,
    vars_path: Path,
    skip_set: Container[Path] = frozenset(),
    previous_manifest: "dict[str, AgentManifest] | None" = None,
) -> set[str]:
    """Install skills as materialized directories, overlay files merging into base.

    Args:
        candidate_dirs: Source skills directories in priority order (first wins).
        skills_parent: Parent directory whose ``skills`` subdir receives the
            materialized skill directories.
        agent_name: Target agent name, used to apply the requires-gate and
            ``targets``/``exclude_targets`` checks.
        vars_path: Variables JSON path for the target agent.
        skip_set: Resolved source paths to leave untouched.
        previous_manifest: The manifest from the previous installation.

    Returns:
        Set of installed skill names.
    """
    dest_root = skills_parent / "skills"

    def gate(skill_path: Path) -> bool:
        skill_md = skill_path / "SKILL.md"
        if not skill_md.is_file():
            return False
        if not _passes_gate(skill_md, target=agent_name):
            log(
                "debug",
                f"Skipping skill '{skill_path.name}': requires gate not satisfied.",
            )
            return False
        if not _targets_agent(skill_md, agent_name):
            log(
                "debug",
                f"Skipping skill '{skill_path.name}': excluded for {agent_name}.",
            )
            return False
        return True

    log("debug", "[shared] Installing skills...")
    managed: set[str] = set()
    resolved = _resolve_skill_dirs(candidate_dirs, gate)
    for name, src in resolved:
        layers = _skill_layers(candidate_dirs, name, gate)
        _materialize_builtin_skill(
            src,
            dest_root / name,
            vars_path,
            managed,
            agent_name,
            skip_set,
            previous_manifest,
            layers,
        )
    return managed


def _install_plugin_skills(
    skill_pairs: list[tuple[str, Path, dict[str, str]]],
    skills_parent: Path,
    agent_name: str,
    already_managed: set[str],
) -> set[str]:
    """Install plugin-source skills as symlinks, lowest priority.

    Plugin skills never overwrite a built-in/overlay skill of the same name, and
    a duplicate name across plugins resolves in config order (first wins). A
    skill with a non-empty override map is materialized as a real directory
    with a patched ``SKILL.md``; one with no overrides is installed as a plain
    symlink, unchanged from today's behavior.

    Args:
        skill_pairs: ``(name, source_dir, overrides)`` triples from plugin
            discovery, in config order.
        skills_parent: Parent directory whose ``skills`` subdir receives symlinks.
        agent_name: Target agent name, for the requires-gate and
            ``targets``/``exclude_targets`` checks.
        already_managed: Skill names already installed this run (built-in or
            overlay); a plugin skill colliding with one is skipped.

    Returns:
        Set of installed plugin skill names.
    """
    dest_root = skills_parent / "skills"
    managed: set[str] = set()
    seen: set[str] = set()
    for name, src_dir, overrides in skill_pairs:
        if name in already_managed:
            log("warn", f"Plugin skill '{name}' shadowed by existing skill, skipping")
            continue
        if name in seen:
            log("warn", f"Duplicate plugin skill '{name}' skipped (config order wins)")
            continue
        seen.add(name)
        skill_md = src_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        try:
            _declared_condition(
                _frontmatter_values(_read_text(skill_md), str(skill_md)),
                str(skill_md),
            )
        except ValueError as e:
            log("warn", f"Skipping plugin skill '{name}': {e}")
            continue
        if not _passes_gate(skill_md, target=agent_name):
            log(
                "debug", f"Skipping plugin skill '{name}': requires gate not satisfied."
            )
            continue
        if not _targets_agent(skill_md, agent_name):
            log("debug", f"Skipping plugin skill '{name}': excluded for {agent_name}.")
            continue
        if overrides:
            _materialize_override_skill(src_dir, dest_root / name, overrides, managed)
        else:
            action = _install_symlink(
                src_dir, dest_root / name, "plugin skill", managed
            )
            if action:
                _record_change(action, "skills", name)
    return managed


_LONG_CONTEXT_SUFFIX = "[1m]"
_PI_LIST_MODELS_TIMEOUT_SECONDS = 30


def _resolve_variant_model(alias: str, catalogue: dict[str, str]) -> str:
    """Resolve a tier alias to the newest model of that family the install can run.

    Picks the highest version within the alias's family and prefers that version's
    long-context entry, never trading a newer model for an older long-context one.

    Args:
        alias: Tier alias from a variant token (e.g. ``haiku``).
        catalogue: Mapping from :func:`llm_prompts.claude_models.catalogue`.

    Returns:
        Resolved model value, or the alias unchanged when nothing matches.
    """
    pattern = re.compile(
        rf"claude-{re.escape(alias)}-(\d+(?:-\d+)*)"
        rf"({re.escape(_LONG_CONTEXT_SUFFIX)})?"
    )
    return _newest_variant_model(pattern, catalogue) or alias


def _newest_variant_model(
    pattern: re.Pattern[str], catalogue: dict[str, str]
) -> str | None:
    """Pick the catalogue value whose name matches ``pattern`` with the highest version.

    Args:
        pattern: Regex whose first group is the version and optional second group
            marks the preferred long-context entry.
        catalogue: Mapping of model name to the value to request.

    Returns:
        The newest matching value, or None when nothing matches.
    """
    best: tuple[tuple[int, ...], bool] | None = None
    resolved: str | None = None
    for name, value in catalogue.items():
        match = pattern.fullmatch(name)
        if match is None:
            continue
        rank = (
            tuple(int(part) for part in re.findall(r"\d+", match.group(1))),
            (match.lastindex or 0) > 1,
        )
        if best is None or rank > best:
            best, resolved = rank, value
    return resolved


def _pi_model_catalogue() -> dict[str, str]:
    """Map every ``provider/model`` pi lists to itself, empty when pi is unavailable.

    Returns:
        Mapping of ``provider/model`` to the value to request.
    """
    pi = shutil.which("pi")
    if pi is None:
        return {}
    try:
        listing = subprocess.run(
            [pi, "--offline", "--list-models"],
            env=_pi_env(),
            capture_output=True,
            text=True,
            timeout=_PI_LIST_MODELS_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return {}
    if listing.returncode:
        return {}
    columns = (line.split() for line in listing.stdout.splitlines()[1:])
    return {f"{c[0]}/{c[1]}": f"{c[0]}/{c[1]}" for c in columns if len(c) > 1}


def _resolve_pi_variant_model(
    tier: str, models: dict[str, str], catalogue: Callable[[], dict[str, str]]
) -> str:
    """Resolve a pi tier to its mapped model, picking the newest for a ``*`` selector.

    Args:
        tier: Tier alias from a variant token.
        models: Tier-to-model map; a value holding ``*`` selects the newest listed
            model with ``*`` standing for the version.
        catalogue: Returns :func:`_pi_model_catalogue`, called only for a selector.

    Returns:
        The newest match, else the mapped value, else the tier unchanged.
    """
    mapped = models.get(tier, tier)
    if "*" not in mapped:
        return mapped
    pattern = re.compile(re.escape(mapped).replace(r"\*", r"(\d+(?:\.\d+)*)"))
    return _newest_variant_model(pattern, catalogue()) or mapped


_THINKING_OFF_VARIANT_MODELS = {"pi": frozenset({"haiku"})}
_PI_SWITCHED_ROLES = frozenset({"worker", "surveyor", "reasoner", "reviewer"})


def _apply_variant_frontmatter(
    content: str,
    stem: str,
    model: str = "",
    effort: str = "",
    model_value: str = "",
    effort_value: str = "",
    note: str = "",
    main: str = "",
) -> str:
    """Rewrite a template's frontmatter for one generated model/effort variant.

    Overrides ``name`` to the variant's own name, appends a ``[model, effort
    effort]`` suffix (``[model, thinking off]`` when ``effort_value`` is ``off``)
    to ``description``, and adds ``model``/``effort`` keys.
    A ``note`` replaces the suffix, keeps the bare ``stem`` name and sets no
    ``model`` or ``effort``. A ``main`` replaces the description with a pointer
    to that variant, so only one variant of a role carries the full text.
    All other frontmatter keys and the body are carried verbatim. A block-scalar
    (``>-``, ``|-``, etc.) description gets the suffix as a trailing continuation
    line, folded into the value by the YAML parser, rather than appended onto
    the indicator line itself where it would break the block-scalar syntax.

    Args:
        content: Template content, already stripped of gating keys.
        stem: Template filename stem (e.g. ``worker``).
        model: Tier alias for this variant, used in its name and description.
        effort: Effort level for this variant.
        model_value: Value to emit as the ``model`` key.
        effort_value: Value to emit as the ``effort`` key; defaults to ``effort``.
        note: Description suffix of a role spawned by name instead.
        main: Name of the variant that carries the role's full description.

    Returns:
        Content with the variant's frontmatter applied.
    """
    split = split_frontmatter(content)
    if split is None:
        return content
    frontmatter_lines, body = split
    suffix = note or (
        f"[{model}, thinking off]"
        if effort_value == "off"
        else f"[{model}, {effort} effort]"
    )
    lines = []
    in_description_block = False
    description_indent = "  "

    def close_description_block() -> None:
        nonlocal in_description_block
        if in_description_block:
            lines.append(f"{description_indent}{suffix}")
            in_description_block = False

    skip_description_block = False
    for line in frontmatter_lines:
        if skip_description_block and (not line.strip() or line[:1] in (" ", "\t")):
            continue
        skip_description_block = False
        if in_description_block and (not line.strip() or line[:1] in (" ", "\t")):
            lines.append(line)
            if line.strip():
                description_indent = line[: len(line) - len(line.lstrip())]
            continue
        close_description_block()

        key = line.partition(": ")[0].strip()
        if key == "name":
            lines.append(f"name: {stem if note else f'{stem}-{model}-{effort}'}")
        elif key == "description" and main:
            lines.append(f"description: Same role as {main}. {suffix}")
            skip_description_block = True
        elif key == "description":
            value = line.partition(": ")[2].strip()
            if re.fullmatch(r"[>|][+-]?", value):
                lines.append(line)
                in_description_block = True
            else:
                lines.append(f"{line} {suffix}")
        else:
            lines.append(line)
    close_description_block()

    if not note:
        lines.append(f"model: {model_value}")
        lines.append(f"effort: {effort_value or effort}")
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def _frontmatter_tokens(frontmatter: dict[str, str], key: str) -> list[str]:
    """Split a flat, comma-separated frontmatter value into stripped tokens.

    Args:
        frontmatter: Parsed frontmatter key/value pairs.
        key: Frontmatter key to read.

    Returns:
        Non-empty tokens, or an empty list when the key is absent.
    """
    return [t.strip() for t in frontmatter.get(key, "").split(",") if t.strip()]


def _append_frontmatter_tokens(content: str, additions: dict[str, list[str]]) -> str:
    """Append tokens to comma-list frontmatter keys, skipping those already there.

    Args:
        content: Agent source content.
        additions: Tokens to append for each frontmatter key; a missing key is
            created.

    Returns:
        Content with the tokens appended.
    """
    if not additions:
        return content
    frontmatter = parse_frontmatter(content)[1]
    merged: dict[str, str] = {}
    for key, tokens in additions.items():
        value = frontmatter.get(key, "")
        existing = [t.strip(" '\"") for t in value.strip("[]").split(",")]
        joined = ", ".join(dict.fromkeys([*filter(None, existing), *tokens]))
        merged[key] = f"[{joined}]" if value.startswith("[") else joined
    return _apply_frontmatter_overrides(content, merged)


class _VariantSpec(NamedTuple):
    """One model/effort variant a template generates."""

    model: str
    effort: str
    model_value: str
    effort_value: str


def _variant_specs(
    content: str,
    src_name: str,
    resolve_model: Callable[[str], str] | None,
    target: str,
) -> list[_VariantSpec]:
    """List the variants a rendered template generates for a target.

    Parses the flat, comma-separated ``generate_variants`` frontmatter key
    (each token a ``<model>-<effort>`` pair), except that a thinking-off model
    keeps only its first token. Malformed tokens are logged and skipped.
    The target's ``<target>_extra_variants`` tokens are added too, but only
    those whose model alias ``resolve_model`` maps to something else.

    Args:
        content: Template content after variable substitution.
        src_name: Template filename, for log messages.
        resolve_model: Maps a variant's tier alias to its ``model`` value;
            defaults to the Claude Code model catalogue.
        target: Target agent name whose ``<target>_extra_variants`` apply.

    Returns:
        The variants, in declaration order.
    """
    _, frontmatter = parse_frontmatter(content)
    tokens = _frontmatter_tokens(frontmatter, "generate_variants")
    extra_tokens = (
        _frontmatter_tokens(frontmatter, _override_key(target, "extra_variants"))
        if target
        else []
    )
    if resolve_model is None:
        resolve_model = partial(_resolve_variant_model, catalogue=catalogue())
    specs: list[_VariantSpec] = []
    thinking_off_models = _THINKING_OFF_VARIANT_MODELS.get(target, frozenset())
    seen_thinking_off: set[str] = set()
    for token in [*tokens, *extra_tokens]:
        parts = token.split("-")
        if len(parts) != 2:
            log("warn", f"Skipping malformed variant token '{token}' in {src_name}")
            continue
        model, effort = parts
        resolved_model = resolve_model(model)
        if token in extra_tokens and resolved_model == model:
            continue
        if model in thinking_off_models:
            if model in seen_thinking_off:
                continue
            seen_thinking_off.add(model)
        specs.append(
            _VariantSpec(
                model,
                effort,
                resolved_model,
                "off" if model in thinking_off_models else "",
            )
        )
    return specs


def _expand_agent_variants(
    src_path: Path,
    resolve_model: Callable[[str], str] | None = None,
    variables: dict[str, str] | None = None,
    target: str = "",
    additions: dict[str, list[str]] | None = None,
    source: str | None = None,
) -> list[tuple[str, str]]:
    """Expand a ``generate_variants`` template source into generated variant files.

    Produces one generated file per variant from :func:`_variant_specs`. For
    pi, a worker, surveyor, reasoner or reviewer yields one definition without a
    model or effort, whose description lists the variants to spawn by name.

    Args:
        src_path: Template source file path.
        resolve_model: Maps a variant's tier alias to its ``model`` value;
            defaults to the Claude Code model catalogue.
        variables: Variables the source is rendered with before its
            frontmatter is parsed.
        target: Target agent name whose ``<target>_extra_variants`` apply.
        additions: Frontmatter tokens appended to the source before it is parsed.
        source: The source text, where it is not the content of ``src_path``.

    Returns:
        List of ``(generated_filename, generated_content)`` pairs.

    Raises:
        TemplateError: If the source is not a valid template.
    """
    content = _append_frontmatter_tokens(
        substitute_variables(source or _read_text(src_path), variables or {}),
        additions or {},
    )
    stripped = strip_gating_keys(content, _GATING_FRONTMATTER_KEYS)
    stem = src_path.stem
    specs = _variant_specs(content, src_path.name, resolve_model, target)
    if target == "pi" and stem in _PI_SWITCHED_ROLES:
        efforts: dict[str, list[str]] = {}
        for spec in specs:
            efforts.setdefault(spec.model, []).append(
                f"{spec.effort} (thinking off)" if spec.effort_value else spec.effort
            )
        listed = ", ".join(f"{model} {'/'.join(e)}" for model, e in efforts.items())
        note = f"[spawn as {stem}@<model>:<effort> - {listed}]"
        return [(f"{stem}.md", _apply_variant_frontmatter(stripped, stem, note=note))]
    return [
        (
            f"{stem}-{spec.model}-{spec.effort}.md",
            _apply_variant_frontmatter(
                stripped,
                stem,
                spec.model,
                spec.effort,
                spec.model_value,
                spec.effort_value,
                main=f"{stem}-{specs[0].model}-{specs[0].effort}" if i else "",
            ),
        )
        for i, spec in enumerate(specs)
    ]


_ROLE_VARIANTS_FILE = "agent-role-variants.json"


def _pi_role_variants(
    candidate_dirs: list[Path], dialect: "_AgentDialect", variables: dict[str, str]
) -> dict[str, dict[str, dict[str, Any]]]:
    """Map each switched pi role's models to their model value and thinking per effort.

    Args:
        candidate_dirs: Source agent directories in priority order (first wins).
        dialect: The pi subagent definition dialect.
        variables: Variables the sources are rendered with.

    Returns:
        ``role -> model alias -> {"model": value, "efforts": {effort: thinking}}``.
    """
    table: dict[str, dict[str, dict[str, Any]]] = {}
    for _, src, source in _agent_sources(candidate_dirs):
        if src.stem not in _PI_SWITCHED_ROLES:
            continue
        try:
            content = _append_frontmatter_tokens(
                substitute_variables(source, variables),
                dialect.additions.get(src.stem, {}),
            )
        except TemplateError:
            continue
        models = table.setdefault(src.stem, {})
        for spec in _variant_specs(content, src.name, dialect.resolve_model, "pi"):
            entry = models.setdefault(
                spec.model, {"model": spec.model_value, "efforts": {}}
            )
            entry["efforts"][spec.effort] = spec.effort_value or spec.effort
    return table


@dataclass(frozen=True)
class _RuleSources:
    """Rule sources an agent can pull in through ``rules``."""

    sources: dict[str, tuple[Path, bool]]
    vars_path: Path
    agent_name: str

    @classmethod
    def collect(
        cls,
        agent: _Agent,
        overlay_dirs: Sequence[Path],
        skip_set: Container[Path] = frozenset(),
    ) -> "_RuleSources":
        """Collect rule sources by installed filename stem, in install priority order.

        Args:
            agent: The agent configuration the rules are rendered for.
            overlay_dirs: Overlay prompts directories in priority order.
            skip_set: Resolved source paths left untouched by the install; excluded.

        Returns:
            Rule sources mapping each stem to ``(source_path, is_agent_specific)``.
        """
        collected = _collect_content_srcs(
            agent,
            "rules",
            agent.root_dir / "shared" / "rules",
            [d / "shared" / "rules" for d in overlay_dirs],
            [d / agent.name / "rules" for d in overlay_dirs],
        )
        return cls(
            {
                Path(name).stem: (src, specific)
                for name, src, specific in collected
                if src.resolve() not in skip_set
            },
            agent.vars_path(),
            agent.name,
        )

    def body(self, name: str) -> str | None:
        """Render a rule as installed, without its frontmatter.

        Args:
            name: Rule filename stem.

        Returns:
            The rule body, or ``None`` when rendering fails.
        """
        src, agent_specific = self.sources[name]
        try:
            content = (
                _linked_content(src)
                if agent_specific
                else _rendered_content(src, self.vars_path, self.agent_name)
            )
        except Exception as e:
            log("error", f"Failed to render included rule '{name}': {e}")
            return None
        split = split_frontmatter(content)
        return (split[1] if split else content).strip("\n")


def _omit_claude_md_for_rules(content: str) -> str:
    """Set ``omitClaudeMd: true`` on agent content that does not set it.

    Args:
        content: Agent content whose source names its rules with ``rules``.

    Returns:
        ``content`` with ``omitClaudeMd: true`` unless already present.
    """
    if "omitClaudeMd" in parse_frontmatter(content)[1]:
        return content
    return content.replace("---\n", "---\nomitClaudeMd: true\n", 1)


def _append_included_rules(
    content: str, src: Path, rules: "_RuleSources | None", source: str
) -> str:
    """Append the rules named by an agent source's ``rules`` key.

    A source with a ``rules`` key also gets ``omitClaudeMd: true`` unless it
    already sets ``omitClaudeMd``.

    Args:
        content: The agent content to install.
        src: Agent source path, whose frontmatter names the rules.
        rules: Available rule sources, or ``None`` when none are collected.
        source: The agent source text.

    Returns:
        ``content`` with ``omitClaudeMd: true`` set unless already present,
        followed by each included rule body.
    """
    _, frontmatter = parse_frontmatter(source)
    if "rules" not in frontmatter:
        return content
    content = _omit_claude_md_for_rules(content)
    if rules is None:
        return content
    bodies: list[str] = []
    for token in _frontmatter_tokens(frontmatter, "rules"):
        if token not in rules.sources:
            log("warn", f"Skipping unknown included rule '{token}' in {src.name}")
        elif (body := rules.body(token)) is not None:
            bodies.append(body)
    if not bodies:
        return content
    return content.rstrip("\n") + "\n\n" + "\n\n".join(bodies) + "\n"


@dataclass(frozen=True)
class _PiRuleBundle:
    """Pi rules rendered once, each with the roles it is selected for.

    Attributes:
        texts: Rendered rule text by installed filename.
        roles: Roles each rule is selected for, by installed filename.
        held_back: Skipped rules that have no cached text and selectors.
        failures: ``(source, message)`` for each rule that failed to render.
        selector_errors: ``(source, message)`` for each rule with invalid
            ``roles``.
    """

    texts: dict[str, str]
    roles: dict[str, frozenset[str]]
    held_back: tuple[str, ...] = ()
    failures: tuple[tuple[Path, str], ...] = ()
    selector_errors: tuple[tuple[Path, str], ...] = ()

    @classmethod
    def build(
        cls,
        agent: _Agent,
        overlay_dirs: Sequence[Path],
        skip_set: Container[Path] = frozenset(),
        previous_manifest: "dict[str, AgentManifest] | None" = None,
        vars_path: Path | None = None,
    ) -> "_PiRuleBundle":
        """Render every rule pi installs, once, with its role selectors.

        Skipped rules take their cached text and selectors together.

        Args:
            agent: The pi agent configuration.
            overlay_dirs: Overlay prompts directories in priority order.
            skip_set: Resolved source paths left untouched by the install.
            previous_manifest: The manifest from the previous installation.
            vars_path: Variables JSON path, instead of the agent's own.

        Returns:
            The bundle.
        """
        from .manifest import read_rendered_rule

        vars_path = vars_path or agent.vars_path()
        cached_roles = (
            (previous_manifest or {}).get(agent.name, {}).get("pi_rule_roles", {})
        )
        texts: dict[str, str] = {}
        roles: dict[str, frozenset[str]] = {}
        held_back: list[str] = []
        failures: list[tuple[Path, str]] = []
        selector_errors: list[tuple[Path, str]] = []
        for name, src, agent_specific in _collect_content_srcs(
            agent,
            "rules",
            agent.root_dir / "shared" / "rules",
            [d / "shared" / "rules" for d in overlay_dirs],
            [d / agent.name / "rules" for d in overlay_dirs],
        ):
            if src.resolve() in skip_set:
                cached = read_rendered_rule(agent.name, name)
                if cached is not None and name in cached_roles:
                    texts[name], roles[name] = cached, frozenset(cached_roles[name])
                    continue
                if not isinstance(skip_set, _AllExcept):
                    held_back.append(name)
                    continue
            try:
                if agent_specific:
                    texts[name] = _linked_content(src)
                    declared = _read_text(src)
                else:
                    texts[name] = _rendered_content(src, vars_path, agent.name)
                    declared = substitute_template(str(src), str(vars_path))
            except Exception as e:
                failures.append((src, f"Failed to render rules/{name}: {e}"))
                continue
            try:
                roles[name] = _parse_roles(declared, f"rules/{name}")
            except ValueError as e:
                selector_errors.append((src, str(e)))
                del texts[name]
        return cls(
            texts, roles, tuple(held_back), tuple(failures), tuple(selector_errors)
        )

    def lead_names(self) -> list[str]:
        """List the rules in the global ``AGENTS.md``: the core and lead rules
        without ``paths``.

        Returns:
            Installed filenames, sorted.
        """
        return sorted(
            name
            for name in self.texts
            if self.roles[name] & {"core", "lead"} and not self._paths(name)
        )

    def _paths(self, name: str) -> list[str]:
        return sorted(r for r in self.roles[name] if r.startswith(_PATHS_PREFIX))

    def conditional_names(self) -> dict[str, list[str]]:
        """List the rules loaded only when a condition holds, by condition.

        Returns:
            Installed filenames, sorted, for each ``load_when`` condition and
            for each ``paths:<glob>`` of a core or lead rule, and under
            ``audience:main`` the ``load_when`` rules kept out of delegates.
        """
        conditional: dict[str, list[str]] = {}
        for name in sorted(self.roles):
            roles = self.roles[name]
            keys = [
                r.removeprefix(_LOAD_WHEN_PREFIX)
                for r in roles
                if r.startswith(_LOAD_WHEN_PREFIX)
            ]
            if keys and _MAIN_AUDIENCE in roles:
                keys.append(_MAIN_ONLY_KEY)
            if roles & {"core", "lead"}:
                keys += self._paths(name)
            for key in sorted(keys):
                conditional.setdefault(key, []).append(name)
        return conditional

    def lead_text(
        self, *, delegate: bool = False, reader: bool = False, writer: bool = False
    ) -> str:
        """Return the global ``AGENTS.md`` text: the core and lead rules.

        Args:
            delegate: Leave out the ``audience: main`` rules, for
                ``AGENTS.delegate.md``.
            reader: Also leave out the ``audience: writer`` rules, for
                ``AGENTS.reader.md``.
            writer: Keep only the ``audience: writer`` rules, for
                ``AGENTS.writer.md``.

        Returns:
            The selected rules joined in installed-filename order.
        """
        left_out = {
            *([_MAIN_AUDIENCE] if delegate or reader else []),
            *([_WRITER_AUDIENCE] if reader else []),
        }
        return normalize_whitespace(
            "\n\n".join(
                self.texts[name]
                for name in self.lead_names()
                if not self.roles[name] & left_out
                and (not writer or _WRITER_AUDIENCE in self.roles[name])
            )
        )

    def select(self, frontmatter: dict[str, str]) -> list[str]:
        """Choose the rules an agent definition references.

        Args:
            frontmatter: The agent source's parsed frontmatter.

        Returns:
            Installed filenames, sorted, each once. A source with ``rules``
            gets those rules, one with ``omitClaudeMd`` gets none, a known
            role gets the core rules and its own, any other gets every rule
            except ``load_when`` rules.
        """
        unconditional = {
            name
            for name in self.texts
            if not any(r.startswith(_LOAD_WHEN_PREFIX) for r in self.roles[name])
        }
        if "rules" in frontmatter:
            names = {
                f"{token}.md" for token in _frontmatter_tokens(frontmatter, "rules")
            }
            return sorted(names & unconditional)
        if frontmatter.get("omitClaudeMd") == "true":
            return []
        role = frontmatter.get("name", "")
        if role not in _AGENT_ROLES:
            return sorted(unconditional)
        return sorted(name for name, r in self.roles.items() if r & {"core", role})


def _reference_rules(
    content: str, src_frontmatter: dict[str, str], bundle: _PiRuleBundle
) -> str:
    """Put the rule references an agent source selects ahead of its body.

    Args:
        content: Generated agent content.
        src_frontmatter: The agent source's parsed frontmatter.
        bundle: The rules pi installs.

    Returns:
        ``content`` with ``omitClaudeMd: true`` set when the source names its
        rules, and one ``@../rules/<name>`` line per selected rule before the
        body.
    """
    if "rules" in src_frontmatter:
        content = _omit_claude_md_for_rules(content)
    references = [f"@../rules/{name}" for name in bundle.select(src_frontmatter)]
    split = split_frontmatter(content)
    if not references or split is None:
        return content
    head = content[: len(content) - len(split[1])]
    return head + "\n".join(references) + "\n\n" + split[1].lstrip("\n")


def _expanded_definition(content: str, rule_texts: Mapping[str, str]) -> str:
    """Expand a definition's rule references the way herdsman does at launch.

    Each whole-line ``@../rules/<name>`` reference is replaced by that rule's
    text. A rule is included once and references are not expanded recursively.

    Args:
        content: Installed definition content.
        rule_texts: Rendered rule text by installed filename.

    Returns:
        The definition body, outer blank lines trimmed, with references replaced.

    Raises:
        ValueError: A reference names no rule, or a rule's text is not
            NUL-free UTF-8.
    """
    split = split_frontmatter(content)
    body = (split[1] if split else content).strip("\n")
    included: set[str] = set()
    lines: list[str] = []
    for line in body.split("\n"):
        stripped = line.strip()
        if not stripped.startswith("@../rules/"):
            lines.append(line)
            continue
        name = stripped.removeprefix("@../rules/")
        if name not in rule_texts:
            raise ValueError(f"unresolved rule reference '{stripped}'")
        if name in included:
            continue
        text = rule_texts[name]
        try:
            text.encode()
        except UnicodeEncodeError as e:
            raise ValueError(f"rule '{name}' is not valid UTF-8") from e
        if "\0" in text:
            raise ValueError(f"rule '{name}' contains a NUL byte")
        included.add(name)
        lines.append(text)
    return "\n".join(lines)


def _pi_definitions(
    candidate_dirs: list[Path],
    bundle: _PiRuleBundle,
    dialect: "_AgentDialect",
    variables: dict[str, str],
) -> tuple[list[tuple[str, Path, str]], list[Path]]:
    """Generate every pi subagent definition the install would write.

    Args:
        candidate_dirs: Source agent directories in priority order (first wins).
        bundle: The rules pi installs.
        dialect: The pi subagent definition dialect.
        variables: Variables the sources are rendered with.

    Returns:
        The ``(filename, source, content)`` of each definition, and the
        sources that failed to render.
    """
    definitions: list[tuple[str, Path, str]] = []
    failed: list[Path] = []
    for name, src, source in _agent_sources(candidate_dirs):
        try:
            rendered = substitute_variables(source, variables)
            generated = _generated_agents(
                src, rendered, name, dialect, variables, "pi", None, bundle, source
            )
        except TemplateError:
            failed.append(src)
            continue
        definitions.extend((gen_name, src, content) for gen_name, content in generated)
    return definitions, failed


@dataclass(frozen=True)
class _AgentDialect:
    """How a target agent's subagent definitions differ from Claude Code's.

    Attributes:
        translate: Rewrites installed agent content, or ``None`` to install
            Claude Code definitions as they are.
        resolve_model: Maps a variant's tier alias to its ``model`` value, or
            ``None`` to use the Claude Code model catalogue.
        additions: Frontmatter tokens to append, per agent stem and key.
    """

    translate: Callable[[str], str] | None = None
    resolve_model: Callable[[str], str] | None = None
    additions: dict[str, dict[str, list[str]]] = field(default_factory=dict)


_PI_TOOL_NAMES = {
    "Read": ["read"],
    "Write": ["write"],
    "Edit": ["edit"],
    "Bash": ["bash"],
    "Grep": ["grep"],
    "Glob": ["find"],
    "LS": ["ls"],
}
_PI_DROPPED_FRONTMATTER_KEYS = {"color", "omitClaudeMd", "skills", "mcp_read_only"}


_HERDSMAN_STRING_KEYS = {"name", "description", "model"}
_HERDSMAN_ARRAY_KEYS = {
    "tools": "tools",
    "disallowedTools": "excludeTools",
    "allowed_subagents": "agents",
}


def _pi_skill_paths(
    value: str, skill_sources: Sequence[Path], agent_dir: Path, strict: bool = True
) -> list[str]:
    """Resolve a ``pi_skills`` list to the skill files a delegate loads.

    Args:
        value: Comma-separated skill names; a trailing ``?`` marks an optional skill.
        skill_sources: Skill source directories, whose subdirectories are skills.
        agent_dir: Pi's config directory, holding installed skills and packages.
        strict: Whether a required skill that resolves nowhere is an error.

    Returns:
        Absolute ``SKILL.md`` path per resolvable skill: an installed skill from
        ``skill_sources``, else a skill shipped by an installed pi package.

    Raises:
        ValueError: A required skill resolves nowhere and ``strict`` is set.
    """
    paths: list[str] = []
    for entry in (item.strip() for item in value.split(",")):
        name = entry.removesuffix("?")
        if any((source / name / "SKILL.md").is_file() for source in skill_sources):
            paths.append(str(agent_dir / "skills" / name / "SKILL.md"))
        elif packaged := sorted(
            path
            for pattern in ("*", "@*/*")
            for path in agent_dir.glob(
                f"npm/node_modules/{pattern}/skills/{name}/SKILL.md"
            )
        ):
            paths.append(str(packaged[0]))
        elif strict and entry == name:
            raise ValueError(f"pi_skills: skill '{name}' not found")
    return paths


def _pi_package_path(source: str, agent_dir: Path) -> Path:
    """Return where pi keeps a configured package source."""
    if source.startswith("npm:"):
        return agent_dir / "npm" / "node_modules" / _split_npm_source(source)[0]
    if source.startswith((".", "/", "~")):
        return agent_dir / Path(source).expanduser()
    remote = re.sub(r"^(?:git:)?(?:\w+://)?(?:[^@/]+@)?", "", source)
    host, _, path = (
        remote.partition("@")[0]
        .removesuffix(".git")
        .replace(":", "/", 1)
        .partition("/")
    )
    return agent_dir / "git" / host / path


def _pi_extension_entries(package: Path) -> list[Path]:
    """List the extension files a package's ``pi.extensions`` manifest names."""
    if package.is_file():
        return [package]
    manifest = package / "package.json"
    declared = (
        json.loads(_read_text(manifest)).get("pi", {}).get("extensions", [])
        if manifest.is_file()
        else []
    )
    return [path for entry in declared if (path := package / entry).is_file()]


def _pi_installed_extensions(agent_dir: Path) -> list[Path]:
    """List the extension files from pi's settings packages and agent directory.

    A package entry whose ``extensions`` filter is empty loads none.
    """
    settings = agent_dir / "settings.json"
    sources = (
        json.loads(_read_text(settings)).get("packages", [])
        if settings.is_file()
        else []
    )
    extensions = agent_dir / "extensions"
    return [
        entry
        for source in sources
        if not (isinstance(source, dict) and source.get("extensions") == [])
        for entry in _pi_extension_entries(
            _pi_package_path(_package_source(source), agent_dir)
        )
    ] + sorted([*extensions.glob("*.[tj]s"), *extensions.glob("*/index.[tj]s")])


def pi_provider_extensions(agent_dir: Path) -> list[str]:
    """Find the extension files that register a model provider.

    Args:
        agent_dir: Pi's config directory, holding its settings and extensions.

    Returns:
        Paths of the extension files, from the packages in pi's settings and
        from the agent directory, that call ``registerProvider(``.
    """
    return [
        str(e)
        for e in _pi_installed_extensions(agent_dir)
        if "registerProvider(" in _read_text(e)
    ]


_MCP_NAME_ARGUMENT = re.compile(
    r"""registerMcpServer\(\s*(?:(["'`])([^"'`$]+)\1|(\w+))\s*[,)]"""
)


def _pi_extension_mcp_names(agent_dir: Path) -> set[str]:
    """Find the MCP server names installed pi extensions register.

    A name is a string literal, or an identifier set by a ``const`` string
    literal in the same file.
    """
    names: set[str] = set()
    for entry in _pi_installed_extensions(agent_dir):
        text = _read_text(entry)
        for _, literal, identifier in _MCP_NAME_ARGUMENT.findall(text):
            if literal:
                names.add(literal)
            elif constant := re.search(
                rf"""\bconst\s+{identifier}\s*(?::\s*string\s*)?=\s*(["'`])([^"'`$]+)\1""",
                text,
            ):
                names.add(constant.group(2))
    return names


def _pi_extension_paths(
    names: Sequence[str],
    agent_dir: Path,
    base: Sequence[str] = (),
    providers: Sequence[str] = (),
    strict: bool = True,
) -> list[str]:
    """Resolve the extension names an agent definition lists to loadable paths.

    Args:
        names: ``builtin:`` names, installed extension names or package names;
            a trailing ``?`` marks an optional name.
        agent_dir: Pi's config directory, holding installed extensions and packages.
        base: Names every agent loads after its own.
        providers: Paths of model provider extensions every agent loads last.
        strict: Whether a required name that resolves nowhere is an error.

    Returns:
        ``builtin:`` names unchanged, else the path of the installed extension,
        without duplicates.

    Raises:
        ValueError: A required name resolves nowhere and ``strict`` is set.
    """
    paths: list[str] = []
    for entry in [*names, *base]:
        name = entry.removesuffix("?")
        installed = (
            agent_dir / "extensions" / f"{name}.ts",
            agent_dir / "extensions" / name,
            agent_dir / "npm" / "node_modules" / name,
        )
        if name.startswith("builtin:"):
            paths.append(name)
        elif found := next((path for path in installed if path.exists()), None):
            paths.append(str(found))
        elif strict and entry == name:
            raise ValueError(f"extensions: extension '{name}' not found")
    return list(dict.fromkeys([*paths, *providers]))


def _pi_mcp_sources() -> McpSources:
    """Read the MCP servers of pi's ``mcp.json``."""
    return [(None, _read_mcp_servers(_pi_agent_dir() / "mcp.json", "mcp.json"))]


def _claude_mcp_sources() -> McpSources:
    """Read the MCP servers of Claude's user config, then of each enabled plugin."""
    return [
        (None, _read_mcp_servers(user_home() / ".claude.json", ".claude.json")),
        *(
            (plugin, _read_mcp_servers(path / ".mcp.json", f"{path.name}/.mcp.json"))
            for plugin, path in (_enabled_claude_plugin_paths() or {}).items()
        ),
    ]


def _claude_agent_content(
    content: str, resolve_mcp_exclusions: Callable[[str], Sequence[str]]
) -> str:
    """Move a Claude Code agent's ``mcp_read_only`` servers' hidden tools into ``disallowedTools``."""
    split = split_frontmatter(content)
    if split is None:
        return content
    frontmatter = resolve_frontmatter(split[0]) or {}
    excluded = resolve_mcp_exclusions(frontmatter.get("mcp_read_only", ""))
    if not excluded:
        return strip_gating_keys(content, {"mcp_read_only"})
    lines, body = split_frontmatter(
        strip_gating_keys(content, {"mcp_read_only", "disallowedTools"})
    ) or ([], content)
    tools = [*frontmatter_list(frontmatter.get("disallowedTools", "")), *excluded]
    return (
        "---\n"
        + "\n".join([*lines, f"disallowedTools: {', '.join(tools)}"])
        + "\n---\n"
        + body
    )


def _claude_agent_dialect(strict: bool = True) -> _AgentDialect:
    """Build the Claude Code subagent dialect, hiding ``mcp_read_only`` servers' write tools."""
    return _AgentDialect(
        partial(
            _claude_agent_content,
            resolve_mcp_exclusions=exclusions_resolver(
                CLAUDE_NAMING, _claude_mcp_sources, strict, partial(log, "warn")
            ),
        )
    )


_CLAUDE_AGENT_DIALECT = _claude_agent_dialect(strict=False)


def _herdsman_agent_content(
    content: str,
    tool_names: Mapping[str, list[str]],
    resolve_model: Callable[[str], str],
    resolve_mcp_exclusions: Callable[[str], Sequence[str]],
    resolve_skills: Callable[[str], list[str]],
    resolve_extensions: Callable[[list[str]], list[str]],
) -> str:
    """Rewrite a Claude Code subagent definition for the herdsman extension.

    Args:
        content: Installed Claude Code agent content.
        tool_names: Herdsman tool names for each Claude Code tool name.
        resolve_model: Maps the definition's ``model`` tier alias to its model.
        resolve_mcp_exclusions: Maps an ``mcp_read_only`` value to the pi names
            of its servers' tools to hide.
        resolve_skills: Maps a ``pi_skills`` value to skill file paths.
        resolve_extensions: Maps an ``extensions`` list to extension paths.

    Returns:
        Content with herdsman's frontmatter and the body unchanged.

    Raises:
        ValueError: A frontmatter key has no herdsman equivalent.
    """
    split = split_frontmatter(content)
    if split is None:
        return content
    frontmatter = resolve_frontmatter(split[0]) or {}
    mcp_excluded = resolve_mcp_exclusions(frontmatter.get("mcp_read_only", ""))
    if mcp_excluded:
        frontmatter.setdefault("disallowedTools", "")
    lines: list[str] = []
    for key, value in frontmatter.items():
        if key in _HERDSMAN_STRING_KEYS:
            text = resolve_model(value) if key == "model" else value
            lines.append(f"{key}: {json.dumps(text)}")
        elif key == "effort":
            lines.append(f"thinking: {value}")
        elif key in _HERDSMAN_ARRAY_KEYS:
            names = [
                pi_tool_name(name)
                for name in (name.strip() for name in value.split(","))
            ]
            if key != "allowed_subagents":
                names = [
                    herdsman
                    for name in names
                    for herdsman in tool_names.get(
                        name,
                        [name] if name.islower() or name.startswith("mcp__") else [],
                    )
                ]
            if key == "disallowedTools":
                names += mcp_excluded
            if names:
                lines.append(
                    f"{_HERDSMAN_ARRAY_KEYS[key]}: {json.dumps(list(dict.fromkeys(names)))}"
                )
        elif key == "pi_skills":
            lines.append(f"skills: {json.dumps(resolve_skills(value))}")
        elif key == "extensions":
            names = frontmatter_list(value)
            lines.append("noExtensions: true")
            if paths := resolve_extensions(names):
                lines.append(f"extensions: {json.dumps(paths)}")
        elif key not in _PI_DROPPED_FRONTMATTER_KEYS:
            raise ValueError(
                f"No herdsman equivalent for agent frontmatter key '{key}'"
            )
    inherit = str(frontmatter.get("omitClaudeMd") != "true").lower()
    lines += [
        "inheritSkills: true",
        "systemPromptMode: append",
        "inheritGlobalContext: false",
        f"inheritProjectContext: {inherit}",
    ]
    return "---\n" + "\n".join(lines) + "\n---\n" + split[1]


def _pi_agent_additions(fragments: list[Path]) -> dict[str, dict[str, list[str]]]:
    """Collect the frontmatter tokens declared by every ``pi/agent-additions.json``.

    Args:
        fragments: Candidate fragment paths, core first, then overlays.

    Returns:
        Tokens to append for each agent stem and frontmatter key, joined
        across fragments without duplicates.
    """
    additions: dict[str, dict[str, list[str]]] = {}
    for fragment in fragments:
        if fragment.is_file():
            for stem, keys in json.loads(_read_text(fragment)).items():
                for key, tokens in keys.items():
                    if tokens:
                        current = additions.setdefault(stem, {}).get(key, [])
                        additions[stem][key] = list(dict.fromkeys([*current, *tokens]))
    return additions


def _pi_agent_models(fragments: list[Path]) -> dict[str, str]:
    """Collect the tier-to-model map declared by every ``pi/agent-models.json``.

    Args:
        fragments: Candidate fragment paths, core first, then overlays.

    Returns:
        Model or ``*`` selector for each tier alias; the last fragment declaring a
        tier wins.
    """
    models: dict[str, str] = {}
    for fragment in fragments:
        if fragment.is_file():
            models.update(json.loads(_read_text(fragment)))
    return models


def _pi_base_extensions(fragments: list[Path]) -> list[str]:
    """Collect the extension names declared by every ``pi/agent-extensions.json``.

    Args:
        fragments: Candidate fragment paths, core first, then overlays.

    Returns:
        Names every agent definition's extension list gains, without duplicates.
    """
    names: list[str] = []
    for fragment in fragments:
        if fragment.is_file():
            names += json.loads(_read_text(fragment))
    return list(dict.fromkeys(names))


def _pi_core_base_extensions(root_dir: Path) -> list[str]:
    """Return the core base extensions, optional where this install cannot provide them."""
    unavailable = {"cline-hooks"} if is_rooted() else set()
    if not _pi_package_dir("@gotgenes/pi-permission-system").exists():
        unavailable.add("@gotgenes/pi-permission-system")
    return [
        f"{name}?" if name in unavailable else name
        for name in _pi_base_extensions([root_dir / "pi" / "agent-extensions.json"])
    ]


def _agent_source_dirs(
    root_dir: Path, overlay_dirs: Sequence[Path], target: str
) -> list[Path]:
    """Return the subagent source directories a target installs from.

    Args:
        root_dir: This package's own prompts directory.
        overlay_dirs: Overlay prompts directories in priority order.
        target: Target agent name.

    Returns:
        Directories in priority order (first wins): each root's ``pi`` agents
        for pi, its ``claude-code`` agents where it applies - every root for
        Claude Code, only this package's own for pi - then its ``shared``
        agents.
    """
    dirs: list[Path] = []
    for root in (*overlay_dirs, root_dir):
        if target == "pi":
            dirs.append(root / "pi" / "agents")
        if target == "claude-code" or (target == "pi" and root == root_dir):
            dirs.append(root / "claude-code" / "agents")
        dirs.append(root / "shared" / "agents")
    return dirs


def _write_pi_fork_tiers(path: Path, root_dir: Path, overlay_dirs: list[Path]) -> None:
    """Write each pi tier alias resolved to its model for pi-context's fork tool.

    Args:
        path: Destination ``models.json``.
        root_dir: This package's own prompts directory.
        overlay_dirs: Overlay prompts directories in priority order.
    """
    models = _pi_agent_models(
        [root_dir / "pi" / "agent-models.json"]
        + [d / "pi" / "agent-models.json" for d in overlay_dirs]
    )
    catalogue = cache(_pi_model_catalogue)
    tiers = {t: _resolve_pi_variant_model(t, models, catalogue) for t in models}
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_if_changed(path, json.dumps(tiers, indent=2) + "\n", path.name, "agents")


def _write_pi_fork_limits(path: Path) -> None:
    """Write the ``[forks]`` and ``[work]`` limits of ``config.toml`` for pi-context.

    Args:
        path: Destination ``forks.json``.
    """
    from .settings import configured

    limit = read_config().get("forks", {}).get("max_live")
    limits = {} if limit is None else {"maxLive": limit}
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(limits | {"maxWork": configured("work.max_in_flight")}) + "\n"
    _write_if_changed(path, content, path.name, "agents")


def _pi_agent_dialect(
    root_dir: Path, overlay_dirs: Sequence[Path], strict_skills: bool = True
) -> _AgentDialect:
    """Build the pi subagent dialect from the core and overlay model maps.

    Args:
        root_dir: This package's own prompts directory.
        overlay_dirs: Overlay prompts directories in priority order.
        strict_skills: Whether a ``pi_skills`` or ``extensions`` entry that resolves
            nowhere fails and an ``mcp_read_only`` server is queried for its tools.

    Returns:
        Dialect translating definitions to pi, with mapped tiers resolved.
    """
    models = _pi_agent_models(
        [root_dir / "pi" / "agent-models.json"]
        + [d / "pi" / "agent-models.json" for d in overlay_dirs]
    )

    resolve_model = partial(
        _resolve_pi_variant_model, models=models, catalogue=cache(_pi_model_catalogue)
    )

    tool_names = {
        **{
            claude: [pi.rpartition("/")[2] for pi in pis]
            for claude, pis in _PI_TOOL_NAMES.items()
        },
        "Agent": ["agent"],
    }
    return _AgentDialect(
        partial(
            _herdsman_agent_content,
            tool_names=tool_names,
            resolve_model=resolve_model,
            resolve_mcp_exclusions=exclusions_resolver(
                PI_NAMING, _pi_mcp_sources, strict_skills, partial(log, "warn")
            ),
            resolve_skills=partial(
                _pi_skill_paths,
                skill_sources=[
                    *(d / "shared" / "skills" for d in overlay_dirs),
                    root_dir / "shared" / "skills",
                    root_dir / "pi" / "skills",
                    *(d / "pi" / "skills" for d in overlay_dirs),
                ],
                agent_dir=_pi_agent_dir(),
                strict=strict_skills,
            ),
            resolve_extensions=partial(
                _pi_extension_paths,
                agent_dir=_pi_agent_dir(),
                base=_pi_core_base_extensions(root_dir)
                + _pi_base_extensions(
                    [d / "pi" / "agent-extensions.json" for d in overlay_dirs]
                ),
                providers=pi_provider_extensions(_pi_agent_dir()),
                strict=strict_skills,
            ),
        ),
        resolve_model,
        _pi_agent_additions(
            [root_dir / "pi" / "agent-additions.json"]
            + [d / "pi" / "agent-additions.json" for d in overlay_dirs]
        ),
    )


def _generated_agents(
    src: Path,
    rendered: str,
    name: str,
    dialect: _AgentDialect,
    variables: dict[str, str],
    agent_name: str,
    rules: "_RuleSources | None",
    bundle: "_PiRuleBundle | None",
    source: str,
) -> list[tuple[str, str]]:
    """Generate the installed files for one subagent source.

    Args:
        src: Agent source path.
        rendered: The source after variable substitution.
        name: The source's filename.
        dialect: The target agent's subagent definition dialect.
        variables: Variables the source is rendered with.
        agent_name: Target agent name.
        rules: Rule sources that ``rules`` keys resolve against.
        bundle: Rules to reference instead of inlining, if any.
        source: The source text before variable substitution.

    Returns:
        ``(filename, content)`` for each variant, in the target's dialect.
    """
    additions = dialect.additions.get(src.stem, {})
    frontmatter = parse_frontmatter(rendered)[1]
    files = (
        _expand_agent_variants(
            src, dialect.resolve_model, variables, agent_name, additions, source
        )
        if "generate_variants" in {**frontmatter, **additions}
        else [
            (
                name,
                strip_gating_keys(
                    _append_frontmatter_tokens(rendered, additions),
                    _GATING_FRONTMATTER_KEYS,
                ),
            )
        ]
    )
    generated: list[tuple[str, str]] = []
    for gen_name, gen_content in files:
        content = (
            _reference_rules(gen_content, frontmatter, bundle)
            if bundle is not None
            else _append_included_rules(gen_content, src, rules, source)
        )
        generated.append(
            (gen_name, dialect.translate(content) if dialect.translate else content)
        )
    return generated


def _agent_runtime_name(filename: str, content: str) -> str:
    """Return the name an installed agent is addressed by: its ``name`` or filename stem."""
    return str(parse_frontmatter(content)[1].get("name") or Path(filename).stem)


def _install_agents(
    candidate_dirs: list[Path],
    agents_dir: Path,
    skip_set: Container[Path] = frozenset(),
    previous_manifest: "dict[str, AgentManifest] | None" = None,
    rules: "_RuleSources | None" = None,
    agent_name: str = "claude-code",
    dialect: _AgentDialect = _CLAUDE_AGENT_DIALECT,
    variables: dict[str, str] | None = None,
    bundle: "_PiRuleBundle | None" = None,
    plugin_agents: Sequence[Path] = (),
) -> set[str]:
    """Install subagent definitions as rendered files.

    Overlay dirs merge over base on filename collision. Each source
    is rendered with ``variables`` and written to ``agents_dir``; one whose
    frontmatter has ``generate_variants`` is expanded into per-model/effort
    files.

    Args:
        candidate_dirs: Source agent directories in priority order (first wins).
        agents_dir: Destination agents directory (e.g. ~/.claude/agents).
        skip_set: Resolved source paths to leave untouched.
        previous_manifest: The manifest from the previous installation.
        rules: Rule sources that ``rules`` keys resolve against.
        agent_name: Target agent name, for the manifest entry.
        dialect: The target agent's subagent definition dialect.
        variables: Variables the sources are rendered with.
        bundle: Rules to reference from definitions instead of inlining them.
        plugin_agents: Plugin agent files, installed after every candidate
            and skipped where a generated filename or agent name is taken.

    Returns:
        Set of installed agent filenames.
    """
    previous_manifest = previous_manifest if previous_manifest is not None else {}
    log("debug", f"[{agent_name}] Installing agents...")
    managed: set[str] = set()
    runtime_names: set[str] = set()
    variables = variables or {}
    previous_files = set(previous_manifest.get(agent_name, {}).get("files", []))

    def keep(filename: str) -> None:
        managed.add(filename)
        if (agents_dir / filename).is_file():
            runtime_names.add(
                _agent_runtime_name(filename, _read_text(agents_dir / filename))
            )

    for name, src, source in _agent_sources(candidate_dirs, plugin_agents):
        try:
            rendered = substitute_variables(source, variables)
        except TemplateError as e:
            log("error", f"Failed to render agent '{name}': {e}")
            continue
        _, frontmatter = parse_frontmatter(rendered)
        has_variants = "generate_variants" in {
            **frontmatter,
            **dialect.additions.get(src.stem, {}),
        }
        if src.resolve() in skip_set:
            if has_variants:
                prefix = f"{src.stem}-"
                for filepath in previous_files:
                    prev_path = Path(filepath)
                    if (
                        prev_path.parent == agents_dir
                        and prev_path.name.startswith(prefix)
                        and prev_path.name.endswith(".md")
                        and _carry_forward(
                            agent_name,
                            prev_path,
                            f"agent {prev_path.name}",
                            previous_manifest,
                            quiet=isinstance(skip_set, _AllExcept),
                        )
                    ):
                        keep(prev_path.name)
            elif _carry_forward(
                agent_name,
                agents_dir / name,
                f"agent {name}",
                previous_manifest,
                quiet=isinstance(skip_set, _AllExcept),
            ):
                keep(name)
            continue
        generated = _generated_agents(
            src, rendered, name, dialect, variables, agent_name, rules, bundle, source
        )
        if src in plugin_agents and (
            taken := [
                gen_name
                for gen_name, gen_content in generated
                if gen_name in managed
                or _agent_runtime_name(gen_name, gen_content) in runtime_names
                or (
                    str(agents_dir / gen_name) not in previous_files
                    and os.path.lexists(agents_dir / gen_name)
                )
            ]
        ):
            log("warn", f"Plugin agent '{name}' skipped: {taken[0]} already exists")
            continue
        for gen_name, gen_content in generated:
            dest = agents_dir / gen_name
            if dest.is_symlink():
                dest.unlink()
            _write_if_changed(dest, gen_content, f"agent {gen_name}", "agents")
            managed.add(gen_name)
            runtime_names.add(_agent_runtime_name(gen_name, gen_content))
    return managed


def _pi_rules_dir() -> Path:
    """Return the directory holding pi's shared rule files.

    Returns:
        ``rules`` under pi's config directory.
    """
    return _pi_agent_dir() / "rules"


def _install_pi_rule_files(bundle: _PiRuleBundle, rules_dir: Path) -> set[str]:
    """Write each rule as a file the agent definitions reference.

    Args:
        bundle: The rules pi installs.
        rules_dir: Destination directory.

    Returns:
        Installed rule filenames, or an empty set when any rule failed to write.
    """
    log("debug", "[pi] Installing rule files...")
    rules_dir.mkdir(parents=True, exist_ok=True)
    for name, text in bundle.texts.items():
        dest = rules_dir / name
        if dest.is_symlink():
            dest.unlink()
        _write_if_changed(dest, text, f"rules/{name}", "rules")
    if not all((rules_dir / name).is_file() for name in bundle.texts):
        return set()
    return set(bundle.texts)


def _install_pi_lead_rules(agent: _Agent, bundle: _PiRuleBundle) -> set[str]:
    """Write the global ``AGENTS.md`` holding the core and lead rules, and
    ``AGENTS.delegate.md`` holding them without the ``audience: main`` rules,
    ``AGENTS.reader.md`` also without the ``audience: writer`` rules, and
    ``AGENTS.writer.md`` holding only the ``audience: writer`` rules.

    Also writes the ``load_when`` rule list when any rule declares a condition.

    Args:
        agent: The pi agent configuration.
        bundle: The rules pi installs.

    Returns:
        The installed filenames.
    """
    from .manifest import write_rendered_rules

    log("debug", f"[{agent.name}] Installing rules...")
    dest_dir = agent.dest_dir("rules")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for filename, delegate, reader, writer in (
        (_PiAgent.AGENTS_MD, False, False, False),
        (_PiAgent.DELEGATE_AGENTS_MD, True, False, False),
        (_PiAgent.READER_AGENTS_MD, True, True, False),
        (_PiAgent.WRITER_AGENTS_MD, False, False, True),
    ):
        output = bundle.lead_text(delegate=delegate, reader=reader, writer=writer)
        _write_if_changed(dest_dir / filename, output, filename, "rules")
    write_rendered_rules(agent.name, bundle.texts)
    installed = {
        _PiAgent.AGENTS_MD,
        _PiAgent.DELEGATE_AGENTS_MD,
        _PiAgent.READER_AGENTS_MD,
        _PiAgent.WRITER_AGENTS_MD,
    }
    if conditional := bundle.conditional_names():
        _write_if_changed(
            dest_dir / _CONDITIONAL_RULES_FILE,
            json.dumps(conditional, indent=2) + "\n",
            _CONDITIONAL_RULES_FILE,
            "rules",
        )
        installed.add(_CONDITIONAL_RULES_FILE)
    return installed


def _write_pi_telemetry_spool(agent: _Agent) -> str:
    """Record the telemetry spool folder for pi's session-telemetry extension.

    Args:
        agent: The pi agent configuration.

    Returns:
        The written filename.
    """
    _write_if_changed(
        agent.dest_dir("rules") / _TELEMETRY_SPOOL_FILE,
        json.dumps({"dir": str(telemetry_core.spool_dir())}, indent=2) + "\n",
        _TELEMETRY_SPOOL_FILE,
        "rules",
    )
    return _TELEMETRY_SPOOL_FILE


def _write_pi_prompt_lint(agent: _Agent) -> str:
    """Write the wording checks of `prompt_lint.CHECKS` for pi's reply-lint extension.

    Args:
        agent: The pi agent configuration.

    Returns:
        The written filename.
    """
    checks = {
        name: {
            "pattern": pattern.pattern,
            "flags": "i" if pattern.flags & re.IGNORECASE else "",
        }
        for name, pattern in CHECKS.items()
    }
    _write_if_changed(
        agent.dest_dir("rules") / _PROMPT_LINT_FILE,
        json.dumps(checks, indent=2) + "\n",
        _PROMPT_LINT_FILE,
        "rules",
    )
    return _PROMPT_LINT_FILE


def _previous_pi_bundle_files(
    previous_manifest: "dict[str, AgentManifest]", agents_dir: Path, agents_md: Path
) -> list[str]:
    """List the pi files of the last installed rule bundle.

    Args:
        previous_manifest: The manifest from the previous installation.
        agents_dir: Pi's agent definitions directory.
        agents_md: Pi's global ``AGENTS.md``.

    Returns:
        The previous definitions, rule files, ``AGENTS.md``,
        ``AGENTS.delegate.md`` and conditional rule list.
    """
    agents_mds = (
        agents_md,
        agents_md.with_name(_PiAgent.DELEGATE_AGENTS_MD),
        agents_md.with_name(_PiAgent.READER_AGENTS_MD),
        agents_md.with_name(_PiAgent.WRITER_AGENTS_MD),
    )
    return [
        f
        for f in previous_manifest.get("pi", {}).get("files", [])
        if Path(f).parent in (agents_dir, _pi_rules_dir())
        or Path(f) in (*agents_mds, agents_md.with_name(_CONDITIONAL_RULES_FILE))
    ]


def _kiro_resources() -> list[str]:
    """Return the resource URIs that llm-prompts installs for Kiro.

    Returns:
        List of resource URI strings for steering files and skills.
    """
    dirs = _get_dirs()
    steering = dirs["kiro"]["rules"]
    skills = steering.parent / "skills"
    return [
        f"file://{steering}/**/*.md",
        f"skill://{skills}/**/SKILL.md",
    ]


def patch_kiro_agent_config(agent_config_path: str) -> None:
    """Patch a Kiro agent config JSON file with llm-prompts resource entries.

    Merges resource URIs for installed steering files and skills into the
    agent config's ``resources`` array, avoiding duplicates.

    Args:
        agent_config_path: Path to the agent JSON file to patch.
    """
    config_path = Path(agent_config_path)
    if not config_path.exists():
        log("error", f"{config_path} does not exist")
        raise ExitReason("agent_config_missing")

    config = json.loads(config_path.read_text(encoding="utf-8"))
    existing: list[str] = config.get("resources", [])
    new_resources = _kiro_resources()

    added = 0
    for resource in new_resources:
        if resource not in existing:
            existing.append(resource)
            added += 1

    config["resources"] = existing
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    if added:
        log("success", f"Patched {config_path} with {added} resource(s).")
    else:
        log("debug", f"{config_path} already has all resource entries.")


def try_install_hooks(agent_config_path: str) -> None:
    """Patch a Kiro agent config with cline-hooks entries if available.

    Args:
        agent_config_path: Path to the agent JSON file to patch.
    """

    binary = user_binary("cline-hook")
    if not binary:
        log("debug", "cline-hook not found on PATH, skipping hook injection.")
        return
    _run_tool([binary, "install", "kiro", agent_config_path])


def try_install_hooks_claude_code() -> None:
    """Patch Claude Code settings with cline-hooks entries if available."""

    binary = user_binary("cline-hook")
    if not binary:
        log(
            "debug",
            "cline-hook not found on PATH, skipping Claude Code hook injection.",
        )
        return
    _run_tool([binary, "install", "claude-code"])


def try_install_hooks_antigravity() -> None:
    """Patch Antigravity hooks.json with cline-hooks entries if available."""

    binary = user_binary("cline-hook")
    if not binary:
        log(
            "debug",
            "cline-hook not found on PATH, skipping Antigravity hook injection.",
        )
        return
    _run_tool([binary, "install", "antigravity"])


def try_install_hooks_opencode() -> None:
    """Write the cline-hooks opencode plugin if available."""

    binary = user_binary("cline-hook")
    if not binary:
        log("debug", "cline-hook not found on PATH, skipping opencode hook injection.")
        return
    _run_tool([binary, "install", "opencode"])


_PI_DEFAULT_KEYS = (
    "$schema",
    "defaultProvider",
    "defaultModel",
    "defaultTools",
    "steeringMode",
    "followUpMode",
    "cacheWarming",
    "enableInstallTelemetry",
    "notices",
    "markdown",
)


_LEGACY_CACHE_MISS_KEY = "showCacheMissNotices"
_NOTICES_MIN_PI_VERSION = "1.6.1"


def _package_source(entry: str | dict[str, Any]) -> str:
    """Return a pi ``packages`` entry's source, whether string or object form."""
    return entry if isinstance(entry, str) else str(entry.get("source", ""))


def _pi_packages(fragments: list[Path]) -> dict[str, str | dict[str, Any]]:
    """Collect the pi packages declared by every ``pi/settings.json`` fragment.

    Args:
        fragments: Candidate fragment paths, core first, then overlays.

    Returns:
        The ``packages`` entry of each package whose gates pass, by source, in
        declaration order. An entry with resource filters (``extensions``,
        ``skills``, ``prompts``, ``themes``) wins over a plain one.
    """
    packages: dict[str, str | dict[str, Any]] = {}
    for fragment in fragments:
        if not fragment.is_file():
            continue
        for entry in json.loads(_read_text(fragment)).get("packages", []):
            if isinstance(entry, dict) and not _requirements_met(_migrated(entry)):
                continue
            source = _package_source(entry)
            filters = {
                k: entry[k]
                for k in ("extensions", "skills", "prompts", "themes")
                if isinstance(entry, dict) and k in entry
            }
            if source not in packages or (
                filters and isinstance(packages[source], str)
            ):
                packages[source] = {"source": source, **filters} if filters else source
    return packages


def _pi_defaults(fragments: list[Path]) -> dict[str, Any]:
    """Collect the default provider, model and tools declared by ``pi/settings.json`` fragments.

    Args:
        fragments: Candidate fragment paths, core first, then overlays.

    Returns:
        the ``_PI_DEFAULT_KEYS`` values; the last fragment declaring a key wins.
    """
    defaults: dict[str, Any] = {}
    for fragment in fragments:
        if fragment.is_file():
            declared = json.loads(_read_text(fragment))
            defaults.update(
                {key: declared[key] for key in _PI_DEFAULT_KEYS if key in declared}
            )
    return defaults


_SHARED_CORE_DIR = "core"


def _pi_extension_sources(source_dirs: Iterable[Path]) -> dict[str, Path]:
    """Map each pi extension name to its source in the ``pi/extensions`` directories; a later directory wins."""
    sources: dict[str, Path] = {}
    for source_dir in source_dirs:
        if source_dir.is_dir():
            sources.update(
                {
                    path.name: path
                    for path in sorted(source_dir.glob("*.ts"))
                    + sorted(path.parent for path in source_dir.glob("*/index.ts"))
                    + [
                        path
                        for path in [source_dir / _SHARED_CORE_DIR]
                        if path.is_dir()
                    ]
                }
            )
    return sources


def _install_pi_extensions(
    source_dirs: list[Path], dest_dir: Path, previous_files: Collection[str]
) -> list[str]:
    """Copy every pi extension from the source directories into ``dest_dir``.

    An extension is a ``*.ts`` file or a subdirectory holding an ``index.ts``, copied whole.
    The ``core`` subdirectory of shared modules is copied too.
    A destination file that exists but was not installed by llm-prompts is left alone.
    A file installed last time and no longer a source is removed.

    Args:
        source_dirs: Candidate ``pi/extensions`` directories, core first, then overlays.
        dest_dir: pi's extensions directory.
        previous_files: File paths llm-prompts installed for pi last time.

    Returns:
        Installed file paths; a later source wins on a filename collision.
    """
    sources = _pi_extension_sources(source_dirs)
    if sources:
        dest_dir.mkdir(parents=True, exist_ok=True)
    installed: list[str] = []
    for name, path in sources.items():
        dest = dest_dir / name
        if dest.exists() and str(dest) not in previous_files:
            log(
                "warn",
                f"[pi] Skipped extension {name}: {dest} is not managed by llm-prompts.",
            )
            continue
        if path.is_dir():
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(path, dest)
        else:
            _write_text(dest, _read_text(path))
        installed.append(str(dest))
    for stale in set(previous_files) - set(installed):
        stale_path = Path(stale)
        if stale_path.parent == dest_dir:
            if stale_path.is_dir():
                shutil.rmtree(stale_path)
            else:
                stale_path.unlink(missing_ok=True)
    return installed


_CLAUDE_MODS_MIN_VERSION = (2, 1, 287)
_CLAUDE_MODS_TYPES_DIR = (".claude-plugin", "types")


def _claude_version() -> tuple[int, ...] | None:
    """Return the installed Claude Code version, or None where it cannot be read."""
    binary = shutil.which("claude")
    if binary is None:
        return None
    result = subprocess.run(
        [binary, "--version"], check=False, capture_output=True, text=True
    )
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", result.stdout)
    return tuple(map(int, found.groups())) if found else None


def _plugin_files(plugin: Path) -> dict[Path, bytes]:
    """Map each file of a plugin directory to its bytes, leaving out the types Claude Code generates."""
    return {
        path.relative_to(plugin): path.read_bytes()
        for path in plugin.rglob("*")
        if path.is_file()
        and path.relative_to(plugin).parts[:2] != _CLAUDE_MODS_TYPES_DIR
    }


def _plugin_source_files(plugin: Path, core_dir: Path) -> dict[Path, bytes]:
    """Map each file of a plugin source, with the shared core under ``core``, to its bytes."""
    return {
        **_plugin_files(plugin),
        **{Path("core") / path: data for path, data in _plugin_files(core_dir).items()},
    }


def _install_claude_mods(
    source_dirs: list[Path],
    skills_dir: Path,
    previous_files: Collection[str],
    core_dir: Path,
) -> set[str]:
    """Copy every mods plugin of the source directories into Claude Code's skills directory.

    A plugin is a subdirectory holding ``.claude-plugin/plugin.json``, which Claude Code
    loads from the skills directory with no install step. Nothing is installed unless
    the ``claude.mods`` setting is on and Claude Code is new enough to load mods.
    A destination that exists but was not installed by llm-prompts is left alone.

    Args:
        source_dirs: Candidate ``claude-code/mods`` directories, core first, then overlays.
        skills_dir: Claude Code's skills directory.
        previous_files: File paths llm-prompts installed for Claude Code last time.
        core_dir: The shared modules, copied into each plugin as ``core``.

    Returns:
        Names of the installed plugins; a later source wins on a name collision.
    """
    from .settings import configured

    if not configured("claude.mods"):
        return set()
    version = _claude_version()
    if version is None or version < _CLAUDE_MODS_MIN_VERSION:
        needed = ".".join(map(str, _CLAUDE_MODS_MIN_VERSION))
        found = ".".join(map(str, version)) if version else "none"
        log(
            "warn",
            f"[claude-code] Skipped mods: Claude Code {needed} or newer is required, found {found}.",
        )
        return set()
    sources = {
        plugin.name: plugin
        for source_dir in source_dirs
        if source_dir.is_dir()
        for plugin in sorted(source_dir.iterdir())
        if (plugin / ".claude-plugin" / "plugin.json").is_file()
    }
    installed: set[str] = set()
    for name, source in sources.items():
        dest = skills_dir / name
        if dest.exists() and str(dest) not in previous_files:
            log(
                "warn",
                f"[claude-code] Skipped mods plugin {name}: {dest} is not managed by llm-prompts.",
            )
            continue
        if not dest.is_dir() or _plugin_files(dest) != _plugin_source_files(
            source, core_dir
        ):
            shutil.rmtree(dest, ignore_errors=True)
            shutil.copytree(source, dest)
            shutil.copytree(core_dir, dest / "core")
            _record_change("Installed", "mods", name)
        installed.add(name)
    return installed


def _descends(value: Any) -> bool:
    """Tell whether a seed value is a dict holding other dicts."""
    return isinstance(value, dict) and any(
        isinstance(inner, dict) for inner in value.values()
    )


def _seed_key_paths(seed: dict[str, Any], prefix: str = "") -> list[str]:
    """Return the dotted path of every key of ``seed`` that merging can add."""
    paths: list[str] = []
    for key, value in seed.items():
        paths.append(prefix + key)
        if _descends(value):
            paths += _seed_key_paths(value, f"{prefix}{key}.")
    return paths


def _fill_missing_keys(
    current: dict[str, Any],
    seed: dict[str, Any],
    offered: Container[str],
    prefix: str = "",
) -> list[str]:
    """Add the keys of ``seed`` that ``current`` lacks and has not been offered.

    A key ``current`` has is never changed. Only a dict holding other dicts is
    descended into; a map of rules or values is added or kept whole.

    Args:
        current: The user's config, updated in place.
        seed: The shipped config.
        offered: Dotted paths of the seed keys offered at earlier installs.
        prefix: Dotted path of ``current`` within the whole config.

    Returns:
        Dotted paths of the keys added.
    """
    added: list[str] = []
    for key, value in seed.items():
        path = prefix + key
        if key not in current:
            if path not in offered:
                current[key] = value
                added.append(path)
        elif _descends(value) and isinstance(current[key], dict):
            added += _fill_missing_keys(current[key], value, offered, f"{path}.")
    return added


def _add_seed_keys(dest: Path, seed: dict[str, Any], offered: Container[str]) -> bool:
    """Add the seed keys not yet offered to a JSON file, keeping its indent and final newline.

    Args:
        dest: The user's JSON config; rewritten only when a key is added.
        seed: The shipped config.
        offered: Dotted paths of the seed keys offered at earlier installs.

    Returns:
        Whether ``dest`` was a JSON object that could be checked.
    """
    text = _read_text(dest)
    try:
        current = json.loads(text)
    except json.JSONDecodeError:
        current = None
    if not isinstance(current, dict):
        log("warn", f"[pi] Skipped adding missing keys to {dest}: not a JSON object.")
        return False
    added = _fill_missing_keys(current, seed, offered)
    if added:
        _write_text(dest, _dump_json_like(current, text))
        log("success", f"[pi] Added {', '.join(added)} to {dest}.")
    return True


def _dump_json_like(value: Any, original: str) -> str:
    """Return ``value`` as JSON with the indent and final newline of ``original``."""
    indent = re.search(r"^[ \t]+(?=\S)", original, re.MULTILINE)
    dumped = json.dumps(
        value, indent=indent.group() if indent else None, ensure_ascii=False
    )
    return dumped + ("\n" if original.endswith("\n") else "")


def _seed_pi_files(
    dirs: list[Path], offered_before: Mapping[str, list[str]]
) -> dict[str, list[str]]:
    """Copy ``pi/seed/`` files into the pi agent directory, or add their new keys.

    A JSON file already there keeps every key it has and gains the seed keys
    not offered at an earlier install. A file with no record of earlier offers
    gains every missing seed key once.

    Args:
        dirs: Prompts directories, core first, then overlays; a later directory
            overrides an earlier one's file at the same relative path, JSON
            files being deep merged.
        offered_before: Dotted seed keys offered at earlier installs, by seed file path.

    Returns:
        The same record, updated with the keys offered now.
    """
    seeds: dict[Path, list[Path]] = {}
    for prompts_dir in dirs:
        seed_dir = prompts_dir / "pi" / "seed"
        for source in sorted(seed_dir.rglob("*")):
            if source.is_file():
                seeds.setdefault(source.relative_to(seed_dir), []).append(source)
    offered = dict(offered_before)
    for relative, sources in seeds.items():
        dest = _pi_agent_dir() / relative
        name = relative.as_posix()
        text = merged_seed_text(sources)
        fresh = not dest.exists()
        if fresh:
            dest.parent.mkdir(parents=True, exist_ok=True)
            _write_text(dest, text)
            log("success", f"[pi] Seeded {dest}.")
        if relative.suffix != ".json":
            continue
        seed = json.loads(text)
        known = set(offered.get(name, ()))
        if not fresh and not _add_seed_keys(dest, seed, known):
            continue
        offered[name] = sorted(known | set(_seed_key_paths(seed)))
    return offered


def _split_npm_source(source: str) -> tuple[str, str]:
    """Split an ``npm:`` package source into its name and pinned version.

    Args:
        source: Package source such as ``npm:name@1.0.0``.

    Returns:
        The package name and its version, empty when unpinned.
    """
    name, _, version = source.removeprefix("npm:").rpartition("@")
    return (name, version) if name else (source.removeprefix("npm:"), "")


def _npm_names(sources: Iterable[str]) -> set[str]:
    """Return the package names of the ``npm:`` sources among ``sources``."""
    return {
        _split_npm_source(source)[0] for source in sources if source.startswith("npm:")
    }


def _pi_package_dir(name: str) -> Path:
    """Return the directory pi installs the npm package ``name`` into."""
    return _pi_agent_dir() / "npm" / "node_modules" / name


_RETIRED_PI_PACKAGES = {
    "pi-herdsman",
    "@henryqw/pi-herdr-tools",
    "@henryqw/pi-task-models",
    "pi-lsp-extension",
    "tower-do",
}


def _sync_pi_packages(
    wanted: Mapping[str, str | dict[str, Any]],
    previous: list[str],
    defaults: dict[str, Any] | None = None,
) -> set[str]:
    """Make pi's global settings list exactly the managed packages in ``wanted``.

    Packages the user added themselves are left alone; a package llm-prompts
    managed before but no longer declares is removed, as is another version
    of a declared npm package or any version of a retired one. Each default the user's
    settings lack is filled in; one already set is kept. A legacy
    ``showCacheMissNotices`` stays, with ``notices`` unset, while the running pi is
    older than ``_NOTICES_MIN_PI_VERSION``. Otherwise it becomes ``notices.cacheMisses``
    unless that is set, and is removed.

    Args:
        wanted: The ``packages`` entry of each source llm-prompts now declares. A
            filtered one replaces the plain entry of a package managed before.
        previous: Package sources llm-prompts managed at the last install.
        defaults: Default provider, model and tools llm-prompts now declares.

    Returns:
        Names of the npm packages added to the settings.
    """
    settings_path = _pi_agent_dir() / "settings.json"
    settings: dict[str, Any] = (
        json.loads(_read_text(settings_path)) if settings_path.exists() else {}
    )
    current: list[str | dict[str, Any]] = settings.get("packages", [])
    stale = (set(previous) - set(wanted)) | {
        source
        for source in map(_package_source, current)
        if source.startswith("npm:")
        and source not in wanted
        and _npm_names([source]) & (_npm_names(wanted) | _RETIRED_PI_PACKAGES)
    }
    packages = [
        wanted[entry]
        if isinstance(entry, str) and entry in previous and entry in wanted
        else entry
        for entry in current
        if _package_source(entry) not in stale
    ]
    present = {_package_source(entry) for entry in packages}
    added = [source for source in wanted if source not in present]
    packages.extend(wanted[source] for source in added)
    added_names = _npm_names(added) - _npm_names(map(_package_source, current))
    legacy_notice = settings.get(_LEGACY_CACHE_MISS_KEY)
    running = _running_pi_version()
    reads_legacy = bool(running) and _version_key(running) < _version_key(
        _NOTICES_MIN_PI_VERSION
    )
    migrate_legacy = legacy_notice is not None and not reads_legacy
    if migrate_legacy:
        settings["notices"] = {
            **(defaults or {}).get("notices", {}),
            "cacheMisses": settings.pop(_LEGACY_CACHE_MISS_KEY),
            **settings.get("notices", {}),
        }
    missing_defaults = {
        k: v
        for k, v in (defaults or {}).items()
        if k not in settings and not (k == "notices" and legacy_notice is not None)
    }
    if packages == current and not missing_defaults and not migrate_legacy:
        return added_names
    settings["packages"] = packages
    settings.update(missing_defaults)
    _write_text(settings_path, json.dumps(settings, indent=2) + "\n")
    log("success", f"[pi] Updated packages in {settings_path}.")
    return added_names


def _version_key(version: str) -> tuple[int, ...]:
    """Return the numeric components of ``version`` for ordering."""
    return tuple(int(part) for part in re.findall(r"\d+", version))


def _pi_package_version(manifest: Path) -> str:
    """Return the version in the pi package.json ``manifest``, or "" if it is not one."""
    if not manifest.is_file():
        return ""
    package = json.loads(_read_text(manifest))
    return str(package.get("version", "")) if package.get("name") == _PI_PACKAGE else ""


def _path_pi_version(launcher: Path) -> str:
    """Return the version of the pi at ``launcher``, or "" if unknown.

    An npm install resolves to a file inside its package, whose package.json
    names the version. The managed launcher under the pi agent directory instead
    reads ``current-version``. A pi anywhere else has no known version.
    """
    resolved = launcher.resolve()
    for parent in resolved.parents:
        if (parent / "package.json").is_file():
            if version := _pi_package_version(parent / "package.json"):
                return version
            break
    version_file = _pi_agent_dir() / "install" / "current-version"
    managed = resolved.is_relative_to(
        _pi_agent_dir().resolve()
    ) and not resolved.is_relative_to(_pi_package_dir(_PI_PACKAGE).resolve())
    return _read_text(version_file).strip() if managed and version_file.exists() else ""


def _running_pi_version() -> str:
    """Return the version of the pi that ``pi`` on PATH runs, or "" if unknown."""
    which = shutil.which("pi")
    return _path_pi_version(Path(which)) if which else ""


def _pinned_pi_install_command(pinned: str) -> list[str]:
    """Return the npm command that installs pi ``pinned`` into the pi agent npm directory.

    Honours the ``npmCommand`` pi setting. Returns an empty list where the
    command is not npm, so a caller falls back to ``pi update --self``.
    """
    settings_path = _pi_agent_dir() / "settings.json"
    configured = (
        json.loads(_read_text(settings_path)).get("npmCommand")
        if settings_path.exists()
        else None
    )
    base = configured or [shutil.which("npm") or ""]
    if Path(base[0]).name.removesuffix(".cmd").removesuffix(".exe") != "npm":
        return []
    return [
        *base,
        "install",
        "--prefix",
        str((_pi_agent_dir() / "npm").resolve()),
        f"{_PI_PACKAGE}@{pinned}",
        "--legacy-peer-deps",
        "--no-audit",
        "--no-fund",
    ]


def _sync_pi_version(sources: Iterable[str]) -> None:
    """Update a pi behind the pinned version, else note how it differs from it.

    A pi in the npm install under the pi agent directory is reinstalled at the
    pinned version. Any other pi runs ``pi update --self``, which installs the
    latest release.

    A version is only reported for the pi that ``pi`` on PATH resolves to. Where
    that is not the npm install under the pi agent directory, a warning names the
    pi that runs and the PATH fix.

    Args:
        sources: Package sources llm-prompts declares.
    """
    pinned = next(
        (
            version
            for name, version in map(_split_npm_source, sources)
            if name == _PI_PACKAGE
        ),
        "",
    )
    which = shutil.which("pi")
    if not which:
        return
    launcher = Path(which)
    npm_dir = _pi_package_dir(_PI_PACKAGE)
    npm_version = _pi_package_version(npm_dir / "package.json")
    if npm_version and not launcher.resolve().is_relative_to(npm_dir.resolve()):
        path_version = _path_pi_version(launcher) or "unknown version"
        wants = f", wants {pinned}" if pinned and pinned != npm_version else ""
        npm_bin = _pi_agent_dir() / "npm" / "node_modules" / ".bin"
        log(
            "warn",
            f"[pi] {tilde(launcher)} ({path_version}) runs instead of the managed pi "
            f"({npm_version}{wants}). Put {tilde(npm_bin)} first on PATH, then rerun "
            "llm-prompts update.",
        )
        return
    installed = _running_pi_version()
    if not pinned or not installed:
        return
    if _version_key(installed) == _version_key(pinned):
        return
    updated_ok = True
    pinned_install: list[str] = []
    if _version_key(installed) < _version_key(pinned):
        pinned_install = (
            _pinned_pi_install_command(pinned)
            if launcher.resolve().is_relative_to(npm_dir.resolve())
            else []
        )
        command = pinned_install or [which, "update", "--self"]
        updated_ok = not _run_tool(command, _pi_env(), progress_on_stderr=True)
        clear_read_cache()
        updated = _running_pi_version() or installed
        if _version_key(updated) == _version_key(pinned):
            log("success", f"[pi] Updated pi from {installed} to {updated}.")
            return
        installed = updated
    if _version_key(installed) < _version_key(pinned):
        outcome = "is still behind" if updated_ok else "is behind"
        failed = "" if updated_ok else " and the update failed"
        retry = shlex.join(pinned_install) if pinned_install else "pi update"
        message = f"pi {installed} {outcome} the tested {pinned}{failed}, run {retry}"
    else:
        message = (
            f"pi {installed} is newer than tested {pinned} - if extensions break, "
            "report it with the llm-prompts skill (report-issue.md)"
        )
    print(paint(f"[llm-prompts] {message}", "grey"), file=sys.stderr)


def _pi_env() -> dict[str, str]:
    """Return the environment that points ``pi`` at the agent directory in use."""
    return {**os.environ, "PI_CODING_AGENT_DIR": str(_pi_agent_dir())}


def _unlink_file(path: Path) -> None:
    """Delete the regular file ``path`` and log it, or report why it stays."""
    if path.is_file() and not path.is_symlink():
        path.unlink()
        log("success", f"[pi] Removed {path}.")
    elif _exists(path):
        log("warn", f"[pi] Left {path} in place, it is not a regular file.")


def _exists(path: Path) -> bool:
    """Return whether ``path`` exists, counting a dangling symlink."""
    return path.is_symlink() or path.exists()


def _curl_install_marker(agent_dir: Path) -> dict[str, Any] | None:
    """Return the pi.dev installer's marker when it owns ``bin/pi`` and ``install`` in ``agent_dir``."""
    try:
        marker = json.loads(_read_text(agent_dir / "install" / "managed-install.json"))
        launcher = _read_text(agent_dir / "bin" / "pi")
    except (OSError, ValueError):
        return None
    owned = (
        isinstance(marker, dict)
        and marker.get("kind") == "pi-managed-install"
        and "current-version" in launcher
    )
    return marker if owned else None


def _pi_node_dir() -> Path:
    """Return the Node.js directory the pi.dev installer keeps under the data directory."""
    data_dir = os.environ.get("XDG_DATA_HOME")
    return (
        Path(data_dir) if data_dir else user_home() / ".local" / "share"
    ) / "pi-node"


def _probe_env() -> dict[str, str]:
    """Return ``_pi_env()`` without the Node.js directory the curl launcher puts on PATH."""
    env = _pi_env()
    pi_node_bin = _pi_node_dir() / "current" / "bin"
    env["PATH"] = os.pathsep.join(
        entry
        for entry in env.get("PATH", "").split(os.pathsep)
        if Path(entry) != pi_node_bin
    )
    return env


def _first_pi_on_path(skipping: Path) -> Path | None:
    """Return the first ``pi`` on PATH that does not resolve to ``skipping``."""
    for directory in filter(None, os.environ.get("PATH", "").split(os.pathsep)):
        candidate = Path(directory) / "pi"
        if (
            candidate.is_file()
            and os.access(candidate, os.X_OK)
            and candidate.resolve() != skipping.resolve()
        ):
            return candidate
    return None


def _migrate_curl_pi() -> None:
    """Remove the pi.dev curl install once the npm pi that llm-prompts manages takes over PATH."""
    agent_dir = _pi_agent_dir()
    npm_pi = agent_dir / "npm" / "node_modules" / ".bin" / "pi"
    marker = _curl_install_marker(agent_dir)
    if marker is None or not npm_pi.exists():
        return
    curl_pi = agent_dir / "bin" / "pi"
    if subprocess.run(
        [str(npm_pi), "--version"], env=_probe_env(), capture_output=True, check=False
    ).returncode:
        log("warn", f"[pi] {npm_pi} does not run, keeping the curl install.")
        return
    remaining = _first_pi_on_path(curl_pi)
    if remaining is None or remaining.resolve() != npm_pi.resolve():
        return
    entrypoint = marker.get("entrypoint")
    entrypoint_path = entrypoint.get("path") if isinstance(entrypoint, dict) else None
    if isinstance(entrypoint_path, str):
        link = Path(entrypoint_path)
        if link.is_symlink() and link.resolve() == curl_pi.resolve():
            link.unlink()
            log("success", f"[pi] Removed {link}.")
    install_dir = agent_dir / "install"
    for path in (
        curl_pi,
        install_dir / "current-version",
        install_dir / "managed-install.json",
    ):
        _unlink_file(path)
    for directory in (install_dir, curl_pi.parent):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
            log("success", f"[pi] Removed {directory}.")
    for leftover in (install_dir / "releases", install_dir / "staging"):
        if leftover.exists():
            log("info", f"[pi] Left {leftover} in place. You can remove it.")
    pi_node = _pi_node_dir()
    if pi_node.exists():
        log("info", f"[pi] Left {pi_node} in place. Remove it if nothing else uses it.")


def _install_pi_packages(
    sources: list[str], adoptable: set[str]
) -> tuple[list[str], set[str]]:
    """Run ``pi install`` for each npm package whose pinned version is not installed.

    Args:
        sources: Package sources llm-prompts declares.
        adoptable: Package names llm-prompts may take ownership of when it installs them.

    Returns:
        The sources whose ``pi install`` failed, and the adoptable packages it newly installed.
    """
    pi = shutil.which("pi")
    if pi is None:
        log("warn", "[pi] `pi` not found, skipping package installs.")
        return [], set()
    failed: list[str] = []
    installed: set[str] = set()
    for source in sources:
        if not source.startswith("npm:"):
            continue
        name, version = _split_npm_source(source)
        if name == _PI_PACKAGE:
            continue
        manifest = _pi_package_dir(name) / "package.json"
        if manifest.exists() and (
            not version or json.loads(_read_text(manifest)).get("version") == version
        ):
            continue
        absent = not manifest.parent.exists()
        if _run_tool([pi, "install", source], _pi_env(), progress_on_stderr=True):
            log(
                "error",
                f"[pi] `pi install {source}` failed. "
                "Check npm auth (`~/.npmrc`, `npm whoami`).",
            )
            failed.append(source)
            continue
        log("success", f"[pi] Installed {source}.")
        if absent and name in adoptable:
            installed.add(name)
    return failed, installed


def _remove_owned_pi_packages(owned: set[str], wanted: set[str]) -> set[str]:
    """Run ``pi remove`` for each package llm-prompts installed and no longer declares.

    Args:
        owned: Package names llm-prompts installed.
        wanted: Package names llm-prompts now declares.

    Returns:
        Names of the packages still on disk after removal.
    """
    stale = owned - wanted
    if not stale:
        return set()
    pi = shutil.which("pi")
    if pi is None:
        log("warn", "[pi] `pi` not found, skipping package removal.")
        return stale
    for name in sorted(stale):
        _run_tool([pi, "remove", f"npm:{name}"], _pi_env(), progress_on_stderr=True)
    kept = {name for name in stale if _pi_package_dir(name).exists()}
    for name in sorted(kept):
        log("warn", f"[pi] Could not remove package {name}.")
    return kept


def _enabled_claude_plugin_paths() -> dict[str, Path] | None:
    """Return install paths of the Claude plugins enabled in the user's settings.

    Returns:
        Existing install directories by plugin name, or None when a Claude file
        is unparseable.
    """
    claude_dir = user_home() / ".claude"
    settings_path = claude_dir / "settings.json"
    installed_path = claude_dir / "plugins" / "installed_plugins.json"
    if not settings_path.exists() or not installed_path.exists():
        return {}
    try:
        enabled = json.loads(_read_text(settings_path)).get("enabledPlugins", {})
        installed = json.loads(_read_text(installed_path)).get("plugins", {})
    except json.JSONDecodeError:
        log("warn", "[pi] Could not parse Claude plugin files, skipping plugins.")
        return None
    paths: dict[str, Path] = {}
    for key in (key for key, on in enabled.items() if on):
        records = installed.get(key) or [{}]
        path = Path(records[0].get("installPath", ""))
        if path.is_absolute() and path.is_dir():
            paths[key.split("@")[0]] = path
        else:
            log("warn", f"[pi] Plugin {key} is not installed, skipping.")
    return paths


def _claude_plugin_skill_dirs() -> list[str] | None:
    """Return the skill dirs of the enabled Claude plugins, or None if unreadable.

    Returns an empty list when the ``pi.claude_plugin_skills`` setting is off.
    """
    from .settings import configured

    if not configured("pi.claude_plugin_skills"):
        return []
    plugin_paths = _enabled_claude_plugin_paths()
    if plugin_paths is None:
        return None
    return [str(p / "skills") for p in plugin_paths.values() if (p / "skills").is_dir()]


def _sync_pi_skills(wanted: list[str], previous: list[str]) -> None:
    """Make pi's ``skills`` setting list exactly the managed dirs in ``wanted``.

    Entries the user added themselves are left alone.

    Args:
        wanted: Skill dirs llm-prompts now declares.
        previous: Skill dirs llm-prompts managed at the last install.
    """
    settings_path = _pi_agent_dir() / "settings.json"
    settings: dict[str, Any] = (
        json.loads(_read_text(settings_path)) if settings_path.exists() else {}
    )
    current: list[str] = settings.get("skills", [])
    stale = set(previous) - set(wanted)
    skills = [entry for entry in current if entry not in stale]
    skills.extend(path for path in wanted if path not in skills)
    if skills == current:
        return
    settings["skills"] = skills
    _write_text(settings_path, json.dumps(settings, indent=2) + "\n")
    log("success", f"[pi] Updated skills in {settings_path}.")


def _pi_extension_settings(fragments: list[Path]) -> list[str]:
    """Collect the ``extensions`` setting entries declared by every ``pi/settings.json`` fragment.

    A fragment whose ``extensions`` value is not a list declares none.
    """
    entries: list[str] = []
    for fragment in fragments:
        if fragment.is_file():
            declared = json.loads(_read_text(fragment)).get("extensions", [])
            if isinstance(declared, list):
                entries += declared
    return list(dict.fromkeys(entries))


def _sync_pi_extensions(
    wanted: list[str], owned: list[str], offered: list[str]
) -> tuple[list[str], list[str]]:
    """Offer each managed entry in ``wanted`` to pi's ``extensions`` setting once.

    An entry is added only at the first install that declares it, so a user who
    deletes it keeps it deleted. Entries the user added themselves are left alone.
    An owned entry llm-prompts no longer declares is removed, and the key goes once
    it is empty. A non-list ``extensions`` value is left as it is.

    Args:
        wanted: Extension entries llm-prompts now declares.
        owned: Entries llm-prompts added at earlier installs and still manages.
        offered: Entries offered at earlier installs.

    Returns:
        The entries llm-prompts now manages, and the entries offered so far.
    """
    settings_path = _pi_agent_dir() / "settings.json"
    settings: dict[str, Any] = (
        json.loads(_read_text(settings_path)) if settings_path.exists() else {}
    )
    current = settings.get("extensions", [])
    if not isinstance(current, list):
        return owned, offered
    stale = set(owned) - set(wanted)
    extensions = [entry for entry in current if entry not in stale]
    added = [e for e in wanted if e not in extensions and e not in offered]
    kept = [e for e in owned if e in extensions]
    extensions += added
    if extensions != current:
        if extensions:
            settings["extensions"] = extensions
        else:
            del settings["extensions"]
        _write_text(settings_path, json.dumps(settings, indent=2) + "\n")
        log("success", f"[pi] Updated extensions in {settings_path}.")
    return kept + added, list(wanted)


_PI_PERMISSION_ACTIONS = (("allow", "allow"), ("ask", "ask"), ("deny", "deny"))


def _claude_mcp_permissions() -> dict[str, str] | None:
    """Translate Claude's MCP permission rules into pi's ``mcp`` permission rules.

    Only rules for servers in pi's ``mcp.json`` are used. A server with Claude
    rules but no server-wide allow defaults to ``ask``, ahead of its tool rules.

    Returns:
        Ordered pi rules (last match wins), or None when Claude's settings are unparseable.
    """
    settings_path = user_home() / ".claude" / "settings.json"
    if not settings_path.exists():
        return {}
    try:
        permissions = json.loads(_read_text(settings_path)).get("permissions", {})
    except json.JSONDecodeError:
        log("warn", "[pi] Could not parse Claude settings, skipping MCP permissions.")
        return None
    pi_servers = sorted(
        _read_mcp_servers(_pi_agent_dir() / "mcp.json", "mcp.json"),
        key=len,
        reverse=True,
    )
    server_rules: dict[str, str] = {}
    tool_rules: dict[str, str] = {}
    for claude_list, action in _PI_PERMISSION_ACTIONS:
        for rule in permissions.get(claude_list, []):
            server = next(
                (s for s in pi_servers if rule.startswith(f"mcp__{s}__")), None
            )
            if server is None:
                continue
            tool = rule.removeprefix(f"mcp__{server}__")
            if tool == "*":
                server_rules[server] = action
            else:
                tool_rules[f"{server}:{tool}"] = action
    touched = {key.split(":", 1)[0] for key in tool_rules} | set(server_rules)
    defaults = {s: "ask" for s in sorted(touched) if s not in server_rules}
    return {**defaults, **server_rules, **tool_rules}


def _pi_permission_config() -> Path:
    """Return the pi-permission-system config path."""
    return _pi_agent_dir() / "extensions" / "pi-permission-system" / "config.json"


_PI_COMMIT_ALLOW = "git commit *"
_PI_COMMIT_ALLOW_OFFER = f"permission.bash.{_PI_COMMIT_ALLOW}"


def _fix_pi_permission_config(seed: dict[str, Any], offered: list[str]) -> list[str]:
    """Remove ``yoloMode``, and offer the seed's ``git commit *`` allow once.

    pi-permission-system 45 and later ignore ``yoloMode``. The allow goes right
    after the last ``git`` ask rule the seed ships, so a commit message holding
    ``push`` or ``-f`` does not prompt and the user's later rules still win.

    Args:
        seed: The shipped pi-permission-system config.
        offered: Dotted seed keys offered at earlier installs for this file.

    Returns:
        ``offered`` with the allow recorded once it was offered.
    """
    config_path = _pi_permission_config()
    try:
        text = _read_text(config_path)
        config = json.loads(text)
    except (FileNotFoundError, json.JSONDecodeError):
        return offered
    if not isinstance(config, dict):
        return offered
    changed = "yoloMode" in config
    config.pop("yoloMode", None)
    permission = config.get("permission")
    bash = permission.get("bash") if isinstance(permission, dict) else None
    seed_bash = seed.get("permission", {}).get("bash", {})
    if (
        isinstance(bash, dict)
        and seed_bash.get(_PI_COMMIT_ALLOW) == "allow"
        and _PI_COMMIT_ALLOW_OFFER not in offered
    ):
        offered = sorted({*offered, _PI_COMMIT_ALLOW_OFFER})
        seed_asks = {
            key
            for key, action in seed_bash.items()
            if key.startswith("git ") and action == "ask"
        }
        asks = [i for i, key in enumerate(bash) if key in seed_asks]
        if asks and _PI_COMMIT_ALLOW not in bash:
            items = list(bash.items())
            items.insert(asks[-1] + 1, (_PI_COMMIT_ALLOW, "allow"))
            config["permission"]["bash"] = dict(items)
            changed = True
    if changed:
        write_text_atomic(config_path, _dump_json_like(config, text))
    return offered


def _sync_pi_mcp_permissions(wanted: dict[str, str], previous: list[str]) -> None:
    """Make pi's ``mcp`` permission rules include exactly the managed ``wanted`` rules.

    Rules the user added themselves are left alone.

    Args:
        wanted: Rules llm-prompts now declares, in match order.
        previous: Rule keys llm-prompts managed at the last install.
    """
    config_path = _pi_permission_config()
    config: dict[str, Any] = (
        json.loads(_read_text(config_path)) if config_path.exists() else {}
    )
    current: dict[str, str] = config.get("permission", {}).get("mcp", {})
    kept = {k: v for k, v in current.items() if k not in previous and k not in wanted}
    rules = {**kept, **wanted}
    if rules == current and list(rules) == list(current):
        return
    permission = config.setdefault("permission", {})
    if rules:
        permission["mcp"] = rules
    else:
        permission.pop("mcp", None)
    write_text_atomic(config_path, json.dumps(config, indent=2) + "\n")
    log("success", f"[pi] Updated MCP permissions in {config_path}.")


_PI_MCP_KEYS = ("type", "command", "args", "env", "cwd", "url", "headers")


def _read_mcp_servers(path: Path, label: str) -> dict[str, Any]:
    """Read the ``mcpServers`` map from a JSON file, warning on a bad file."""
    if not path.exists():
        return {}
    try:
        servers: dict[str, Any] = json.loads(_read_text(path)).get("mcpServers", {})
    except json.JSONDecodeError:
        log("warn", f"[pi] Could not parse {label}, skipping MCP servers.")
        return {}
    return servers


def _pi_mcp_wrapper(fragments: list[Path]) -> list[str]:
    """Collect the command words declared by every ``pi/mcp-stdio-wrapper.json``.

    Args:
        fragments: Candidate fragment paths, core first, then overlays.

    Returns:
        Words that prefix a stdio server's command; the last fragment wins, and
        none is declared by default. A fragment that is unparsable, or not a
        non-empty list of strings, declares none and logs a warning.
    """
    wrapper: list[str] = []
    for fragment in fragments:
        if not fragment.is_file():
            continue
        try:
            words = json.loads(_read_text(fragment))
        except json.JSONDecodeError:
            words = None
        valid = (
            isinstance(words, list)
            and bool(words)
            and all(isinstance(word, str) for word in words)
        )
        if not valid:
            log(
                "warn",
                f"[pi] {fragment.name} is not a JSON list of command words, "
                "leaving MCP servers unwrapped.",
            )
        wrapper = words if valid else []
    return wrapper


def _wrapped_stdio_server(entry: dict[str, Any], wrapper: list[str]) -> dict[str, Any]:
    """Return the entry run through the wrapper, unless it is remote, already wrapped (same executable and argument prefix) or the wrapper is missing."""
    command = entry.get("command")
    args = entry.get("args", [])
    if (
        not wrapper
        or not command
        or (
            Path(command).name == Path(wrapper[0]).name
            and args[: len(wrapper) - 1] == wrapper[1:]
        )
        or not shutil.which(wrapper[0])
    ):
        return entry
    return {**entry, "command": wrapper[0], "args": [*wrapper[1:], command, *args]}


def _pi_mcp_entry(entry: dict[str, Any], wrapper: list[str]) -> dict[str, Any] | None:
    """Return the pi entry for a Claude server, or None where pi cannot run it."""
    if entry.get("type") == "sse" or not (entry.get("command") or entry.get("url")):
        return None
    return _wrapped_stdio_server(
        {k: entry[k] for k in _PI_MCP_KEYS if k in entry}, wrapper
    )


def _sync_pi_mcp_servers(wrapper: list[str]) -> None:
    """Add the MCP servers from Claude's user config and enabled plugins that pi's lacks.

    Existing pi entries are never changed, and Claude's user config wins over
    plugins. Servers pi cannot run are skipped. An installed pi extension that
    registers a server owns it: the sync skips it, and removes an existing pi
    entry only when it equals what the sync would write. Any other entry of that
    name is kept and named in a warning. Stdio servers run through the overlay's
    wrapper command when it is on PATH. Only server names are logged, since
    entries may hold secrets.
    """
    mcp_path = _pi_agent_dir() / "mcp.json"
    config: dict[str, Any] = (
        json.loads(_read_text(mcp_path)) if mcp_path.exists() else {}
    )
    servers: dict[str, Any] = config.setdefault("mcpServers", {})
    registered = _pi_extension_mcp_names(_pi_agent_dir())
    claude: dict[str, dict[str, Any]] = {}
    for _, source in _claude_mcp_sources():
        for name, entry in source.items():
            if pi_entry := _pi_mcp_entry(entry, wrapper):
                claude.setdefault(name, pi_entry)
            elif name not in servers and name not in registered:
                log("warn", f"[pi] Skipping unsupported MCP server {name}.")
    added = []
    removed = []
    for name, pi_entry in claude.items():
        if name in registered and servers.get(name) == pi_entry:
            del servers[name]
            removed.append(name)
        elif name not in servers and name not in registered:
            servers[name] = pi_entry
            added.append(name)
    for name in sorted(registered & servers.keys()):
        log(
            "warn",
            f"[pi] MCP server {name} in {mcp_path} overrides the one a pi "
            "extension registers. Remove it there.",
        )
    if not (added or removed):
        return
    mcp_path.parent.mkdir(parents=True, exist_ok=True)
    _write_text(mcp_path, json.dumps(config, indent=2) + "\n")
    if added:
        log("success", f"[pi] Added MCP servers {', '.join(added)} to {mcp_path}.")
    if removed:
        log(
            "success",
            f"[pi] Removed MCP servers {', '.join(removed)} from {mcp_path}, "
            "as a pi extension registers them.",
        )


def try_install_hooks_pi() -> bool:
    """Write the cline-hooks bridge extension for pi if available.

    Returns:
        Whether the bridge install ran and failed.
    """
    binary = user_binary("cline-hook")
    if not binary:
        log(
            "debug",
            "cline-hook not found in the user-wide install, skipping Pi hook injection.",
        )
        return False
    if _run_tool([binary, "install", "pi"], env=_pi_env()):
        log("error", "[pi] `cline-hook install pi` failed.")
        return True
    return False


def try_allow_update_claude_code() -> None:
    """Add Bash(llm-prompts update *) to Claude Code permissions.allow."""
    import json

    settings_path = user_home() / ".claude" / "settings.json"
    if not settings_path.exists():
        return
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    allow: list[str] = settings.setdefault("permissions", {}).setdefault("allow", [])
    rule = "Bash(llm-prompts update *)"
    if rule not in allow:
        allow.append(rule)
        settings_path.write_text(
            json.dumps(settings, indent=2) + "\n", encoding="utf-8"
        )
        log("success", "Added Bash(llm-prompts update *) to Claude Code permissions.")


_TASK_TOOLS_ENV = "CLAUDE_CODE_ENABLE_TODO_TOOLS"


def try_enable_task_tools_claude_code() -> None:
    """Set CLAUDE_CODE_ENABLE_TODO_TOOLS=1 in Claude Code settings unless already set."""
    settings_path = user_home() / ".claude" / "settings.json"
    try:
        settings = (
            json.loads(_read_text(settings_path)) if settings_path.exists() else {}
        )
    except json.JSONDecodeError:
        log("warn", "Could not parse Claude settings, skipping task tools env.")
        return
    env: dict[str, str] = settings.setdefault("env", {})
    if _TASK_TOOLS_ENV not in env:
        env[_TASK_TOOLS_ENV] = "1"
        try:
            write_text_atomic(settings_path, json.dumps(settings, indent=2) + "\n")
        except OSError as error:
            log("warn", f"Could not set {_TASK_TOOLS_ENV} in {settings_path}: {error}")
            return
        log("success", f"Set {_TASK_TOOLS_ENV}=1 in Claude Code settings.")


_PERMISSION_LISTS = ("deny", "ask", "allow")


def _claude_default_permissions(prompt_dirs: Sequence[Path]) -> dict[str, list[str]]:
    """Collect the permission defaults declared by every ``claude-code/permissions.json``.

    Args:
        prompt_dirs: Core prompts directory, then overlay prompts directories.

    Returns:
        Rules by list name, each rule in one list only: the strictest list that
        declares it, in the order ``deny``, ``ask``, ``allow``.
    """
    declared = [
        json.loads(_read_text(fragment))
        for base in prompt_dirs
        if (fragment := base / "claude-code" / "permissions.json").is_file()
    ]
    defaults: dict[str, list[str]] = {name: [] for name in _PERMISSION_LISTS}
    taken: set[str] = set()
    for name, rules in defaults.items():
        for fragment_rules in (d.get(name, []) for d in declared):
            rules.extend(r for r in dict.fromkeys(fragment_rules) if r not in taken)
            taken.update(rules)
    return defaults


def _text_digest(text: str) -> str:
    """Return the SHA-256 hex digest of ``text``."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _settled_claude_permissions(
    state: "ClaudePermissionState | None", text: str | None
) -> dict[str, list[str]]:
    """Return the rules llm-prompts owns in a settings file.

    A pending rule counts as owned only when the file's content is exactly what
    the interrupted run was about to write.

    Args:
        state: Rules the manifest records for the file.
        text: Current content of the file, or None when it is missing.
    """
    owned = state["owned"] if state else {}
    committed = (
        state is not None
        and text is not None
        and state.get("digest") == _text_digest(text)
    )
    pending = state["pending"] if committed and state else {}
    return {
        name: [*owned.get(name, []), *pending.get(name, [])]
        for name in _PERMISSION_LISTS
    }


def _with_claude_state(
    states: "dict[str, ClaudePermissionState]",
    path: str,
    owned: dict[str, list[str]],
    pending: dict[str, list[str]] | None = None,
    digest: str = "",
) -> "dict[str, ClaudePermissionState]":
    """Return ``states`` with one settings file's rules replaced, dropping a file with none.

    Args:
        states: Rules the manifest records, by resolved settings path.
        path: Resolved settings path to replace.
        owned: Rules llm-prompts owns in the file.
        pending: Rules about to be written.
        digest: Digest of the content the file holds once the pending rules are written.
    """
    state: ClaudePermissionState = {
        "owned": {name: rules for name, rules in owned.items() if rules},
        "pending": {name: rules for name, rules in (pending or {}).items() if rules},
    }
    if state["pending"]:
        state["digest"] = digest
    others = {key: value for key, value in states.items() if key != path}
    return {**others, path: state} if state["owned"] or state["pending"] else others


def _seed_claude_permissions(
    prompt_dirs: Sequence[Path], previous: "dict[str, ClaudePermissionState] | None"
) -> "dict[str, ClaudePermissionState] | None":
    """Add the default permission rules that Claude Code settings lack.

    A rule the user already lists in any of the three lists is left alone. A rule
    added by an earlier run is not added again, in any list, so a rule the user
    removed stays gone. The manifest lists new rules as pending, with the digest
    of the content about to be written, before the settings file changes, and as
    owned after. A later run owns a pending rule only when the file still has
    that content, so a rule the user adds after an interrupted run is never claimed.

    Args:
        prompt_dirs: Core prompts directory, then overlay prompts directories.
        previous: Rules the manifest records, by resolved settings path.

    Returns:
        The rules llm-prompts manages, by resolved settings path, or ``previous``
        when the settings could not be read.
    """
    from .manifest import record_claude_permissions

    settings_path = (user_home() / ".claude" / "settings.json").resolve()
    key = str(settings_path)
    states = previous or {}
    text = _read_text(settings_path) if settings_path.exists() else None
    try:
        settings = json.loads(text) if text is not None else {}
    except json.JSONDecodeError:
        log("warn", "Could not parse Claude settings, skipping default permissions.")
        return previous
    permissions: dict[str, list[str]] = settings.setdefault("permissions", {})
    owned = _settled_claude_permissions(states.get(key), text)
    settled = _with_claude_state(states, key, owned)
    known = {
        rule for lists in (permissions, owned) for r in lists.values() for rule in r
    }
    new: dict[str, list[str]] = {name: [] for name in _PERMISSION_LISTS}
    for name, rules in _claude_default_permissions(prompt_dirs).items():
        for rule in rules:
            if rule not in known:
                new[name].append(rule)
    if not any(new.values()):
        return settled or None
    for name, rules in new.items():
        if rules:
            permissions.setdefault(name, []).extend(rules)
    written = json.dumps(settings, indent=2) + "\n"
    record_claude_permissions(
        _with_claude_state(states, key, owned, new, _text_digest(written))
    )
    try:
        write_text_atomic(settings_path, written)
    except OSError as error:
        log("warn", f"Could not seed permissions in {settings_path}: {error}")
        record_claude_permissions(settled or None)
        return settled or None
    log("success", "Added default permissions to Claude Code settings.")
    added = {name: [*owned[name], *new[name]] for name in _PERMISSION_LISTS}
    final = _with_claude_state(states, key, added)
    record_claude_permissions(final)
    return final


def _memory_service_exists() -> bool:
    """Check whether the mcp-memory background service is installed."""
    return services().memory_unit.exists()


def _install_memory(agent: str, label: str, kiro_agent_config: str = "") -> None:
    """Add mcp-memory to an agent, set up its service if needed, and record both.

    Args:
        agent: The mcp-memory agent name.
        label: The agent's display name.
        kiro_agent_config: The Kiro agent JSON to patch, for Kiro.
    """
    from .manifest import record_memory

    binary = user_binary("mcp-memory")
    if not binary:
        log("debug", f"mcp-memory not found on PATH, skipping {label} MCP setup.")
        return
    installed = not _run_tool(
        [binary, "install", agent, *([kiro_agent_config] if kiro_agent_config else [])]
    )
    created = not _memory_service_exists() and not _run_tool([binary, "setup-service"])
    if installed or created:
        record_memory(
            agent, kiro_agent_config=kiro_agent_config, service_created=created
        )


def try_install_memory(agent_config_path: str) -> None:
    """Patch Kiro agent config with memory MCP server and set up service if needed.

    Args:
        agent_config_path: Agent JSON to patch with memory server and @memory allowedTools.
    """
    _install_memory("kiro", "Kiro", agent_config_path)


def try_install_memory_claude_code() -> None:
    """Add mcp-memory to Claude Code if available."""
    _install_memory("claude-code", "Claude Code")


def try_install_memory_codex() -> None:
    """Add mcp-memory to Codex if available."""
    _install_memory("codex", "Codex")


def try_install_memory_antigravity() -> None:
    """Add mcp-memory to Antigravity if available."""
    _install_memory("antigravity", "Antigravity")


def try_install_memory_opencode() -> None:
    """Add mcp-memory to opencode if available."""
    _install_memory("opencode", "opencode")


def try_install_memory_pi() -> None:
    """Add mcp-memory to pi's MCP config if available."""
    _install_memory("pi", "Pi")


def _carry_forward(
    agent_name: str,
    dest: Path,
    label: str,
    previous_manifest: "dict[str, AgentManifest]",
    quiet: bool = False,
) -> bool:
    """Decide whether a size-guard-skipped destination stays managed.

    Args:
        agent_name: Agent the destination belongs to.
        dest: Destination path that was skipped.
        label: Human-readable label for the skipped prompt.
        previous_manifest: The manifest from the previous installation.
        quiet: Whether to omit the size guard warnings.

    Returns:
        Whether ``dest`` was installed last time and should stay managed.
    """
    previous_files = set(previous_manifest.get(agent_name, {}).get("files", []))
    if quiet:
        return str(dest) in previous_files
    if str(dest) in previous_files:
        log("warn", f"[{agent_name}] Kept previous {label}: size guard violation")
        return True
    log("warn", f"[{agent_name}] Not installed {label}: size guard violation")
    return False


def _cleanup_stale(
    agent_name: str,
    current_files: list[str],
    previous_manifest: "dict[str, AgentManifest]",
) -> None:
    """Remove files that were previously installed but are no longer managed.

    Rules now joined into the agent's single rules file are left out of the
    change summary.

    Args:
        agent_name: Agent whose stale files to remove.
        current_files: Currently installed file paths for this agent.
        previous_manifest: The manifest from the previous installation.
    """
    from .manifest import read_rendered_rule

    rules_dir = _get_dirs().get(agent_name, {}).get("rules")
    previous_entry = previous_manifest.get(agent_name, {})
    previous_files = set(previous_entry.get("files", []))
    current_set = set(current_files)
    stale = previous_files - current_set

    for filepath in sorted(stale):
        path = Path(filepath)
        if path.is_symlink() or path.is_file():
            path.unlink()
            log("debug", f"[{agent_name}] Removed stale file: {path.name}")
            if (
                path.parent != rules_dir
                or read_rendered_rule(agent_name, path.name) is None
            ):
                _record_change("Removed", "stale files", path.name)
        elif path.is_dir():
            shutil.rmtree(path)
            log("debug", f"[{agent_name}] Removed stale directory: {path.name}")
            _record_change("Removed", "stale files", path.name)


def _remove_empty_dir(path: Path) -> None:
    """Remove a directory when it exists and holds nothing.

    Args:
        path: Directory to remove.
    """
    if path.is_dir() and not any(path.iterdir()):
        path.rmdir()


def _remove_manifest_files(agent_name: str, files: list[str]) -> None:
    """Remove files that were installed for an agent.

    Args:
        agent_name: Agent whose files to remove.
        files: Installed file paths to remove.
    """
    for filepath in files:
        path = Path(filepath)
        if path.is_symlink() or path.is_file():
            path.unlink()
            log("info", f"[{agent_name}] Removed file: {path.name}")
        elif path.is_dir():
            shutil.rmtree(path)
            log("info", f"[{agent_name}] Removed directory: {path.name}")


def _remove_cline_symlinks() -> None:
    """Remove the Cline rules and workflows directory symlinks older versions created."""
    for dest in _get_cline_symlinks():
        if dest.is_symlink():
            dest.unlink()
            log("info", f"[cline] Removed symlink: {dest}")


def _unpatch_kiro_agent_config(agent_config_path: str) -> None:
    """Remove llm-prompts resource entries from a Kiro agent config.

    Args:
        agent_config_path: Path to the agent JSON file to unpatch.
    """
    config_path = Path(agent_config_path)
    if not config_path.exists():
        return

    config = json.loads(config_path.read_text(encoding="utf-8"))
    existing: list[str] = config.get("resources", [])
    to_remove = set(_kiro_resources())
    filtered = [r for r in existing if r not in to_remove]

    if filtered != existing:
        config["resources"] = filtered
        config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        removed = len(existing) - len(filtered)
        log("success", f"Removed {removed} resource(s) from {config_path}.")


def _disallow_update_claude_code() -> None:
    """Remove Bash(llm-prompts update *) from Claude Code permissions.allow."""
    settings_path = user_home() / ".claude" / "settings.json"
    if not settings_path.exists():
        return
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        log("warn", "Could not parse Claude settings, keeping the update permission.")
        return
    allow: list[str] = settings.get("permissions", {}).get("allow", [])
    rule = "Bash(llm-prompts update *)"
    if rule in allow:
        allow.remove(rule)
        settings_path.write_text(
            json.dumps(settings, indent=2) + "\n", encoding="utf-8"
        )
        log(
            "success",
            "Removed Bash(llm-prompts update *) from Claude Code permissions.",
        )


def _remove_claude_permissions(
    states: "dict[str, ClaudePermissionState] | None",
) -> "dict[str, ClaudePermissionState]":
    """Remove the permission rules llm-prompts added from each Claude Code settings file.

    A file that is now a symlink, sits behind one, or cannot be read, parsed or
    written is left alone.

    Args:
        states: Rules the manifest records, by resolved settings path.

    Returns:
        The records of the files that could not be cleaned, to retry later.
    """
    failed: dict[str, ClaudePermissionState] = {}
    for path_text, state in (states or {}).items():
        settings_path = Path(path_text)
        if not settings_path.exists() and not settings_path.is_symlink():
            continue
        if settings_path.resolve() != settings_path or not settings_path.is_file():
            log(
                "warn",
                f"{settings_path} is no longer a plain file, keeping default permissions.",
            )
            failed[path_text] = state
            continue
        try:
            text = _read_text(settings_path)
            settings = json.loads(text)
            permissions: dict[str, list[str]] = settings.get("permissions", {})
            owned = _settled_claude_permissions(state, text)
            removed = False
            for name, rules in owned.items():
                kept = [r for r in permissions.get(name, []) if r not in rules]
                if len(kept) != len(permissions.get(name, [])):
                    permissions[name] = kept
                    removed = True
            if removed:
                write_text_atomic(settings_path, json.dumps(settings, indent=2) + "\n")
                log("success", f"Removed default permissions from {settings_path}.")
        except (OSError, json.JSONDecodeError) as error:
            log(
                "warn", f"Could not clean {settings_path}: {error}. Keeping its record."
            )
            failed[path_text] = state
    return failed


_HOOK_AGENTS = ("claude-code", "antigravity", "opencode", "pi")
_MEMORY_TEARDOWN_OPTIONS = ("--agent", "--keep-service")


def _run_teardown(
    tool: str,
    subcommand: list[str],
    args: Sequence[str] = (),
    *,
    needs: tuple[str, ...] = (),
    env: dict[str, str] | None = None,
) -> bool:
    """Run a companion tool's teardown command where its user-wide install has it.

    Args:
        tool: The companion tool's executable name.
        subcommand: The teardown subcommand words.
        args: Arguments passed after the subcommand.
        needs: Options the subcommand's help must list for it to run.
        env: Environment for the command, or None to inherit.

    Returns:
        Whether the command ran and succeeded.
    """
    binary = user_binary(tool)
    if not binary:
        return False
    probe = subprocess.run(
        [binary, *subcommand, "--help"], check=False, capture_output=True, text=True
    )
    retry = f"Update {tool}, then run `{shlex.join([tool, *subcommand, *args])}`."
    if probe.returncode:
        log(
            "warn",
            f"{tool} has no `{shlex.join(subcommand)}` command, skipped it. {retry}",
        )
        return False
    missing = [
        option
        for option in needs
        if not re.search(rf"(?<![\w-]){re.escape(option)}(?![\w-])", probe.stdout)
    ]
    if missing:
        log(
            "warn",
            f"{tool} {shlex.join(subcommand)} lacks {', '.join(missing)}, skipped it."
            f" {retry}",
        )
        return False
    returncode = _run_tool([binary, *subcommand, *args], env=env)
    if returncode:
        log(
            "error",
            f"`{tool} {shlex.join(subcommand)}` failed with exit code {returncode}.",
        )
    return not returncode


def _teardown_memory(remaining: "Mapping[str, AgentManifest]") -> None:
    """Remove the memory setup of the agents and Kiro configs no longer installed."""
    from .manifest import read_memory_record, write_memory_record

    record = read_memory_record()
    kept_configs = {
        e["agent_config"] for e in remaining.values() if "agent_config" in e
    } & set(record["kiro_agent_configs"])
    configs = sorted(set(record["kiro_agent_configs"]) - kept_configs)
    agents = sorted(set(record["agents"]) - set(remaining) - {"kiro"})
    agents += ["kiro"] if configs else []
    if not agents:
        return
    kept_agents = set(record["agents"]) - set(agents) - {"kiro"}
    kept_agents |= {"kiro"} if kept_configs else set()
    remove_service = record["service_created"] and not kept_agents
    args = [
        *(word for agent in agents for word in ("--agent", agent)),
        *(word for config in configs for word in ("--kiro-agent-config", config)),
        *([] if remove_service else ["--keep-service"]),
    ]
    if _run_teardown("mcp-memory", ["teardown"], args, needs=_MEMORY_TEARDOWN_OPTIONS):
        write_memory_record(
            {
                "agents": sorted(kept_agents),
                "kiro_agent_configs": sorted(kept_configs),
                "service_created": record["service_created"] and not remove_service,
            }
        )


def uninstall(agent_names: list[str] | None = None, *, verbose: bool = False) -> None:
    """Reverse an installation, removing installed files and manifest entries.

    Args:
        agent_names: Agents to uninstall. None means all installed agents.
        verbose: Show debug-level output.
    """
    console._verbose = verbose
    from .manifest import (
        delete_agent,
        delete_rendered_rules,
        read_manifest,
    )

    manifest = read_manifest()
    targets = agent_names or list(manifest)
    kept = {
        path
        for name, entry in manifest.items()
        if name not in targets
        for path in entry.get("files", [])
    }
    for name in targets:
        entry = manifest.get(name)
        if entry is None:
            log("warn", f"[{name}] not installed; nothing to remove.")
            continue
        _remove_manifest_files(
            name, [path for path in entry.get("files", []) if path not in kept]
        )
        delete_rendered_rules(name)
        if name == "cline":
            _remove_cline_symlinks()
        if name in _HOOK_AGENTS:
            _run_teardown(
                "cline-hook",
                ["uninstall", name],
                env=_pi_env() if name == "pi" else None,
            )
        agent_config = entry.get("agent_config")
        if agent_config:
            _unpatch_kiro_agent_config(agent_config)
            _run_teardown("cline-hook", ["uninstall", "kiro"], [agent_config])
        if name == "claude-code":
            unclean = _remove_claude_permissions(entry.get("claude_permissions"))
            settings_link = user_home() / ".claude" / "settings.json"
            if not {str(settings_link), str(settings_link.resolve())} & set(unclean):
                _disallow_update_claude_code()
        if name == "pi":
            _remove_empty_dir(_pi_rules_dir())
            owned = set(entry.get("pi_installed_packages", []))
            for package in sorted(_remove_owned_pi_packages(owned, set())):
                log(
                    "warn", f"[pi] Run `pi remove npm:{package}` to finish removing it."
                )
            _sync_pi_packages({}, entry.get("packages", []))
            _sync_pi_skills([], entry.get("skills", []))
            _sync_pi_extensions([], entry.get("pi_extensions", []), [])
            _sync_pi_mcp_permissions({}, entry.get("mcp_permissions", []))
        delete_agent(
            name, claude_permissions=unclean if name == "claude-code" else None
        )
        if name == "claude-code" and unclean:
            log("warn", "[claude-code] Fix the settings file, then uninstall again.")
        log("success", f"[{name}] Uninstalled.")
    _teardown_memory(read_manifest())


@contextlib.contextmanager
def _isolated(
    tool: str, active_targets: list[str], failed_tools: set[str]
) -> Iterator[None]:
    """Log an error from one tool's install step and leave that tool out of the rest of the run."""
    try:
        with _target_scope(tool):
            yield
    except Exception as error:
        log("error", f"[{tool}] Install failed: {error}")
        failed_tools.add(tool)
        if tool in active_targets:
            active_targets.remove(tool)


def _installed_overlay_paths() -> list[Path] | None:
    """Return the prompts directory of every overlay in the installed tool env, read from metadata alone.

    Returns:
        The directories, or None where the env cannot be read reliably: no
        config, an owner source that is not a local path, no env, not exactly
        one site-packages, or broken metadata.
    """
    try:
        owner = _load_config()[0]
        if not _is_local_path(str(owner["source"])):
            return None
        env = _uv_tools_dir() / package_name(owner)
        sites = [*env.glob("lib/python*/site-packages"), *env.glob("Lib/site-packages")]
        if len(sites) != 1:
            return None
        paths: list[Path] = []
        for dist in distributions(path=[str(sites[0])]):
            for entry in dist.entry_points:
                if entry.group != "llm_prompts":
                    continue
                prompts = _dist_prompts_dir(dist, entry.value) or (
                    sites[0] / entry.value / "prompts"
                )
                if not prompts.is_dir():
                    return None
                paths.append(prompts)
    except (ExitReason, KeyError, IndexError, OSError, ValueError):
        return None
    return paths


def _running_overlays_resolve() -> bool:
    """Return whether every overlay the running env declares has an existing prompts directory."""
    from importlib.metadata import entry_points

    resolved = True
    for entry in entry_points(group="llm_prompts"):
        try:
            if not prompts_dir(entry.value).is_dir():
                log("error", f"[overlay] '{entry.name}' path does not exist.")
                resolved = False
        except Exception as e:
            log("error", f"[overlay] Failed to load '{entry.name}': {e}")
            resolved = False
    return resolved


def _install_extension_only(
    only: Path,
    targets: Collection[str],
    previous_manifest: "dict[str, AgentManifest]",
    root_dir: Path,
    overlay_dirs: Iterable[Path],
) -> InstallFailure | None:
    """Rewrite one managed pi extension, touching nothing else.

    The write happens only where ``only`` is the source an install would use,
    judged by the running env's overlays and the installed env's, and the
    destination is an extension llm-prompts installed. Anything else is refused.
    """
    name = only.name

    def refuse(reason: str) -> InstallFailure:
        log("error", f"[pi] Cannot reinstall {name} alone: {reason}")
        return "install_failed"

    if "pi" not in targets:
        return refuse("pi is not an installed agent.")
    dest = _pi_agent_dir() / "extensions" / name
    if dest.is_dir() != only.is_dir() or str(dest) not in previous_manifest.get(
        "pi", {}
    ).get("files", []):
        return refuse(f"{dest} is not an extension installed by llm-prompts.")
    if not _running_overlays_resolve():
        return refuse("an overlay of the running llm-prompts could not be resolved.")
    with contextlib.suppress(ExitReason, KeyError, IndexError):
        if _extract_git_url(str(_load_config()[0]["source"])):
            return refuse(
                "the llm-prompts source is a git URL. "
                "Run `llm-prompts update` to move it to a clone."
            )
    installed_overlays = _installed_overlay_paths()
    if installed_overlays is None:
        return refuse("the installed llm-prompts env could not be read.")
    winner = _pi_extension_sources(
        d / "pi" / "extensions"
        for d in dict.fromkeys([root_dir, *overlay_dirs, *installed_overlays])
    ).get(name)
    if winner is None or winner.resolve() != only.resolve():
        return refuse(
            f"{winner or 'no source'} is the source an install would use. "
            "The core checkout the installed tool was set up from is not consulted."
        )
    with _target_scope("pi"):
        if only.is_dir():
            shutil.rmtree(dest)
            shutil.copytree(only, dest)
            _record_change("Updated", "files", name)
        else:
            _write_if_changed(dest, _read_text(only), f"[pi] extension {name}")
    _log_changes()
    return None


def main(
    agent_names: list[str] | None = None,
    *,
    verbose: bool = False,
    size_baseline: dict[Path, str] | None = None,
    only: Path | None = None,
    root: Path | None = None,
) -> InstallFailure | InstallFailed | None:
    """Run the installation workflow.

    Args:
        agent_names: Agents to install for. None means all.
        verbose: Show debug-level output.
        size_baseline: A `size_guard.snapshot_sources` taken before pulling
            sources; violations in files changed since then only warn.
        only: Source file or extension directory to reinstall alone; every other prompt is left
            untouched and the manifest keeps its previous files.
        root: Directory to install under instead of the home directory.

    Returns:
        Why the install did not fully succeed, or None when it did.
    """
    console._verbose = verbose
    _changes.clear()
    if root is not None:
        set_root(root)
    clear_read_cache()
    root_dir = prompts_dir("llm_prompts")
    dirs = _get_dirs()

    overlay_dirs = _discover_overlay_paths()
    _validate_rule_conditions(root_dir, overlay_dirs)
    trusted = _running_as_installed_tool()
    if not trusted and only is None:
        log(
            "warn",
            f"Not running as the installed llm-prompts (python at {sys.prefix}). "
            "Skipped stale-file and package cleanup. "
            "Run the installed llm-prompts to remove them.",
        )

    from .manifest import read_manifest
    from .size_guard import check as run_size_check
    from .size_guard import (
        check_source,
        format_report,
        parked_state_lines,
        resolve_skip_set,
        split_by_change,
    )

    previous_manifest = read_manifest()
    if only is not None and (only.suffix == ".ts" or only.is_dir()):
        return _install_extension_only(
            only,
            agent_names or list(AGENT_CLASSES),
            previous_manifest,
            root_dir,
            overlay_dirs,
        )
    all_skipped: frozenset[Path] = frozenset()
    size_failed = False
    pi_failed_sources: list[str] = []
    frozen_agents: frozenset[str] = frozenset()
    skip_by_agent: dict[str, Container[Path]]
    if only is not None:
        result = check_source(only, _read_text(only))
        if not result.passed:
            for line in result.report.splitlines():
                log("error", line)
            size_failed = True
        skip = _AllExcept(frozenset() if size_failed else frozenset({only.resolve()}))
        skip_by_agent = dict.fromkeys(AGENT_CLASSES, skip)
    else:
        size_result = run_size_check([root_dir, *overlay_dirs])
        if size_result.declaration_errors:
            for line in format_report([], size_result.declaration_errors).splitlines():
                log("error", line)
            raise ExitReason("invalid_size_declarations")
        blocking, pulled = split_by_change(size_result.violations, size_baseline)
        skip_sets, frozen_agents = resolve_skip_set(blocking)
        skip_by_agent = dict(skip_sets)
        all_skipped = frozenset().union(*skip_sets.values())
        if blocking:
            for line in format_report(blocking).splitlines():
                log("error", line)
        for name in sorted(frozen_agents):
            log("error", f"[{name}] Frozen: collection_bytes size guard violation")
        if pulled:
            for line in format_report(pulled).splitlines():
                log("warn", line)
            log(
                "warn",
                "Installing anyway as these changed in this update; run "
                "`llm-prompts check` once they pass.",
            )
        for line in parked_state_lines(size_result.artifacts):
            log("debug", line)
        for line in size_result.stale:
            log("warn", line)

    all_agents: dict[str, _Agent] = {
        name: agent_class(name=name, root_dir=root_dir, dirs=dirs)
        for name, agent_class in AGENT_CLASSES.items()
    }
    targets = agent_names or list(all_agents)

    installed_files: dict[str, list[str]] = {name: [] for name in targets}
    for name in frozen_agents & set(targets):
        installed_files[name] = list(previous_manifest.get(name, {}).get("files", []))
    active_targets = [name for name in targets if name not in frozen_agents]
    failed_tools: set[str] = set()
    isolated = partial(
        _isolated, active_targets=active_targets, failed_tools=failed_tools
    )

    from .plugins import (
        _load_plugins,
        _stringify_override,
        _validate_plugins,
        discover_agents,
        discover_skills,
        ensure_cloned,
    )

    plugins = _load_plugins()
    plugin_errors = _validate_plugins(plugins)
    if plugin_errors:
        for err in plugin_errors:
            log("error", err)
        raise ExitReason("invalid_plugins")

    plugin_skill_pairs: list[tuple[str, Path, dict[str, str]]] = []
    plugin_agent_files: list[Path] = []
    for plugin in plugins:
        checkout = ensure_cloned(plugin)
        if checkout is None:
            continue
        plugin_agent_files.extend(discover_agents(checkout))
        overrides_by_skill: dict[str, dict[str, Any]] = (
            plugin.get("frontmatter_overrides") or {}
        )
        for name, src in discover_skills(checkout, plugin.get("skills")):
            overrides = {
                key: _stringify_override(value)
                for key, value in overrides_by_skill.get(name, {}).items()
            }
            plugin_skill_pairs.append((name, src, overrides))

    review_targets: list[str] = []
    for skill_agent in (
        "kiro",
        "claude-code",
        "codex",
        "antigravity",
        "opencode",
        "pi",
    ):
        if skill_agent not in active_targets:
            continue
        skills_parent = _skills_parent(dirs, skill_agent)
        skill_dirs = [
            *(d / "shared" / "skills" for d in overlay_dirs),
            root_dir / "shared" / "skills",
            root_dir / skill_agent / "skills",
            *(d / skill_agent / "skills" for d in overlay_dirs),
        ]
        with _target_scope(skill_agent):
            managed = _install_skills(
                skill_dirs,
                skills_parent,
                skill_agent,
                all_agents[skill_agent].vars_path(),
                skip_by_agent.get(skill_agent, frozenset()),
                previous_manifest,
            )
            plugin_managed = _install_plugin_skills(
                plugin_skill_pairs, skills_parent, skill_agent, managed
            )
        managed |= plugin_managed
        if skill_agent == "claude-code":
            managed |= _install_claude_mods(
                [
                    root_dir / "claude-code" / "mods",
                    *(d / "claude-code" / "mods" for d in overlay_dirs),
                ],
                skills_parent / "skills",
                set(previous_manifest.get("claude-code", {}).get("files", [])),
                root_dir / "pi" / "extensions" / _SHARED_CORE_DIR,
            )
        _check_unmanaged(
            skills_parent / "skills", managed, f"{skill_agent} skills", is_dir=True
        )
        skills_dir = skills_parent / "skills"
        installed_files[skill_agent].extend(str(skills_dir / s) for s in managed)
        if _CODEX_REVIEW_SKILL in managed and skill_agent != "pi":
            review_targets.append(skill_agent)

    pi_bundle: _PiRuleBundle | None = None
    pi_bundle_held = False
    if "pi" in active_targets:
        with isolated("pi"):
            pi_bundle = _PiRuleBundle.build(
                all_agents["pi"],
                overlay_dirs,
                skip_by_agent.get("pi", frozenset()),
                previous_manifest,
            )
            if pi_bundle.selector_errors:
                raise ValueError("; ".join(m for _, m in pi_bundle.selector_errors))
            for _, message in pi_bundle.failures:
                log("error", message)
            for name in pi_bundle.held_back:
                log(
                    "warn",
                    f"[pi] Kept previous rule bundle: rules/{name} skipped with no cached copy",
                )
            pi_bundle_held = bool(pi_bundle.held_back)
            if not pi_bundle_held:
                rule_files = _install_pi_rule_files(pi_bundle, _pi_rules_dir())
                pi_bundle_held = len(rule_files) != len(pi_bundle.texts)
                installed_files["pi"].extend(
                    str(_pi_rules_dir() / f) for f in rule_files
                )
    pi_agents_md = dirs["pi"]["rules"] / _PiAgent.AGENTS_MD
    previous_pi_bundle = _previous_pi_bundle_files(
        previous_manifest, dirs["pi"]["agents"], pi_agents_md
    )
    if pi_bundle_held:
        installed_files["pi"].extend(
            f for f in previous_pi_bundle if Path(f).parent == _pi_rules_dir()
        )

    pi_packages: list[str] | None = previous_manifest.get("pi", {}).get("packages")
    pi_installed_packages: list[str] | None = previous_manifest.get("pi", {}).get(
        "pi_installed_packages"
    )
    pi_seeded_keys = previous_manifest.get("pi", {}).get("pi_seeded_keys")
    pi_extensions: list[str] | None = previous_manifest.get("pi", {}).get(
        "pi_extensions"
    )
    pi_offered_extensions: list[str] | None = previous_manifest.get("pi", {}).get(
        "pi_offered_extensions"
    )
    if "pi" in active_targets:
        with isolated("pi"):
            pi_fragments = [root_dir / "pi" / "settings.json"] + [
                d / "pi" / "settings.json" for d in overlay_dirs
            ]
            pi_entries = _pi_packages(pi_fragments)
            pi_packages = list(pi_entries)
            previous_packages = previous_manifest.get("pi", {}).get("packages", [])
            wanted_names = _npm_names(pi_packages)
            held_packages = (
                []
                if trusted
                else [
                    s
                    for s in previous_packages
                    if not _npm_names([s]) & wanted_names and s not in pi_entries
                ]
            )
            wanted_names |= _npm_names(held_packages)
            previous_owned = set(
                previous_manifest.get("pi", {}).get("pi_installed_packages", [])
            )
            retained = _remove_owned_pi_packages(previous_owned, wanted_names)
            added = _sync_pi_packages(
                pi_entries,
                [s for s in previous_packages if s not in held_packages],
                _pi_defaults(pi_fragments),
            )
            pi_failed_sources, newly_owned = _install_pi_packages(pi_packages, added)
            _migrate_curl_pi()
            _sync_pi_version(pi_packages)
            pi_packages += held_packages
            pi_installed_packages = sorted(
                (previous_owned & wanted_names) | newly_owned | retained
            )
            installed_files["pi"].extend(
                _install_pi_extensions(
                    [root_dir / "pi" / "extensions"]
                    + [d / "pi" / "extensions" for d in overlay_dirs],
                    _pi_agent_dir() / "extensions",
                    set(previous_manifest.get("pi", {}).get("files", [])),
                )
            )
            if not is_rooted() and try_install_hooks_pi():
                pi_failed_sources.append("cline-hooks")
            pi_seeded_keys = _seed_pi_files(
                [root_dir, *overlay_dirs], pi_seeded_keys or {}
            )
            seed_name = _pi_permission_config().relative_to(_pi_agent_dir()).as_posix()
            seed_paths = [
                path
                for d in [root_dir, *overlay_dirs]
                if (path := d / "pi" / "seed" / seed_name).exists()
            ]
            pi_seeded_keys[seed_name] = _fix_pi_permission_config(
                json.loads(merged_seed_text(seed_paths)) if seed_paths else {},
                pi_seeded_keys.get(seed_name, []),
            )
            pi_extensions, pi_offered_extensions = _sync_pi_extensions(
                _pi_extension_settings(pi_fragments),
                pi_extensions or [],
                pi_offered_extensions or pi_extensions or [],
            )

    for agents_target in ("claude-code", "pi"):
        if agents_target not in active_targets:
            continue
        with isolated(agents_target):
            if agents_target == "pi":
                _sync_pi_mcp_servers(
                    _pi_mcp_wrapper(
                        [
                            d / "pi" / "mcp-stdio-wrapper.json"
                            for d in (root_dir, *overlay_dirs)
                        ]
                    )
                )
            agents_dest = dirs[agents_target]["agents"]
            agent_dirs = _agent_source_dirs(root_dir, overlay_dirs, agents_target)
            target_skip_set = skip_by_agent.get(agents_target, frozenset())
            if agents_target == "pi":
                tiers_path = agents_dest.parent / "pi-context" / "models.json"
                if not pi_failed_sources:
                    _write_pi_fork_tiers(tiers_path, root_dir, overlay_dirs)
                installed_files["pi"].append(str(tiers_path))
                limits_path = tiers_path.with_name("forks.json")
                _write_pi_fork_limits(limits_path)
                installed_files["pi"].append(str(limits_path))
            if agents_target == "pi" and (pi_bundle_held or pi_failed_sources):
                if pi_failed_sources:
                    log(
                        "warn",
                        "[pi] Agents not regenerated: install failed for "
                        + ", ".join(pi_failed_sources),
                    )
                    installed_files["pi"].extend(
                        f
                        for f in previous_manifest.get("pi", {}).get("files", [])
                        if Path(f).name == _ROLE_VARIANTS_FILE
                    )
                managed_agents = {
                    Path(f).name
                    for f in previous_pi_bundle
                    if Path(f).parent == agents_dest
                }
            else:
                pi_dialect = (
                    _pi_agent_dialect(root_dir, overlay_dirs)
                    if agents_target == "pi"
                    else _claude_agent_dialect()
                )
                managed_agents = _install_agents(
                    agent_dirs,
                    agents_dest,
                    target_skip_set,
                    previous_manifest,
                    _RuleSources.collect(
                        all_agents[agents_target],
                        overlay_dirs,
                        frozenset() if only is not None else target_skip_set,
                    ),
                    agents_target,
                    pi_dialect,
                    _builtin_skill_vars(all_agents[agents_target].vars_path()),
                    bundle=pi_bundle if agents_target == "pi" else None,
                    plugin_agents=plugin_agent_files,
                )
                if agents_target == "pi":
                    variants_path = agents_dest.parent / _ROLE_VARIANTS_FILE
                    _write_if_changed(
                        variants_path,
                        json.dumps(
                            _pi_role_variants(
                                agent_dirs,
                                pi_dialect,
                                _builtin_skill_vars(
                                    all_agents[agents_target].vars_path()
                                ),
                            ),
                            indent=2,
                        )
                        + "\n",
                        _ROLE_VARIANTS_FILE,
                        "agents",
                    )
                    installed_files["pi"].append(str(variants_path))
            _check_unmanaged(agents_dest, managed_agents, f"{agents_target} agents")
            installed_files[agents_target].extend(
                str(agents_dest / a) for a in managed_agents
            )

    for name in list(active_targets):
        with isolated(name):
            agent = all_agents[name]
            agent_skip_set = skip_by_agent.get(name, frozenset())
            for subdir in content_subdirs(name):
                overlay_srcs = [d / "shared" / subdir for d in overlay_dirs]
                overlay_agent_srcs = [d / agent.name / subdir for d in overlay_dirs]
                shared_src = root_dir / "shared" / subdir
                if subdir == "rules" and name == "pi" and pi_bundle is not None:
                    installed = (
                        {
                            _PiAgent.AGENTS_MD,
                            _PiAgent.DELEGATE_AGENTS_MD,
                            _PiAgent.READER_AGENTS_MD,
                            _PiAgent.WRITER_AGENTS_MD,
                            _CONDITIONAL_RULES_FILE,
                        }
                        & {Path(f).name for f in previous_pi_bundle}
                        if pi_bundle_held
                        else _install_pi_lead_rules(agent, pi_bundle)
                    ) | {_write_pi_telemetry_spool(agent), _write_pi_prompt_lint(agent)}
                elif subdir == "rules":
                    installed = agent.install_rules(
                        shared_src,
                        overlay_srcs,
                        overlay_agent_srcs,
                        agent_skip_set,
                        previous_manifest,
                    )
                else:
                    installed = _install_content(
                        agent=agent,
                        subdir=subdir,
                        shared_src=shared_src,
                        overlay_srcs=overlay_srcs,
                        overlay_agent_srcs=overlay_agent_srcs,
                        skip_set=agent_skip_set,
                        previous_manifest=previous_manifest,
                    )
                dest_dir = agent.dest_dir(subdir)
                if not (
                    isinstance(agent, _CodexAgent)
                    and not isinstance(agent, _ClaudeAgent)
                    and subdir == "rules"
                ):
                    _check_unmanaged(dest_dir, installed, f"{agent.name} {subdir}")
                installed_files[name].extend(str(dest_dir / f) for f in installed)

    if "codex" in active_targets:
        with isolated("codex"):
            _ensure_codex_doc_limit(
                dirs["codex"]["rules"] / "config.toml",
                dirs["codex"]["rules"] / _CodexAgent.AGENTS_MD,
            )

    if review_targets:
        with isolated(review_targets[0]):
            profile = _write_codex_review_profile(
                dirs["codex"]["rules"],
                _builtin_skill_vars(all_agents[review_targets[0]].vars_path())[
                    "CODEX_REVIEW_PROFILE"
                ],
                _codex_review_servers(root_dir, overlay_dirs),
            )
            if profile:
                for name in review_targets:
                    installed_files[name].append(str(profile))

    from .manifest import write_manifest

    pi_skills: list[str] | None = previous_manifest.get("pi", {}).get("skills")
    pi_mcp_rules: list[str] | None = previous_manifest.get("pi", {}).get(
        "mcp_permissions"
    )
    pi_rule_roles: dict[str, list[str]] | None = previous_manifest.get("pi", {}).get(
        "pi_rule_roles"
    )
    claude_permissions = previous_manifest.get("claude-code", {}).get(
        "claude_permissions"
    )
    if "claude-code" in active_targets:
        with isolated("claude-code"):
            claude_permissions = _seed_claude_permissions(
                [root_dir, *overlay_dirs], claude_permissions
            )
    if "pi" in active_targets:
        with isolated("pi"):
            pi_rule_roles = (
                None
                if pi_bundle is None
                else previous_manifest.get("pi", {}).get("pi_rule_roles", {})
                if pi_bundle_held
                else {name: sorted(r) for name, r in pi_bundle.roles.items()}
            )
            pi_skills = _claude_plugin_skill_dirs()
            if pi_skills is None:
                pi_skills = previous_manifest.get("pi", {}).get("skills", [])
            _sync_pi_skills(
                pi_skills, previous_manifest.get("pi", {}).get("skills", [])
            )
            previous_rules = previous_manifest.get("pi", {}).get("mcp_permissions", [])
            claude_rules = _claude_mcp_permissions()
            if claude_rules is None:
                pi_mcp_rules = previous_rules
            else:
                pi_mcp_rules = list(claude_rules)
                _sync_pi_mcp_permissions(claude_rules, previous_rules)
    claimed = {
        *(path for files in installed_files.values() for path in files),
        *(
            path
            for name, entry in previous_manifest.items()
            if name not in targets
            for path in entry.get("files", [])
        ),
    }
    for name in targets:
        if name in failed_tools:
            continue
        with isolated(name):
            manifest_files = list(dict.fromkeys(installed_files[name]))
            if only is None and trusted:
                _cleanup_stale(name, sorted(claimed), previous_manifest)
                if name == "pi" and pi_bundle is None:
                    _remove_empty_dir(_pi_rules_dir())
            else:
                manifest_files = sorted(
                    set(manifest_files)
                    | set(previous_manifest.get(name, {}).get("files", []))
                )
            write_manifest(
                name,
                manifest_files,
                packages=pi_packages if name == "pi" else None,
                pi_installed_packages=pi_installed_packages if name == "pi" else None,
                skills=pi_skills if name == "pi" else None,
                mcp_permissions=pi_mcp_rules if name == "pi" else None,
                pi_rule_roles=pi_rule_roles if name == "pi" else None,
                pi_seeded_keys=pi_seeded_keys if name == "pi" else None,
                pi_extensions=pi_extensions if name == "pi" else None,
                pi_offered_extensions=pi_offered_extensions if name == "pi" else None,
                claude_permissions=claude_permissions
                if name == "claude-code"
                else None,
            )

    _log_changes()
    for source in sorted(all_skipped):
        display = source.parent.name if source.name == "SKILL.md" else source.name
        log("error", f"Skipped installing {display}: size guard violation")

    if failed_tools:
        return "install_failed"
    if pi_failed_sources:
        return InstallFailed(
            "pi_package_failed", _split_npm_source(pi_failed_sources[0])[0]
        )
    if size_failed or all_skipped or frozen_agents:
        return "size_guard_failed"
    return None


def get_managed_dirs() -> list[Path]:
    """Return directories managed by llm-prompts installation.

    These are directories where ``llm-prompts install`` writes files.
    External tools can use this to guard against direct edits.

    Returns:
        Sorted list of managed directory paths.
    """
    dirs = _get_dirs()
    managed: set[Path] = set()
    managed.add(_pi_rules_dir())
    for key, value in dirs.items():
        for subdir, subdir_path in value.items():
            if key in ("codex", "antigravity", "opencode", "pi") and subdir == "rules":
                continue
            managed.add(subdir_path)
        if key in ("kiro", "claude-code"):
            parent = next(iter(value.values())).parent
            managed.add(parent / "skills")
    return sorted(managed)


def get_managed_files() -> set[str]:
    """Return all file paths tracked in the installed manifest.

    Use this for precise file-level checking rather than directory-level
    blocking. Files not in this set are user-created and should not be
    blocked from editing.

    Returns:
        Set of absolute file path strings from the manifest.
    """
    from .manifest import read_manifest

    files: set[str] = set()
    for entry in read_manifest().values():
        files.update(entry.get("files", []))
    return files


def get_source_for_managed_file(path: str) -> str | None:
    """Return the source file an installed managed file was generated from.

    Args:
        path: Absolute path of an installed file.

    Returns:
        Source file path, or None where no unambiguous source resolves
        (variant-generated agents, plugin skills, concatenated targets).
    """
    from .cli import _collect_sources

    dest = Path(path)
    if dest.parent == _pi_rules_dir():
        source = _collect_sources("pi").get(f"rules/{dest.name}")
        return str(source) if source is not None else None
    dirs = _get_dirs()
    for agent, subdirs in dirs.items():
        for subdir, dest_dir in subdirs.items():
            if dest.parent == dest_dir:
                source = _collect_sources(agent).get(f"{subdir}/{dest.name}")
                if source is not None:
                    return str(source)
        skills_dir = _skills_parent(dirs, agent) / "skills"
        if skills_dir in dest.parents:
            relative = dest.relative_to(skills_dir)
            source = _collect_sources(agent).get(f"skills/{relative.parts[0]}")
            if source is not None:
                return str(source.parent.joinpath(*relative.parts[1:]))
    return None


def partial_source(path: Path) -> Path | None:
    """Return the source file or extension directory whose installed prompt an edit of ``path`` rebuilds.

    Args:
        path: An edited source file, or an installed managed file.

    Returns:
        The source file to reinstall alone, or None where the edit cannot be
        reinstalled on its own (variables, settings, allowances, concatenated
        or plugin-sourced files, files outside every prompts root).
    """
    from .size_guard import _owning_root

    source = path.resolve()
    managed = get_managed_files()
    dest = next((d for d in (str(path), str(source)) if d in managed), None)
    if dest is not None:
        mapped = get_source_for_managed_file(dest)
        if mapped is None:
            return None
        source = Path(mapped).resolve()
    root = _owning_root(source)
    if root is None or not source.is_file():
        return None
    match source.relative_to(root).parts:
        case (_, "rules" | "workflows" | "agents", name) if name.endswith(".md"):
            return source
        case ("pi", "extensions", name) if name.endswith(".ts"):
            return source
        case ("pi", "extensions", extension, _, *_):
            directory = root / "pi" / "extensions" / extension
            return directory if (directory / "index.ts").is_file() else None
        case (group, "skills", skill, _, *_):
            skill_md = root / group / "skills" / skill / "SKILL.md"
            return skill_md if skill_md.is_file() else None
    return None


if __name__ == "__main__":
    main()
