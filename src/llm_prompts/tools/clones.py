"""Replace git-sourced tools with local clones, so edits to a tool's rules survive updates."""

from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

from .. import home
from ..common.exit_reason import ExitReason
from . import repos
from .setup import (
    GIT_TIMEOUT,
    _dist_infos,
    _extract_git_url,
    _normalize_origin,
    config_path,
    package_name,
    release_version,
)

CLONE_TIMEOUT = 10 * GIT_TIMEOUT
STALE_PARTIAL_AGE = 2 * CLONE_TIMEOUT
_PARTIAL_SUFFIX = ".partial"
_PACK_SUFFIXES = {".keep", ".pack", ".idx", ".rev"}
_MAX_EDITS_SHOWN = 3
_REF_FIX = "Set ref to a branch, tag or commit in the repository, then rerun."
_STRING_VALUE = r"""(?:"(?:[^"\\\n]|\\.)*"|'[^'\n]*')"""


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=GIT_TIMEOUT,
    )


def _warn(name: str, message: str) -> None:
    print(f"[{name}] {message}", file=sys.stderr)


def _edited_files(dist_info: Path) -> list[str]:
    """Return the files of an installed package that differ from the hashes in its RECORD."""
    edited = []
    for path, digest in (
        row[:2]
        for row in csv.reader(
            (dist_info / "RECORD").read_text(encoding="utf-8").splitlines()
        )
        if len(row) >= 2
    ):
        algorithm, _, expected = digest.partition("=")
        file = dist_info.parent / path
        if (
            algorithm != "sha256"
            or path.startswith("..")
            or "__pycache__" in file.parts
        ):
            continue
        try:
            actual = base64.urlsafe_b64encode(
                hashlib.sha256(file.read_bytes()).digest()
            )
        except OSError:
            edited.append(path)
            continue
        if actual.rstrip(b"=").decode() != expected:
            edited.append(path)
    return edited


def _installed_edits(owner: dict[str, Any], tool: dict[str, Any]) -> list[str]:
    """Return the files of the tool's copy in the shared env owned by ``owner`` that were edited after the install."""
    for dist_info in _dist_infos(package_name(owner), package_name(tool)):
        try:
            return _edited_files(dist_info)
        except (OSError, csv.Error, ValueError):
            continue
    return []


def _same_origin(clone: Path, git_url: str) -> bool:
    """Return whether ``clone`` is a git repository whose origin is ``git_url``."""
    result = _git(clone, "remote", "get-url", "origin")
    return result.returncode == 0 and _normalize_origin(
        result.stdout.strip()
    ) == _normalize_origin(git_url)


def _is_leftover(path: Path) -> bool:
    """Return whether ``path`` holds only the ``.git/objects/pack`` files a killed clone's git children recreate after its folder is removed."""

    def names(folder: Path) -> list[str]:
        return [entry.name for entry in folder.iterdir()] if folder.is_dir() else []

    pack = path / ".git" / "objects" / "pack"
    return (
        names(path) == [".git"]
        and names(path / ".git") == ["objects"]
        and names(path / ".git" / "objects") == ["pack"]
        and all(
            entry.is_file()
            and (entry.name.startswith("tmp_") or entry.suffix in _PACK_SUFFIXES)
            for entry in pack.iterdir()
        )
    )


def _is_taken(path: Path) -> bool:
    """Return whether ``path`` holds anything beyond an empty directory or the leftover of a killed clone."""
    return path.exists() and not (
        path.is_dir() and (not any(path.iterdir()) or _is_leftover(path))
    )


