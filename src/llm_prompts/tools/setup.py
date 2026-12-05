"""Setup command for installing llm-prompts and related tools."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable, Collection, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import unquote, urlparse

from .. import home, telemetry_core
from ..common.exit_reason import ExitReason, Reason
from ..common.python_argv import python_argv
from ..config.file import config_path, load_config
from ..git.network import run_with_retries
from ..git.squash_subject import squash_pr_number
from . import repos

__all__ = ["config_path"]

GIT_TIMEOUT = 30
CHECK_TIMEOUT = 10
CHECK_ATTEMPTS = 2
_OWN_PACKAGE = telemetry_core.OWN
_STARTUP_CHECK = "import llm_prompts.cli, cline_hooks.core.user_install"
TEST_TIMEOUT = 600

_DEFAULT_CONFIG = """\
# llm-prompts setup configuration
# Run `llm-prompts setup` to install all tools into one shared environment.

# Each [[tools]] entry is a package to install.
# `source` is a local path (~/git/pkg or /abs/path), installed from the checkout.
# install.sh and `setup` clone each tool below into ~/.llm-prompts/<name> when it is
# missing. `setup` also moves a git URL source from an older config to such a clone.
#
# A clone follows its latest stable release tag (vX.Y.Z). Set `ref = "main"`
# (a branch, tag or commit) on an entry to follow that instead.
#
# A local-path entry can set `test = "just test"`. `llm-prompts update` runs it in
# the checkout after rebasing or replaying local commits or changing main by copying
# recorded worktrees, and only warns if it fails.
#
# The first entry owns the environment; the others are installed alongside it.
# Each tool's commands are taken from its pyproject.toml scripts.
#
# Agent sessions run `llm-prompts update` in the background when updates exist.
# Add `[update]` with `auto = false` to turn that off.

"""


def _clone_source(name: str) -> str:
    """Return the config source of a tool's default clone."""
    return home.tilde(home.clones_dir() / name)


def _default_config() -> str:
    """Return the starter config, with each registry tool installed from its default clone."""
    return _DEFAULT_CONFIG + "\n".join(
        f'[[tools]]\nname = "{name}"\nsource = "{_clone_source(name)}"\n'
        for name in repos.TOOLS
    )


def _is_local_path(source: str) -> bool:
    """Check if a source string refers to a local path."""
    return source.startswith(("~/", "/", "./", "../"))


_INDEX_SOURCE = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)\s*(\[[\w.,\s-]+\])?\s*([<>=!~]=?[^@;]+)?"
)


def _extract_git_url(source: str) -> str | None:
    """Extract a usable git URL from a source string."""
    if source.startswith("git+"):
        return source[4:]
    if source.startswith(("https://", "git://", "ssh://")):
        return source
    return None


# Update prompts/shared/rules/hooks-llm-prompts.md if this message text changes.
_UPDATE_INSTRUCTION = (
    "Summarize these changes for the user in plain language, and flag "
    "anything that looks like a breaking change."
)

_CHANGELOG_PREFIX = "Changelog: "

SHIPPED_PATHS = [
    "src",
    "pyproject.toml",
    "uv.lock",
    "package.json",
    "pnpm-lock.yaml",
]


def _format_update_message(
    name: str,
    subjects: list[str] | None,
    local: str | None = None,
    remote: str | None = None,
    cap: int = 20,
    release: tuple[str, str] | None = None,
    changelog: str | None = None,
    sections: list[str] | None = None,
) -> list[str]:
    """Build an update-availability message, listing commit messages when known.

    Args:
        name: The source name, used in the header.
        subjects: Commit messages newer than the local commit, each a subject
            optionally followed by body lines, or ``None`` when the commit list
            could not be determined.
        local: The local commit label, shown in the header with the commit count.
        remote: The remote commit label, shown in the header with the commit count.
        cap: Maximum number of commits to list before truncating.
        release: The installed and available versions, shown in the header.
        changelog: The changelog URL, shown under the header.
        sections: CHANGELOG sections, all listed in place of ``subjects`` when given.

    Returns:
        A single multi-line message listing the commits, body lines indented
        under their subject, or the bare "update available" fallback when
        ``subjects`` is empty/``None``.
    """
    if release:
        local, remote = release
    entries = sections or subjects
    count = len(entries or [])
    commits = f", {count} commit{'s' * (count != 1)}" if count and not release else ""
    versions = f" ({local} -> {remote}{commits})" if local and remote else ""
    links = [f"{_CHANGELOG_PREFIX}{changelog}"] if changelog else []
    if not entries:
        return ["\n".join([f"[{name}] update available{versions}", *links])]

    shown = sections or entries[:cap]
    lines = [f"[{name}] update available{versions}:", *links]
    lines.extend("- " + subject.replace("\n", "\n  ") for subject in shown)
    if len(entries) > len(shown):
        lines.append(f"... and {len(entries) - len(shown)} more")
    return ["\n".join(lines)]


def _remote_head(git_url: str, ref: str | None) -> str | None:
    """Return the commit SHA a remote git ref points at, via ls-remote.

    Args:
        git_url: The remote git URL to query.
        ref: The remote ref to resolve; defaults to ``HEAD``.

    Returns:
        The remote commit SHA, or ``None`` if the ref resolves to nothing.

    Raises:
        subprocess.CalledProcessError: If ``git ls-remote`` exits non-zero.
    """
    result = run_with_retries(
        ["git", "ls-remote", git_url, ref or "HEAD"],
        capture_output=True,
        text=True,
        check=True,
        attempts=CHECK_ATTEMPTS,
        timeout=CHECK_TIMEOUT,
    )
    if not result.stdout.strip():
        return None
    return result.stdout.split()[0]


