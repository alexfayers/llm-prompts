"""The home directory every installed path is derived from."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from platformdirs import user_data_dir

from . import tool_paths
from .path_migration import MARKER, migrate, unready_kinds

TOOL = "llm-prompts"
_KIND_OF_OLD_CONFIG_FILE = {
    "contribute-worktrees.json": "data",
    "receipts.json": "data",
    "primary-blocks.json": "state",
    "telemetry.json": "state",
}
_OLD_DATA_FILES = (
    "auto-update.lock",
    "auto-update-failed.json",
    "auto-update.log",
    ".llm-prompts-pyproject-stamp",
    ".llm-prompts-checkout-stamp",
)


def _old_config_kind(name: str) -> str:
    bare = name.lstrip(".")
    return next(
        (
            kind
            for file, kind in _KIND_OF_OLD_CONFIG_FILE.items()
            if bare == file or bare.startswith(f"{file}.")
        ),
        "config",
    )


def _legacy_path(old_home: Path, kind: str, name: str) -> Path:
    """Return where ``name`` of the ``kind`` folder lived before the shared root."""
    if kind == "cache":
        return old_home / ".cache" / TOOL / name
    if kind == "state" and old_home == Path.home():
        if name == "benchmark":
            return old_home / ".local" / "state" / TOOL / name
        if name in _OLD_DATA_FILES:
            return Path(user_data_dir(TOOL)) / name
    return old_home / ".config" / TOOL / name


class Home:
    """The install root, or the user's home directory when none is set."""

    def __init__(self) -> None:
        """Start without an install root."""
        self.root: Path | None = None
        self._migrated: set[Path | None] = set()
        self._pre_root: set[Path | None] = set()
        self._on_old_paths: set[tuple[Path | None, str]] = set()

    def user_home(self) -> Path:
        """Return the install root, defaulting to the user's home directory."""
        return self.root or Path.home()

    def is_rooted(self) -> bool:
        """Return whether an install root replaces the user's home directory."""
        return self.root is not None

    def tool_dir(self, kind: str, name: str = "") -> Path:
        """Return ``name`` in the llm-prompts ``kind`` folder, under the install root when one is set."""
        if self.root is None:
            return self.live_dir(kind, name)
        return self._location(self.root, self.root, kind, name)

    def live_dir(self, kind: str, name: str = "") -> Path:
        """Return ``name`` in the user's llm-prompts ``kind`` folder, ignoring any install root."""
        return self._location(None, Path.home(), kind, name)

    def config_dir(self) -> Path:
        """Return the llm-prompts config directory under the install root."""
        return self.tool_dir("config")

    def _location(
        self, home: Path | None, old_home: Path, kind: str, name: str
    ) -> Path:
        """Return ``name`` in the ``kind`` folder, or its old place while the old files are not copied."""
        if home not in self._migrated:
            self._migrated.add(home)
            self._migrate(home, old_home)
        if (home, kind) in self._on_old_paths:
            if home in self._pre_root:
                return _legacy_path(old_home, kind, name)
            return tool_paths.old_tool_dir(TOOL, kind, home=home) / name
        return tool_paths.tool_dir(TOOL, kind, home=home) / name

    def _migrate(self, home: Path | None, old_home: Path) -> None:
        from .setup import _running_as_installed_tool

        folders = {
            kind: tool_paths.tool_dir(TOOL, kind, home=home)
            for kind in tool_paths.KINDS
        }
        copies = [
            (tool_paths.old_tool_dir(TOOL, kind, home=home), folders[kind])
            for kind in tool_paths.KINDS
        ]
        try:
            if self._before_root(home):
                self._pre_root.add(home)
                if not all(
                    (folders[kind] / MARKER).is_file()
                    for kind in ("data", "state", "cache")
                ):
                    copies += self._old_paths(folders, old_home)
            # shortcut: a run from outside the installed tool uses the new empty folders, and its first
            # write marks them ready, so the old files are never copied. Copy here too if that is reported.
            if not unready_kinds(folders, copies) or not _running_as_installed_tool():
                return
            failures = migrate(folders, copies)
        except OSError as error:
            failures = dict.fromkeys(
                unready_kinds(folders, copies) or tool_paths.KINDS,
                f"{error.filename or old_home}: {error.strerror or error}",
            )
        self._on_old_paths |= {(home, kind) for kind in failures}
        if failures:
            print(
                "llm-prompts could not copy its old files to its folders. "
                "It keeps using the old folders until the copy works:",
                *failures.values(),
                sep="\n  ",
                file=sys.stderr,
            )

    def _before_root(self, home: Path | None) -> bool:
        """Return whether the files may still be where they were before the shared root."""
        if home is None and os.environ.get(tool_paths.ROOT_ENV):
            return False
        return not os.path.exists(tool_paths.old_tool_dir(TOOL, "config", home=home))

    def _old_paths(
        self, folders: dict[str, Path], old_home: Path
    ) -> list[tuple[Path, Path]]:
        old_config = old_home / ".config" / TOOL
        copies = [
            (old, folders[_old_config_kind(old.name)] / old.name)
            for old in (sorted(old_config.iterdir()) if old_config.is_dir() else [])
        ]
        if old_home == Path.home():
            old_data = Path(user_data_dir(TOOL))
            copies += [
                (old_data / name, folders["state"] / name) for name in _OLD_DATA_FILES
            ]
            old_cache = old_home / ".cache" / TOOL
            copies += [
                (old_cache / "watch", folders["cache"] / "watch"),
                (
                    old_cache / "benchmark" / "variants",
                    folders["cache"] / "benchmark/variants",
                ),
                (
                    old_home / ".local" / "state" / TOOL / "benchmark",
                    folders["state"] / "benchmark",
                ),
            ]
        return copies


_HOME = Home()


def user_home() -> Path:
    """Return the install root, defaulting to the user's home directory."""
    return _HOME.user_home()


def clones_dir() -> Path:
    """Return the directory holding one clone per tool."""
    return user_home() / ".llm-prompts"


def tilde(path: Path) -> str:
    """Return ``path`` as ``~/...`` when it is under the user's home directory."""
    try:
        return f"~/{path.relative_to(Path.home())}"
    except ValueError:
        return str(path)


def is_rooted() -> bool:
    """Return whether an install root replaces the user's home directory."""
    return _HOME.is_rooted()


def config_dir() -> Path:
    """Return the llm-prompts config directory under the install root."""
    return _HOME.config_dir()


def data_dir(name: str = "") -> Path:
    """Return ``name`` in the llm-prompts data directory under the install root."""
    return _HOME.tool_dir("data", name)


def state_dir(name: str = "") -> Path:
    """Return ``name`` in the llm-prompts state directory under the install root."""
    return _HOME.tool_dir("state", name)


def live_dir(kind: str, name: str = "") -> Path:
    """Return ``name`` in the user's llm-prompts ``kind`` folder, ignoring any install root."""
    return _HOME.live_dir(kind, name)


def set_root(root: Path) -> None:
    """Use ``root`` as the home directory.

    Args:
        root: Directory to install under.
    """
    _HOME.root = root