def _run_clone(git_url: str, dest: Path) -> int:
    """Run git clone in its own process group, killing the whole group if it outlasts ``CLONE_TIMEOUT`` or the wait is interrupted.

    Raises:
        subprocess.TimeoutExpired: When the clone outlasts ``CLONE_TIMEOUT``.
    """
    process = subprocess.Popen(
        ["git", "clone", "--quiet", git_url, str(dest)],
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        return process.wait(timeout=CLONE_TIMEOUT)
    except BaseException:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise


def _ref_commit(repo: Path, ref: str) -> str | None:
    """Return the commit ``ref``, a remote branch, tag or commit, names in ``repo``, or None if it names none."""
    for target in (f"refs/remotes/origin/{ref}", ref):
        result = _git(repo, "rev-parse", "--verify", "--quiet", f"{target}^{{commit}}")
        if result.returncode == 0:
            return result.stdout.strip()
    return None


def _follow_ref(clone: Path, ref: str) -> str | None:
    """Check out ``ref`` in a reused clone that holds no work of its own, and return why it could not, if it could not."""
    if (commit := _ref_commit(clone, ref)) is None:
        return f"its ref {ref} is not in {clone}. Fetch it there, or {_REF_FIX[0].lower()}{_REF_FIX[1:]}"
    if _git(clone, "rev-parse", "HEAD").stdout.strip() == commit:
        return None
    status = _git(clone, "status", "--porcelain")
    if (
        status.returncode
        or status.stdout.strip()
        or _git(
            clone, "rev-list", "-n1", "HEAD", "--not", "--remotes", "--tags"
        ).stdout.strip()
        or _git(clone, "reset", "--hard", "--quiet", commit).returncode
    ):
        return f"{clone} holds work of its own. Check out {ref} in {clone}, then rerun."
    return None


def _clone(git_url: str, dest: Path, ref: str) -> str | None:
    """Clone ``git_url`` to ``dest`` at ``ref``, else at its highest release tag, and return why it failed and how to fix it, if it did."""
    reach = (
        "Check that git can reach its repository, or clone it to "
        f"{dest} yourself{f' and check out {ref}' if ref else ''}, then rerun."
    )
    if dest.is_symlink() and not dest.exists():
        return f"{dest} is a link to no folder. Remove the link or make the folder it names, then rerun."
    try:
        target = dest.resolve() if dest.is_symlink() else dest
        target.parent.mkdir(parents=True, exist_ok=True)
        _remove_stale_partials(target)
        partial = Path(
            tempfile.mkdtemp(
                prefix=f".{target.name}.", suffix=_PARTIAL_SUFFIX, dir=target.parent
            )
        )
    except (OSError, RuntimeError):
        return f"clone failed. {reach}"
    try:
        if failure := _clone_at(git_url, partial, ref, reach):
            return failure
        if _is_taken(target):
            return f"{target} appeared during the clone. Move it away, then rerun."
        if target.exists():
            shutil.rmtree(target)
        partial.rename(target)
    except OSError:
        return f"clone failed. {reach}"
    finally:
        shutil.rmtree(partial, ignore_errors=True)
    return None


def _remove_stale_partials(dest: Path) -> None:
    """Delete the partial clones of ``dest`` that an earlier run left and that are too old to be another run's clone in progress."""
    cutoff = time.time() - STALE_PARTIAL_AGE
    own = re.compile(
        rf"\.{re.escape(dest.name)}\.[a-z0-9_]{{8}}{re.escape(_PARTIAL_SUFFIX)}"
    )
    for partial in dest.parent.iterdir():
        with contextlib.suppress(OSError):
            if (
                own.fullmatch(partial.name)
                and not partial.is_symlink()
                and partial.stat().st_mtime < cutoff
            ):
                shutil.rmtree(partial)


def _clone_at(git_url: str, dest: Path, ref: str, reach: str) -> str | None:
    """Clone ``git_url`` to the new folder ``dest`` and check out ``ref`` or the highest release tag, returning why it failed, if it did."""
    try:
        if _run_clone(git_url, dest) != 0:
            return f"clone failed. {reach}"
    except subprocess.TimeoutExpired:
        return f"clone took longer than {CLONE_TIMEOUT} seconds. {reach}"
    try:
        return _check_out(dest, ref)
    except subprocess.TimeoutExpired:
        return f"git took longer than {GIT_TIMEOUT} seconds in the new clone. {reach}"


def _check_out(dest: Path, ref: str) -> str | None:
    """Check out ``ref``, or else the highest release tag, in the new clone ``dest``, returning why it failed, if it did."""
    if ref:
        commit = _ref_commit(dest, ref)
        if (
            commit is None
            or _git(dest, "reset", "--hard", "--quiet", commit).returncode
        ):
            return f"its ref {ref} is not in the clone. {_REF_FIX}"
        return None
    releases = {
        version: tag
        for tag in _git(dest, "tag", "--list", "v*").stdout.split()
        if (version := release_version(tag))
    }
    if releases:
        _git(dest, "reset", "--hard", "--quiet", releases[max(releases)])
    return None


def _repoint(text: str, name: str, source: str, ref: str | None = None) -> str | None:
    """Return the config ``text`` with tool ``name``'s source set to ``source`` and any ``ref`` set, or ``None`` if only a change to anything else would do it."""
    newline = "\r\n" if "\r\n" in text else "\n"
    blocks = re.split(r"(?m)^(?=\[)", text)
    for index, block in enumerate(blocks):
        if block.startswith("[[tools]]") and re.search(
            rf"""(?m)^name\s*=\s*["']{re.escape(name)}["']\s*(?:#.*)?$""", block
        ):
            ref_line = re.compile(rf"(?m)^(ref\s*=\s*){_STRING_VALUE}")
            if ref and ref_line.search(block):
                block = ref_line.sub(lambda match: f'{match[1]}"{ref}"', block, count=1)
                added = ""
            else:
                added = f'{newline}ref = "{ref}"' if ref else ""
            blocks[index], count = re.subn(
                rf"(?m)^(source\s*=\s*){_STRING_VALUE}",
                lambda match, added=added: f'{match[1]}"{source}"{added}',
                block,
                count=1,
            )
            if count:
                return _checked("".join(blocks), text, name, source, ref)
    return None


def _checked(
    edited: str, original: str, name: str, source: str, ref: str | None
) -> str | None:
    """Return ``edited`` if it parses as ``original`` with only tool ``name``'s source changed and any ``ref`` added, else ``None``."""
    try:
        expected = tomllib.loads(original)
        actual = tomllib.loads(edited)
    except tomllib.TOMLDecodeError:
        return None
    for tool in expected.get("tools", []):
        if tool.get("name") == name:
            tool["source"] = source
            if ref:
                tool["ref"] = ref
    return edited if actual == expected else None


def _write_config(text: str) -> None:
    """Replace the config file with ``text`` atomically, keeping its permissions."""
    descriptor, temp = tempfile.mkstemp(dir=config_path().parent, suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        shutil.copymode(config_path(), temp)
        Path(temp).replace(config_path())
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _migratable(tool: dict[str, Any]) -> bool:
    """Return whether ``tool`` has a git source."""
    return _extract_git_url(str(tool.get("source", ""))) is not None


def block_on_installed_edits(
    tools: list[dict[str, Any]], *, dry_run: bool = False
) -> None:
    """Warn of each tool whose installed copy has edits, and stop the run before it reinstalls them away.

    A reinstall of the env every tool shares replaces every installed copy, so one tool with edits stops the whole run.
    Only git-sourced tools are checked: they are the ones a release or a migration changes.

    Args:
        tools: The configured tools.
        dry_run: Warn only, because a dry run changes nothing.

    Raises:
        ExitReason: When a tool has edits and ``dry_run`` is false.
    """
    if not any(_extract_git_url(str(tool.get("source", ""))) for tool in tools):
        return
    found = False
    for tool in tools:
        if edits := _installed_edits(tools[0], tool):
            shown = ", ".join(edits[:_MAX_EDITS_SHOWN])
            more = len(edits) - _MAX_EDITS_SHOWN
            _warn(
                str(tool["name"]),
                f"its installed copy has edits a reinstall would discard ({shown}{f', and {more} more' if more > 0 else ''}). "
                "Move them into a clone of its repository and point its source at the clone, then rerun setup.",
            )
            found = True
    if found and not dry_run:
        raise ExitReason("installed_edits")


def clone_missing(tools: list[dict[str, Any]], *, dry_run: bool = False) -> set[str]:
    """Clone each registry tool whose source is its default clone and that clone is missing.

    Args:
        tools: The configured tools.
        dry_run: Print what would be cloned without cloning.

    Returns:
        The names a dry run would clone.
    """
    pending: set[str] = set()
    for tool in tools:
        name = str(tool.get("name"))
        dest = home.clones_dir() / name
        if (
            name not in repos.TOOLS
            or tool.get("source") != home.tilde(dest)
            or _is_taken(dest)
        ):
            continue
        if dry_run:
            print(f"[{name}] would clone it to {dest}")
            pending.add(name)
        elif failure := _clone(repos.clone_url(name), dest, str(tool.get("ref") or "")):
            _warn(name, failure)
        else:
            print(f"[{name}] cloned it to {dest}")
    return pending


def migrate(tools: list[dict[str, Any]], *, dry_run: bool = False) -> bool:
    """Clone each git-sourced tool into the clones directory and point its config ``source`` at the clone.

    A clone of a source with a ref checks out that ref, and the config keeps the ref in ``ref`` so updates follow it.
    An existing clone of the same repository is reused as it is. Every tool that can migrate does, then the run stops if any could not.

    Args:
        tools: The configured tools.
        dry_run: Print what would change without cloning or editing the config.

    Returns:
        True if the config file changed.

    Raises:
        ExitReason: When a tool's folder holds anything but a clone of its repository, or its clone or config edit fails.
    """
    if not any(_migratable(tool) for tool in tools):
        return False
    text = config_path().read_bytes().decode("utf-8")
    changed = False
    failures: list[str] = []
    for tool in tools:
        if not _migratable(tool):
            continue
        name, source = str(tool["name"]), str(tool["source"])
        parsed = urlparse(str(_extract_git_url(source)))
        path, _, inline = parsed.path.partition("@")
        git_url = urlunparse(parsed._replace(path=path))
        ref = inline or str(tool.get("ref") or "")
        added = inline if inline and inline != tool.get("ref") else None
        dest = home.clones_dir() / name
        new_source = home.tilde(dest)
        if parsed.fragment:
            failures.append(
                f"[{name}] its source ends in #{parsed.fragment}, which a clone cannot keep. "
                f"Clone it to {dest} yourself and point its source at the folder it names, then rerun."
            )
            continue
        if dry_run:
            print(f'[{name}] would clone it to {dest} and set source = "{new_source}"')
            continue
        if _is_taken(dest):
            if not _same_origin(dest, git_url):
                failures.append(
                    f"[{name}] {dest} is not a clone of its repository. "
                    f"Move {dest} away, or point its source at a clone, then rerun."
                )
                continue
            if ref and (failure := _follow_ref(dest, ref)):
                failures.append(f"[{name}] {failure}")
                continue
            print(f"[{name}] reusing the clone at {dest}")
        elif failure := _clone(git_url, dest, ref):
            failures.append(f"[{name}] {failure}")
            continue
        else:
            print(f"[{name}] cloned it to {dest}")
        if (repointed := _repoint(text, name, new_source, added)) is None:
            ref_hint = f' and ref = "{added}"' if added else ""
            failures.append(
                f"[{name}] could not edit its source line in {config_path()}. "
                f'Set source = "{new_source}"{ref_hint} there, then rerun.'
            )
            continue
        text, changed = repointed, True
        print(f'[{name}] set source = "{new_source}" in {config_path()}')
    if changed:
        _write_config(text)
    if failures:
        raise ExitReason("source_migration_failed", "\n".join(failures))
    return changed