_RELEASE_TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)")


def release_version(tag: str) -> tuple[int, ...] | None:
    """Return the version numbers of a stable ``vX.Y.Z`` tag, or ``None`` for any other tag."""
    match = _RELEASE_TAG.fullmatch(tag)
    return tuple(map(int, match.groups())) if match else None


_CHANGELOG_SECTION = re.compile(r"^## \[(\d+)\.(\d+)\.(\d+)\]", re.MULTILINE)


def release_notes(changelog: str, old: str, new: str) -> list[str]:
    """Return the CHANGELOG sections of the releases after tag ``old`` up to tag ``new``, newest first, without blank lines."""
    low, high = release_version(old), release_version(new)
    if low is None or high is None:
        return []
    starts = list(_CHANGELOG_SECTION.finditer(changelog))
    ends = [start.start() for start in starts[1:]] + [len(changelog)]
    return [
        "\n".join(
            line for line in changelog[start.start() : end].splitlines() if line.strip()
        )
        for start, end in zip(starts, ends, strict=False)
        if low < tuple(map(int, start.groups())) <= high
    ]


_SQUASHED_MERGE_PREFIX = "* Merge "
_SQUASHED_COMMIT_PREFIX = "* "
_MORE_SUFFIX = re.compile(r" \(\+\d+ more\)(?= \(#\d+\)$|$)")


def _commit_entry(lines: list[str]) -> str:
    """Return a commit's subject and the squashed commits its body lists, minus merge commits.

    A squash commit whose body lists its squashed commits is headed by its PR
    number instead of its subject; any other subject loses its "(+N more)" count.
    """
    subject, *rest = lines
    body = [
        line.rstrip()
        for line in rest
        if line.startswith(_SQUASHED_COMMIT_PREFIX)
        and not line.startswith(_SQUASHED_MERGE_PREFIX)
    ]
    if (pr := squash_pr_number(subject)) is not None and body:
        subject = f"PR #{pr}"
    else:
        subject = _MORE_SUFFIX.sub("", subject.rstrip())
    return "\n".join([subject, *body])


def _commit_subjects_between(
    repo: Path, from_sha: str, to_sha: str, paths: list[str] | None = None
) -> list[str] | None:
    """Return the commit messages in ``from_sha..to_sha`` within a local repo.

    Args:
        repo: A local git checkout to run ``git log`` against.
        from_sha: The exclusive lower-bound commit.
        to_sha: The inclusive upper-bound commit.
        paths: Optional git pathspecs; only commits touching them are listed.

    Returns:
        One entry per non-merge commit, newest-first, holding its subject or
        squash PR number followed by its kept body lines, or ``None`` if the log
        command fails.
    """
    pathspec = ["--", *paths] if paths else []
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "log",
            "--pretty=format:%s%n%b%x1e",
            "--no-merges",
            f"{from_sha}..{to_sha}",
            *pathspec,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )
    if result.returncode != 0:
        return None
    messages = (
        record.strip("\n").splitlines() for record in result.stdout.split("\x1e")
    )
    return [_commit_entry(lines) for lines in messages if lines]


def _run_parallel_ordered[T](callables: list[Callable[[], T]]) -> list[T]:
    """Run each callable concurrently, preserving submission order in the result.

    Args:
        callables: Zero-arg functions.

    Returns:
        One result per callable, in the same order as ``callables``.
    """
    if not callables:
        return []
    with ThreadPoolExecutor(max_workers=len(callables)) as executor:
        return list(executor.map(lambda fn: fn(), callables))


def _read_pyproject(tool: dict[str, Any]) -> dict[str, Any] | None:
    """Return the parsed pyproject.toml of a tool's local source, or None for any other source."""
    source = str(tool.get("source", ""))
    if not _is_local_path(source):
        return None
    pyproject = _expand(source) / "pyproject.toml"
    if not pyproject.exists():
        return None
    try:
        return tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except Exception:
        return None


def _pyproject_stamp_path() -> Path:
    """Return the path of the local-tool pyproject hash stamp file."""
    return home.live_dir("state", ".llm-prompts-pyproject-stamp")


def _hash_local_pyprojects() -> dict[str, str]:
    """Return a name -> sha256 map of each local tool's pyproject.toml.

    Tools whose source is non-local or whose pyproject.toml is missing are
    skipped.

    Returns:
        A mapping of tool name to the hex digest of its pyproject.toml bytes.
    """
    hashes: dict[str, str] = {}
    for tool in _load_config():
        source = str(tool.get("source", ""))
        if not _is_local_path(source):
            continue
        pyproject = _expand(source) / "pyproject.toml"
        if not pyproject.exists():
            continue
        hashes[str(tool.get("name", ""))] = hashlib.sha256(
            pyproject.read_bytes()
        ).hexdigest()
    return hashes


