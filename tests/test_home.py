"""Tests for the llm-prompts folders and the copy of their old files."""

from __future__ import annotations

import errno
import shutil
from pathlib import Path

import pytest
from platformdirs import user_data_dir

from llm_prompts import home as home_module
from llm_prompts import tool_paths
from llm_prompts.benchmark import paths
from llm_prompts.home import Home


def _tool(base: Path, kind: str) -> Path:
    return base / "llm-prompts" / kind


def _xdg(kind: str) -> Path:
    return tool_paths.tool_dir("llm-prompts", kind)


def test_folders_sit_under_the_shared_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(tool_paths.ROOT_ENV, str(tmp_path))
    home = Home()

    assert home.tool_dir("config") == _tool(tmp_path, "config")
    assert home.live_dir("cache") == _tool(tmp_path, "cache")


def test_an_install_root_holds_its_own_shared_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv(tool_paths.ROOT_ENV, str(tmp_path / "live"))
    home = Home()
    home.root = tmp_path / "install"

    assert home.tool_dir("data") == tmp_path / "install" / ".local/share/llm-prompts"
    assert home.tool_dir("config") == tmp_path / "install" / ".config/llm-prompts"
    assert home.live_dir("state") == _tool(tmp_path / "live", "state")


def test_a_process_outside_the_installed_tool_copies_nothing(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("llm_prompts.setup._running_as_installed_tool", lambda: False)
    old = isolated_home / ".config" / "llm-prompts" / "receipts.json"
    old.parent.mkdir(parents=True)
    old.write_text("x", encoding="utf-8")

    assert not (Home().tool_dir("data") / "receipts.json").exists()
    assert old.exists()


def test_copies_old_files_into_their_kind_folders(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("llm_prompts.setup._running_as_installed_tool", lambda: True)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_data = Path(user_data_dir("llm-prompts"))
    old_watch = isolated_home / ".cache" / "llm-prompts" / "watch"
    for path in (
        old_config / "config.toml",
        old_config / "receipts.json.lock",
        old_config / "telemetry.json",
        old_data / "auto-update.log",
        old_watch / "pr.json",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")

    home = Home()

    assert (home.tool_dir("config") / "config.toml").exists()
    assert (home.tool_dir("data") / "receipts.json.lock").exists()
    assert (home.tool_dir("state") / "telemetry.json").exists()
    assert (home.tool_dir("state") / "auto-update.log").exists()
    assert (home.tool_dir("cache") / "watch" / "pr.json").exists()
    assert sorted(p.name for p in old_config.iterdir()) == [
        "config.toml",
        "receipts.json.lock",
        "telemetry.json",
    ]


def _installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("llm_prompts.setup._running_as_installed_tool", lambda: True)


def test_a_root_override_copies_none_of_the_user_files_from_before_the_shared_root(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_config.mkdir(parents=True)
    (old_config / "receipts.json").write_text("x", encoding="utf-8")
    monkeypatch.setenv(tool_paths.ROOT_ENV, str(tmp_path / "root"))

    assert Home().tool_dir("data") == _tool(tmp_path / "root", "data")
    assert not (_tool(tmp_path / "root", "data") / "receipts.json").exists()


def test_ready_folders_copy_none_of_the_files_from_before_the_shared_root(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_config.mkdir(parents=True)
    (old_config / "receipts.json").write_text("x", encoding="utf-8")
    for kind in ("data", "state", "cache"):
        _xdg(kind).mkdir(parents=True)
        (_xdg(kind) / ".migrated").touch()
    monkeypatch.setattr(Home, "_old_paths", lambda *_: pytest.fail("scanned"))

    assert Home().tool_dir("data") == _xdg("data")
    assert not (_xdg("data") / "receipts.json").exists()


def test_a_symlink_to_an_old_file_is_copied_as_an_independent_file(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old_data = Path(user_data_dir("llm-prompts"))
    old_data.mkdir(parents=True)
    legacy_log = isolated_home / ".config" / "llm-prompts" / "update.log"
    legacy_log.parent.mkdir(parents=True)
    legacy_log.write_text("old", encoding="utf-8")
    (old_data / "auto-update.log").symlink_to(legacy_log)

    copy = Home().tool_dir("state") / "auto-update.log"
    copy.write_text("new", encoding="utf-8")

    assert not copy.is_symlink()
    assert legacy_log.read_text(encoding="utf-8") == "old"


def test_a_failed_copy_is_reported_and_the_old_folder_stays_in_use(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_config.mkdir(parents=True)
    (old_config / "receipts.json").write_text("x", encoding="utf-8")
    with monkeypatch.context() as patch:
        patch.setattr(shutil, "copy2", _fail_copy)
        home = Home()

        assert home.tool_dir("data", "receipts.json") == old_config / "receipts.json"
    assert "denied" in capsys.readouterr().err

    assert (Home().tool_dir("data") / "receipts.json").read_text(
        encoding="utf-8"
    ) == "x"
    assert Home().tool_dir("data") == _xdg("data")


def _fail_copy(*_: object, **__: object) -> None:
    raise PermissionError(errno.EACCES, "denied")


def test_old_benchmark_output_and_variants_are_copied(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    results = isolated_home / ".local" / "state" / "llm-prompts" / "benchmark"
    variant = isolated_home / ".cache" / "llm-prompts" / "benchmark" / "variants"
    for path in (results / "runs" / "r1" / "results.jsonl", variant / "k" / "src"):
        path.parent.mkdir(parents=True)
        path.write_text("x", encoding="utf-8")
    monkeypatch.setattr(home_module, "_HOME", Home())

    assert (paths.runs_dir() / "r1" / "results.jsonl").exists()
    assert (paths.variant_dir("k") / "src").exists()
    assert paths.state_dir() == home_module.live_dir("state", "benchmark")


def test_a_failed_copy_keeps_each_state_file_at_its_old_place(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_data = Path(user_data_dir("llm-prompts"))
    old_state = isolated_home / ".local" / "state" / "llm-prompts" / "benchmark"
    old_cache = isolated_home / ".cache" / "llm-prompts" / "benchmark" / "variants"
    for path in (
        old_config / "telemetry.json",
        old_data / "auto-update.lock",
        old_state / "runs" / "r1",
        old_cache / "k",
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    monkeypatch.setattr(shutil, "copy2", _fail_copy)
    home = Home()

    assert home.live_dir("state", "auto-update.lock") == old_data / "auto-update.lock"
    assert home.live_dir("state", "telemetry.json") == old_config / "telemetry.json"
    assert home.live_dir("state", "benchmark") == old_state
    assert home.live_dir("cache", "benchmark") == old_cache.parent


def test_a_folder_that_copies_is_used_while_another_keeps_its_old_files(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    for name in ("receipts.json", "telemetry.json"):
        old_config.mkdir(parents=True, exist_ok=True)
        (old_config / name).write_text("x", encoding="utf-8")
    real_copy = shutil.copy2

    def copy(source: Path, target: Path) -> object:
        if Path(source).name == "telemetry.json":
            _fail_copy()
        return real_copy(source, target)

    monkeypatch.setattr(shutil, "copy2", copy)
    home = Home()

    assert (home.tool_dir("data") / "receipts.json").exists()
    assert home.tool_dir("data") == _xdg("data")
    assert home.live_dir("state", "telemetry.json") == old_config / "telemetry.json"


def test_a_folder_with_nothing_to_copy_uses_its_new_path(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)

    assert Home().tool_dir("state") == _xdg("state")


def test_a_root_that_cannot_be_created_is_reported_and_old_folders_stay_in_use(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _installed(monkeypatch)
    blocker = isolated_home / "blocker"
    blocker.write_text("", encoding="utf-8")
    old_config = isolated_home / ".config" / "llm-prompts"
    old_config.mkdir(parents=True)
    (old_config / "receipts.json").write_text("x", encoding="utf-8")
    monkeypatch.setenv("XDG_DATA_HOME", str(blocker / "data"))

    assert Home().tool_dir("data") == old_config
    assert "llm-prompts could not copy" in capsys.readouterr().err


def test_an_unreadable_new_folder_is_reported_and_old_folders_stay_in_use(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_config.mkdir(parents=True)
    (old_config / "receipts.json").write_text("x", encoding="utf-8")
    unreadable = _xdg("data")
    unreadable.mkdir(parents=True)
    unreadable.chmod(0)
    try:
        assert Home().tool_dir("data") == old_config
    finally:
        unreadable.chmod(0o700)
    assert "llm-prompts could not copy" in capsys.readouterr().err


def test_an_error_in_one_folder_keeps_a_published_folder_on_its_new_path(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old_config = isolated_home / ".config" / "llm-prompts"
    old_config.mkdir(parents=True)
    for name in ("receipts.json", "telemetry.json"):
        (old_config / name).write_text("x", encoding="utf-8")
    state = _xdg("state")
    state.parent.mkdir(parents=True)
    state.write_text("blocker", encoding="utf-8")
    home = Home()

    assert (home.tool_dir("data") / "receipts.json").exists()
    assert home.live_dir("state", "telemetry.json") == old_config / "telemetry.json"


def _write(*paths: Path) -> None:
    for path in paths:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("new", encoding="utf-8")


def test_copies_the_shared_root_folders_into_the_xdg_folders(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old = tool_paths.root() / "llm-prompts"
    stale = isolated_home / ".config" / "llm-prompts" / "receipts.json"
    _write(old / "config" / "config.toml", old / "state" / "telemetry.json")
    stale.parent.mkdir(parents=True, exist_ok=True)
    stale.write_text("stale", encoding="utf-8")
    home = Home()

    assert (home.config_dir() / "config.toml").read_text(encoding="utf-8") == "new"
    assert (home.tool_dir("state") / "telemetry.json").exists()
    assert not (home.tool_dir("data") / "receipts.json").exists()
    assert tool_paths.root().is_dir()


def test_a_failed_shared_root_copy_keeps_the_shared_root_folder_in_use(
    isolated_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _installed(monkeypatch)
    old = tool_paths.root() / "llm-prompts"
    _write(old / "config" / "config.toml")
    monkeypatch.setattr(shutil, "copy2", _fail_copy)

    assert Home().config_dir() == old / "config"


def test_an_install_root_copies_its_shared_root_folders(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _installed(monkeypatch)
    old = tool_paths.root(home=tmp_path) / "llm-prompts"
    _write(old / "config" / "config.toml")
    home = Home()
    home.root = tmp_path

    assert (home.config_dir() / "config.toml").exists()
    assert home.config_dir() == tmp_path / ".config" / "llm-prompts"