def detect_stale_local_tools() -> set[str]:
    """Return the names of local tools whose pyproject.toml differs from the stamp.

    Returns:
        An empty set if there is no config or no stamp file yet; otherwise the
        names whose current hash is missing from or differs from the stamp.
    """
    if not config_path().exists():
        return set()
    stamp = _pyproject_stamp_path()
    if not stamp.exists():
        return set()
    try:
        recorded = json.loads(stamp.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return set()
    current = _hash_local_pyprojects()
    return {name for name, digest in current.items() if recorded.get(name) != digest}


def write_pyproject_stamp() -> None:
    """Write the current local-tool pyproject hashes to the stamp file."""
    stamp = _pyproject_stamp_path()
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(json.dumps(_hash_local_pyprojects()), encoding="utf-8")


def _checkout_stamp_path() -> Path:
    """Return the path of the local-checkout state stamp file."""
    return _pyproject_stamp_path().with_name(".llm-prompts-checkout-stamp")


_NOT_PROMPTS = ":(exclude,glob)**/prompts/**"


def _checkout_state(repo: Path, include_prompts: bool = False) -> str | None:
    """Return a digest of a checkout's files, status and uncommitted diff, outside prompts unless asked.

    Args:
        repo: The checkout directory.
        include_prompts: Whether prompt files count towards the digest.

    Returns:
        The hex digest, or ``None`` if git fails.
    """
    digest = hashlib.sha256()
    for args in (["ls-files", "-s"], ["status", "--porcelain"], ["diff", "HEAD"]):
        try:
            result = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    *args,
                    *(() if include_prompts else ("--", _NOT_PROMPTS)),
                ],
                capture_output=True,
                text=True,
                check=False,
                timeout=GIT_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if result.returncode != 0:
            return None
        digest.update(result.stdout.encode())
    return digest.hexdigest()


def _hash_local_checkouts(tools: list[dict[str, Any]]) -> dict[str, str | None]:
    """Return a name -> state digest map of each local tool's checkout.

    Args:
        tools: The configured tools.

    Returns:
        A mapping of local tool name to its checkout state, ``None`` if unreadable.
    """
    return {
        str(tool.get("name", "")): _checkout_state(_expand(str(tool["source"])))
        for tool in tools
        if _is_local_path(str(tool.get("source", "")))
    }


def detect_changed_local_tools(tools: list[dict[str, Any]]) -> set[str]:
    """Return the names of local tools whose checkout differs from the stamp.

    Args:
        tools: The configured tools.

    Returns:
        The local tool names whose checkout state is unreadable or differs from
        the stamp; every local tool if the stamp is missing or unreadable.
    """
    try:
        recorded = json.loads(_checkout_stamp_path().read_text(encoding="utf-8"))
    except (ValueError, OSError):
        recorded = {}
    return {
        name
        for name, state in _hash_local_checkouts(tools).items()
        if state is None or recorded.get(name) != state
    }


def detect_changed_configured_tools() -> set[str]:
    """Return the names of configured local tools whose checkout differs from the stamp.

    Returns:
        An empty set if there is no config; otherwise the changed local tool names.
    """
    if not config_path().exists():
        return set()
    return detect_changed_local_tools(_load_config())


def write_checkout_stamp(tools: list[dict[str, Any]]) -> None:
    """Write the current local-checkout states to the stamp file.

    Args:
        tools: The configured tools.
    """
    stamp = _checkout_stamp_path()
    stamp.parent.mkdir(parents=True, exist_ok=True)
    states = {
        name: state
        for name, state in _hash_local_checkouts(tools).items()
        if state is not None
    }
    stamp.write_text(json.dumps(states), encoding="utf-8")


def _expand(path_str: str) -> Path:
    """Expand ~ and resolve a path string."""
    return Path(path_str).expanduser().resolve()


def _require_uv() -> None:
    """Exit with an error if uv is not installed."""
    if not shutil.which("uv"):
        print("setup needs uv: https://docs.astral.sh/uv/", file=sys.stderr)
        raise ExitReason("uv_missing")


class SharedEnv(NamedTuple):
    """The commands and expected contents of the one uv tool env holding every tool."""

    name: str
    install_cmd: list[str]
    upgrade_cmd: list[str]
    members: list[str]
    scripts: list[str]


def _build_commands(
    tools: list[dict[str, Any]],
    changed_local: set[str],
    hold: Collection[str] = (),
) -> SharedEnv:
    """Build the commands for the uv tool env owned by the first tool.

    Args:
        tools: The configured tools; the first owns the env and the rest are
            members installed alongside it.
        changed_local: Names of local tools whose upgrade must rebuild them.
        hold: Names of sources the upgrade must not reinstall.

    Returns:
        The install and upgrade commands, the member names and the script names
        the env must expose.
    """
    owner, *members = tools
    name = package_name(owner)
    member_names = [package_name(member) for member in members]
    scripts = {package_name(tool): _script_names(tool) for tool in tools}
    return SharedEnv(
        name,
        _build_install_cmd(owner, members, [n for n in member_names if scripts[n]]),
        _build_upgrade_cmd(
            name,
            member_names,
            {package_name(t) for t in tools if str(t["name"]) in changed_local},
            [
                dependency
                for dependency in _git_dependencies(tools)
                if dependency not in {_canonical_name(n) for n in hold}
            ],
        ),
        member_names,
        [script for names in scripts.values() for script in names],
    )


def _build_install_cmd(
    owner: dict[str, Any],
    members: list[dict[str, Any]],
    executable_members: list[str],
) -> list[str]:
    """Build a full install command."""
    cmd = ["uv", "tool", "install", _install_source(str(owner["source"]))]
    for member in members:
        cmd.extend(["--with", _install_source(str(member["source"]))])
    if executable_members:
        cmd.extend(["--with-executables-from", ",".join(executable_members)])
    for package in [owner, *members]:
        cmd.extend(["--no-sources-package", package_name(package)])
    cmd.extend(["--reinstall", "--force"])
    return cmd


def _canonical_name(name: str) -> str:
    """Return the PEP 503 normalised form of a package name."""
    return re.sub(r"[-_.]+", "-", name).lower()


def package_name(tool: dict[str, Any]) -> str:
    """Return the canonical package name of a tool, falling back to its config name."""
    index = _INDEX_SOURCE.fullmatch(str(tool.get("source", "")))
    project = (_read_pyproject(tool) or {}).get("project", {})
    name = index["name"] if index else project.get("name", tool["name"])
    return _canonical_name(str(name))


def _install_source(source: str) -> str:
    """Return the expanded path of a local source, or the source itself."""
    return str(_expand(source)) if _is_local_path(source) else source


def install_args(tools: Mapping[str, str]) -> list[str]:
    """Return the ``uv pip install`` arguments for tools given as name to source.

    Args:
        tools: Tool names mapped to their configured sources. A remote source
            may name its package as a ``<package> @ <url>`` requirement.

    Returns:
        The expanded sources, then the flags that ignore ``tool.uv.sources`` for them.
    """
    return [
        *(_install_source(source) for source in tools.values()),
        *(
            arg
            for name, source in tools.items()
            for arg in (
                "--no-sources-package",
                package_name({"name": name, "source": source})
                if _is_local_path(source)
                else _canonical_name(
                    source.split(" @ ")[0] if " @ " in source else name
                ),
            )
        ),
    ]


def missing_tools() -> dict[str, str]:
    """Return the configured tools, as name to source, that this Python has not installed."""
    installed = {
        re.sub(r"[-_.]+", "-", dist.metadata["Name"]).lower()
        for dist in metadata.distributions()
    }
    return {
        str(tool["name"]): str(tool["source"])
        for tool in read_config().get("tools", [])
        if package_name(tool) not in installed
    }


def local_source_path(source: str) -> Path | None:
    """Return the expanded path of a local source, or None if the source is remote."""
    return _expand(source) if _is_local_path(source) else None


def source_state(source: str) -> str:
    """Return a digest of a local source's checkout with its prompts, or an empty string if remote."""
    if not _is_local_path(source):
        return ""
    return _checkout_state(_expand(source), include_prompts=True) or "unreadable"


def _normalize_origin(source: str) -> str:
    """Return a source or installed url in a form that equal origins share."""
    if source.startswith("file://"):
        return str(Path(unquote(urlparse(source).path)).resolve())
    if _is_local_path(source):
        return str(_expand(source))
    parsed = urlparse(source)
    host = parsed.netloc.rpartition("@")[2]
    path = parsed.path.rstrip("/").removesuffix(".git")
    return f"{parsed.scheme}://{host}{path}"


def _dist_infos(env_name: str, package: str) -> Iterator[Path]:
    """Yield the dist-info directories of ``package`` in a uv tool env."""
    for dist_info in (_uv_tools_dir() / env_name).rglob("*.dist-info"):
        name = dist_info.name.removesuffix(".dist-info").rpartition("-")[0]
        if _canonical_name(name) == package:
            yield dist_info


def _installed_direct_url(env_name: str, package: str) -> dict[str, Any] | None:
    """Return the parsed direct_url.json a package of a uv tool env was installed with, or None if unreadable."""
    for dist_info in _dist_infos(env_name, package):
        try:
            data = json.loads((dist_info / "direct_url.json").read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and isinstance(data.get("url"), str):
            return data
    return None


def _sources_drifted(env_name: str, tools: list[dict[str, Any]]) -> bool:
    """Check if any tool is installed from a different source than configured."""
    return any(
        (installed := _installed_direct_url(env_name, package_name(tool))) is not None
        and _normalize_origin(installed["url"])
        != _normalize_origin(str(tool["source"]))
        for tool in tools
    )


def _runtime_git_dependencies(data: dict[str, Any]) -> set[str]:
    """Return the git-sourced packages a pyproject needs at runtime, not only in dev groups."""
    project = data.get("project", {})
    runtime = {
        _canonical_name(
            re.split(r"[^A-Za-z0-9._-]", requirement.strip(), maxsplit=1)[0]
        )
        for requirement in [
            *project.get("dependencies", []),
            *(
                requirement
                for extra in project.get("optional-dependencies", {}).values()
                for requirement in extra
            ),
        ]
    }
    return {
        name
        for dependency, source in data.get("tool", {})
        .get("uv", {})
        .get("sources", {})
        .items()
        if isinstance(source, dict)
        and "git" in source
        and (name := _canonical_name(dependency)) in runtime
    }


def _git_dependencies(tools: list[dict[str, Any]]) -> list[str]:
    """Return the canonical names of the git-sourced runtime dependencies the tools declare."""
    return sorted(
        {
            name
            for tool in tools
            for name in _runtime_git_dependencies(_read_pyproject(tool) or {})
        }
    )


def _build_upgrade_cmd(
    name: str,
    member_names: list[str],
    changed_local: set[str],
    git_dependencies: list[str],
) -> list[str]:
    """Build an upgrade command that reinstalls changed local packages and git dependencies."""
    configured = [name, *member_names]
    reinstalled = [
        *(package for package in configured if package in changed_local),
        *(package for package in git_dependencies if package not in configured),
    ]
    cmd = ["uv", "tool", "upgrade", name]
    for package in reinstalled:
        cmd.extend(["--reinstall-package", package])
    return cmd


def _script_names(tool: dict[str, Any]) -> list[str]:
    """Return the script names a tool declares in its pyproject.toml."""
    data = _read_pyproject(tool)
    if data is None:
        return []
    return list(data.get("project", {}).get("scripts", {}))


def _uv_tools_dir() -> Path:
    """Return the directory holding one uv tool env per installed tool."""
    return _query_uv_tools_dir() or _default_uv_tools_dir()


def _running_as_installed_tool() -> bool:
    """Return whether this process runs from the uv tool env that setup installs."""
    return Path(sys.prefix).resolve().is_relative_to(_uv_tools_dir().resolve())


def _query_uv_tools_dir() -> Path | None:
    """Return the path printed by `uv tool dir`, or None if uv cannot report it."""
    try:
        result = subprocess.run(
            ["uv", "tool", "dir"], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return Path(result.stdout.strip()) if result.stdout.strip() else None


def _default_uv_tools_dir() -> Path:
    """Return uv's tool directory as resolved from the environment."""
    if tool_dir := os.environ.get("UV_TOOL_DIR"):
        return Path(tool_dir)
    if data_home := os.environ.get("XDG_DATA_HOME"):
        return Path(data_home) / "uv" / "tools"
    return Path.home() / ".local" / "share" / "uv" / "tools"


def _has_drifted(env: SharedEnv) -> bool:
    """Check if the installed env lacks any expected member or script.

    Args:
        env: The shared env and what it must contain.

    Returns:
        True if the receipt is missing, a member is not in its requirements, or
        a script is not in its entrypoints.
    """
    receipt = _uv_tools_dir() / env.name / "uv-receipt.toml"
    if not receipt.exists():
        return True
    tool = tomllib.loads(receipt.read_text(encoding="utf-8")).get("tool", {})
    requirements = {str(r["name"]) for r in tool.get("requirements", [])}
    entrypoints = {str(e["name"]) for e in tool.get("entrypoints", [])}
    return not requirements.issuperset(env.members) or not entrypoints.issuperset(
        env.scripts
    )


def _startup_problem(env: SharedEnv) -> str | None:
    """Return why the installed env cannot start llm-prompts, or None if it can."""
    if _OWN_PACKAGE not in (env.name, *env.members):
        return None
    python = _uv_tools_dir() / env.name / "bin" / "python"
    try:
        result = subprocess.run(
            [*python_argv(python), "-c", _STARTUP_CHECK],
            check=False,
            capture_output=True,
            text=True,
        )
    except OSError as error:
        return str(error)
    if result.returncode == 0:
        return None
    return (result.stderr.strip().splitlines() or [f"exit {result.returncode}"])[-1]


def _repair_unstartable(env: SharedEnv) -> bool:
    """Refresh every dependency of an env that cannot start, exiting if it still cannot.

    Args:
        env: The shared env just upgraded.

    Returns:
        True if the env failed to start and the refresh repaired it.
    """
    problem = _startup_problem(env)
    if problem is None:
        return False
    print(f"[{env.name}] Upgraded env cannot start ({problem}), refreshing it...")
    subprocess.run(
        ["uv", "tool", "upgrade", env.name, "--reinstall"],
        check=False,
        capture_output=True,
        text=True,
    )
    problem = _startup_problem(env)
    if problem is not None:
        print(
            f"[{env.name}] Still cannot start: {problem}\n"
            "A configured tool source may be out of date. "
            "Update every source checkout, then rerun `llm-prompts update`.",
            file=sys.stderr,
        )
        raise ExitReason("tool_unstartable")
    return True


_RECOVER_SCRIPT = """#!/bin/sh
env={env}
copy={copy}
if [ ! -d "$copy" ]; then
    echo "No saved env at $copy" >&2
    exit 1
fi
if [ -e "$env" ]; then
    rm -r "$env" </dev/null || exit 1
fi
mv "$copy" "$env" || exit 1
{python} -c {check} || {{
    echo "Restored $env, but it cannot start" >&2
    exit 1
}}
echo "Restored $env"
"""


def _entrypoint_paths(env_dir: Path) -> list[Path]:
    """Return where the env's receipt says its scripts are installed."""
    try:
        entrypoints = (
            tomllib.loads((env_dir / "uv-receipt.toml").read_text(encoding="utf-8"))
            .get("tool", {})
            .get("entrypoints", [])
        )
        return [Path(e["install-path"]) for e in entrypoints if "install-path" in e]
    except (OSError, ValueError, KeyError):
        return []


def _recover_script(env_dir: Path) -> Path | None:
    """Return where llm-prompts-recover goes, next to the env's scripts."""
    paths = _entrypoint_paths(env_dir)
    return paths[0].with_name("llm-prompts-recover") if paths else None


def _write_recover_script(env_dir: Path, snapshot: Path) -> None:
    """Write llm-prompts-recover next to the env's scripts, to restore its last-good copy."""
    if (script := _recover_script(env_dir)) is None:
        return
    script.write_text(
        _RECOVER_SCRIPT.format(
            env=shlex.quote(str(env_dir)),
            copy=shlex.quote(str(snapshot)),
            python=shlex.join(python_argv(env_dir / "bin" / "python")),
            check=shlex.quote(_STARTUP_CHECK),
        ),
        encoding="utf-8",
    )
    script.chmod(0o755)


def _trash(path: Path) -> Path:
    """Return where a directory moves before it is deleted."""
    return path.with_name(f"{path.name}.trash")


def _discard(path: Path) -> None:
    """Delete a directory, first renaming it to its trash path so a cut-short delete leaves no copy under its name."""
    trash = _trash(path)
    shutil.rmtree(trash, ignore_errors=True)
    with contextlib.suppress(OSError):
        path.rename(trash)
    shutil.rmtree(trash, ignore_errors=True)


def _relink_entrypoints(env_dir: Path) -> None:
    """Link each receipt script that is missing back to the env's own copy of it."""
    for path in _entrypoint_paths(env_dir):
        script = env_dir / "bin" / path.name
        if script.exists() and not path.exists():
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
                path.symlink_to(script)


def _drop_snapshot(env_dir: Path, snapshot: Path) -> None:
    """Delete the saved copy and the llm-prompts-recover script that restores it."""
    _discard(snapshot)
    if (script := _recover_script(env_dir)) is not None:
        script.unlink(missing_ok=True)


def _link_or_copy(source: str, destination: str) -> None:
    """Hard link a file, copying it where linking fails.

    The uv receipt is always copied, because uv rewrites it in place.
    """
    if Path(source).name != "uv-receipt.toml":
        try:
            os.link(source, destination)
        except OSError:
            pass
        else:
            return
    shutil.copy2(source, destination)


def _snapshot(env_dir: Path, snapshot: Path) -> bool:
    """Replace any old copy of the env with a fresh one, returning whether it was taken."""
    partial = snapshot.with_name(f"{snapshot.name}.partial")
    try:
        snapshot.parent.mkdir(exist_ok=True)
        _discard(snapshot)
        shutil.rmtree(partial, ignore_errors=True)
        shutil.copytree(env_dir, partial, symlinks=True, copy_function=_link_or_copy)
        partial.rename(snapshot)
    except OSError as error:
        shutil.rmtree(partial, ignore_errors=True)
        print(
            f"[{env_dir.name}] Could not save the env before updating ({error}), "
            "updating without a way back.",
            file=sys.stderr,
        )
        return False
    try:
        _write_recover_script(env_dir, snapshot)
    except OSError as error:
        print(
            f"[{env_dir.name}] Could not write llm-prompts-recover: {error}",
            file=sys.stderr,
        )
    return True


def _env_problem(env: SharedEnv, env_dir: Path) -> str | None:
    """Return why the env cannot start or lacks a script, or None if it is whole."""
    return _startup_problem(env) or next(
        (
            f"{path} is missing"
            for path in _entrypoint_paths(env_dir)
            if not shutil.which(path)
        ),
        None,
    )


def _restore(env: SharedEnv, env_dir: Path, snapshot: Path) -> None:
    """Swap the saved copy back in, printing how to recover by hand if that fails."""
    reinstall = f"reinstall it with: {' '.join(env.install_cmd)}"
    trash = _trash(snapshot)
    shutil.rmtree(trash, ignore_errors=True)
    try:
        if env_dir.exists():
            env_dir.rename(trash)
        try:
            snapshot.rename(env_dir)
        except OSError:
            if trash.exists():
                trash.rename(env_dir)
            raise
    except OSError as error:
        script = _recover_script(snapshot)
        recover = (
            "Run `llm-prompts-recover`, or "
            if script and script.exists() and snapshot.is_dir()
            else "Please "
        )
        print(
            f"[{env.name}] Could not restore the previous env ({error}). {recover}{reinstall}",
            file=sys.stderr,
        )
        return
    shutil.rmtree(trash, ignore_errors=True)
    _drop_snapshot(env_dir, snapshot)
    _relink_entrypoints(env_dir)
    if (problem := _env_problem(env, env_dir)) is None:
        print(
            f"[{env.name}] Update failed, restored the previous env.", file=sys.stderr
        )
    else:
        print(
            f"[{env.name}] The restored env is broken ({problem}). Please {reinstall}",
            file=sys.stderr,
        )


@contextlib.contextmanager
def _last_good(env: SharedEnv, *, dry_run: bool) -> Iterator[Callable[[], None]]:
    """Copy the env before it changes, and restore that copy if the update fails.

    Args:
        env: The shared env the update installs or upgrades.
        dry_run: Take no copy, since nothing changes.

    Yields:
        A function that keeps the current env from then on, dropping the copy.
    """
    tools_dir = _uv_tools_dir().resolve()
    env_dir = tools_dir / env.name
    # shortcut: a uv tools dir that is itself a mount point makes the restore's
    # rename fail with EXDEV, so only llm-prompts-recover can put the copy back.
    # Keep the copy inside the tools dir if users report that.
    snapshot = tools_dir.with_name(f".{tools_dir.name}-last-good") / env.name
    if dry_run or not env_dir.is_dir():
        yield lambda: None
        return
    if snapshot.is_dir() and (problem := _env_problem(env, env_dir)) is not None:
        print(
            f"[{env.name}] The env cannot start ({problem}), "
            "keeping the copy saved before the last update.",
            file=sys.stderr,
        )
    elif not _snapshot(env_dir, snapshot):
        yield lambda: None
        return
    kept = False

    def keep() -> None:
        nonlocal kept
        kept = True
        _drop_snapshot(env_dir, snapshot)

    try:
        yield keep
    except BaseException as error:
        if kept:
            raise
        if (
            getattr(error, "reason", None) == "held_source_needs_install"
            and _env_problem(env, env_dir) is None
        ):
            _drop_snapshot(env_dir, snapshot)
        else:
            _restore(env, env_dir, snapshot)
        raise
    _drop_snapshot(env_dir, snapshot)


def read_config() -> dict[str, Any]:
    """Return the parsed config file, or an empty dict when it does not exist."""
    try:
        return load_config(config_path())
    except tomllib.TOMLDecodeError as error:
        raise ExitReason(
            "config_invalid", f"{config_path()} is not valid TOML: {error}"
        ) from None


_URL_USERINFO = re.compile(r"(?<=://)[^/@\s]+(?=@)")
_URL_QUERY = re.compile(r"(://[^\s?#]*\?)[^\s#]*")


def redact_credentials(text: str) -> str:
    """Return ``text`` with the query and the user info, other than ``git``, of every URL in it redacted."""
    text = _URL_QUERY.sub(r"\1<redacted>", text)
    return _URL_USERINFO.sub(
        lambda match: match[0] if match[0] == "git" else "<redacted>", text
    )


_NO_TOOLS_ERROR = "Config must contain at least one [[tools]] entry."


def _load_config(config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Load and return the tools list from config, or from an already-read config."""
    if not config_path().exists():
        print(
            f"Config not found at {config_path()}\n"
            f"Run `llm-prompts setup --init` to create one.",
            file=sys.stderr,
        )
        raise ExitReason("config_missing")
    tools = (read_config() if config is None else config).get("tools", [])
    if not isinstance(tools, list) or not tools:
        print(_NO_TOOLS_ERROR, file=sys.stderr)
        raise ExitReason("config_no_tools")
    return tools


def config_errors(config: dict[str, Any]) -> list[str]:
    """Return every problem in a parsed config's tools and plugins.

    Args:
        config: The parsed config file.

    Returns:
        Human-readable error strings; an empty list means the config is valid.
    """
    from .plugins import _validate_plugins

    tools = config.get("tools", [])
    plugins = config.get("plugins", [])
    shape_errors = _entry_shape_errors(tools, "tools") + _entry_shape_errors(
        plugins, "plugins"
    )
    if shape_errors:
        return shape_errors
    errors = _validate_paths(tools) if tools else [_NO_TOOLS_ERROR]
    return errors + _validate_plugins(plugins)


def _entry_shape_errors(entries: Any, table: str) -> list[str]:
    """Return the problems with an array of tables that needs a name and source in each."""
    if not isinstance(entries, list):
        return [f"[[{table}]] must be a list of tables"]
    errors: list[str] = []
    for number, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            errors.append(f"[[{table}]] entry {number} must be a table: {entry!r}")
            continue
        errors.extend(
            f"[[{table}]] entry {number} needs a {key} string"
            for key in ("name", "source")
            if not isinstance(entry.get(key), str) or not entry[key].strip()
        )
    return [redact_credentials(error) for error in errors]


def _validate_paths(tools: list[dict[str, Any]]) -> list[str]:
    """Validate that all local source paths exist. Returns list of errors."""
    errors: list[str] = []
    for tool in tools:
        source = str(tool.get("source", ""))
        if _is_local_path(source):
            if not _expand(source).is_dir():
                hint = (
                    ". Check the clone warning above, then rerun setup."
                    if source == _clone_source(str(tool.get("name")))
                    else ""
                )
                errors.append(
                    f"[{tool.get('name')}] Path does not exist: {source}{hint}"
                )
        elif _extract_git_url(source) is None and not _INDEX_SOURCE.fullmatch(source):
            errors.append(
                f"[{tool.get('name')}] Source must be a local path or an index "
                f"package (an old git URL source moves to a clone on update): {source}"
            )
    return [redact_credentials(error) for error in errors]


def init_config() -> None:
    """Create a starter config file."""
    if config_path().exists():
        print(f"Config already exists at {config_path()}", file=sys.stderr)
        raise ExitReason("config_exists")
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(_default_config(), encoding="utf-8")
    print(f"Created {config_path()}")
    print("Edit it to add your tools and overlay paths, then run `llm-prompts setup`.")


def _run_install(env: SharedEnv, held: dict[str, Reason] | None = None) -> bool:
    """Run the shared env's install command, exiting on failure.

    Args:
        env: The shared env to install.
        held: When given, a failed install that leaves the old env whole
            records the env here instead of exiting.

    Returns:
        True if the install ran, False if it failed and the old env was kept.
    """
    result = subprocess.run(
        env.install_cmd, check=False, capture_output=True, text=True
    )
    if result.returncode == 0:
        return True
    print(result.stderr, end="")
    print(f"\nFailed: {env.name}", file=sys.stderr)
    env_dir = _uv_tools_dir() / env.name
    if (
        held is None
        or not (env_dir / "bin" / "python").exists()
        or _env_problem(env, env_dir) is not None
    ):
        raise ExitReason("tool_install_failed")
    held[env.name] = "tool_install_failed"
    return False


def _remove_member_envs(
    env: SharedEnv, *, dry_run: bool, before_removal: Callable[[], None]
) -> bool:
    """Uninstall the standalone uv tool envs that members had before sharing one.

    Args:
        env: The shared env whose members' own envs are removed.
        dry_run: Print what would be removed without running it.
        before_removal: Runs before each uninstall.

    Returns:
        True if any env was removed.
    """
    removed = False
    for member in env.members:
        if not (_uv_tools_dir() / member).is_dir():
            continue
        command = ["uv", "tool", "uninstall", member]
        if dry_run:
            print(f"[{member}] {' '.join(command)}")
            continue
        before_removal()
        result = subprocess.run(command, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            print(result.stderr, end="")
        else:
            print(f"[{member}] removed old tool env")
            removed = True
    return removed


def run_setup(
    tool_filter: str | None = None,
    *,
    dry_run: bool = False,
    force_reinstall: set[str] | None = None,
    hold: Collection[str] = (),
    held: dict[str, Reason] | None = None,
) -> bool:
    """Install all configured tools into one shared uv tool env.

    Args:
        tool_filter: Reinstall the whole env from scratch, if a configured tool
            with this name is given.
        dry_run: Print commands without running them.
        force_reinstall: Names of tools whose change must skip the upgrade path
            and run a full reinstall.
        hold: Names of sources whose update check failed. The upgrade does not
            reinstall them, and a run that needs a full install stops instead
            when it would fetch a held git dependency that is not a configured tool.
        held: When given, collects each source or env the run left at its
            installed version, instead of stopping on a full install that would
            fetch a held source, or a failed install that leaves the old env able to start.

    Returns:
        True if any packages were upgraded or installed.
    """
    force_reinstall = force_reinstall or set()
    tools = _load_config()

    from . import clones

    pending = clones.clone_missing(tools, dry_run=dry_run)
    errors = _validate_paths([tool for tool in tools if tool["name"] not in pending])
    if errors:
        for err in errors:
            print(err, file=sys.stderr)
        raise ExitReason("invalid_tool_paths")
    clones.block_on_installed_edits(tools, dry_run=dry_run)
    if clones.migrate(tools, dry_run=dry_run):
        tools = _load_config()
    if dry_run:
        tools = [
            {**tool, "source": _clone_source(str(tool["name"]))}
            if _extract_git_url(str(tool["source"]))
            else tool
            for tool in tools
        ]

    _require_uv()
    if tool_filter:
        if tool_filter not in {str(tool["name"]) for tool in tools}:
            print(f"No tool named '{tool_filter}' in config.", file=sys.stderr)
            raise ExitReason("tool_not_configured")
        force_reinstall = {str(tools[0]["name"])}
    package_names = {str(tool["name"]): package_name(tool) for tool in tools}
    force_reinstall = {package_names.get(n, n) for n in force_reinstall}

    changed_local = detect_changed_local_tools(tools)
    hold = {*hold, *(held or {})}
    env = _build_commands(tools, changed_local, hold)
    with _last_good(env, dry_run=dry_run) as keep_env:
        name = env.name
        unheld = [tool for tool in tools if tool["name"] not in hold]

        changed = False
        needs_install = (
            name in force_reinstall
            or any(member in force_reinstall for member in env.members)
            or _sources_drifted(name, unheld)
        )
        if not needs_install:
            print(f"\n[{name}] {' '.join(env.upgrade_cmd)}")
            if dry_run:
                print(f"[{name}] (fallback) {' '.join(env.install_cmd)}")
                return False
            result = subprocess.run(
                env.upgrade_cmd, check=False, capture_output=True, text=True
            )
            if result.returncode == 0:
                if changed_local or "Nothing to upgrade" not in result.stderr:
                    print(result.stdout, end="")
                    changed = True
                needs_install = _has_drifted(env)
                if needs_install:
                    print(
                        f"[{name}] Missing members or scripts, running full install..."
                    )
            else:
                print(result.stdout, end="")
                print(f"[{name}] Upgrade failed, falling back to full install...")
                needs_install = True

        held_fetches: list[str] = []
        if needs_install and hold:
            git_dependencies = set(_git_dependencies(tools)) - set(
                package_names.values()
            )
            held_fetches = sorted(
                n for n in hold if _canonical_name(n) in git_dependencies
            )
        if held_fetches:
            print(
                f"[{name}] A full install would fetch {', '.join(held_fetches)}, whose update "
                "check failed. Run `llm-prompts update` once they are reachable.",
                file=sys.stderr,
            )
            if held is None or _env_problem(env, _uv_tools_dir() / name) is not None:
                raise ExitReason("held_source_needs_install")
            held[name] = "held_source_needs_install"
            return changed

        if needs_install:
            print(f"\n[{name}] {' '.join(env.install_cmd)}")
            if not dry_run:
                if not _run_install(env, held):
                    return changed
                changed = True

        if _remove_member_envs(env, dry_run=dry_run, before_removal=keep_env):
            _run_install(env)

        if not dry_run:
            changed = _repair_unstartable(env) or changed
    if not dry_run:
        print("\nAll tools installed successfully.")
        write_pyproject_stamp()
        write_checkout_stamp(tools)
        telemetry_core.record_public_sources(tools)
    return changed
