"""Tests for the automatic update at session start."""

import fcntl
import io
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from conftest import FakeSubprocess, run_capturing_exit, spooled_events

from llm_prompts import cli
from llm_prompts.git.main_sync import point_upstream
from llm_prompts.tools import auto_update, plugins


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _checkout(tmp_path: Path) -> Path:
    """Return a clone of a remote whose release tag the clone's main sits on."""
    remote = tmp_path / "remote"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    _git(remote, "commit", "-q", "--allow-empty", "-m", "base")
    _git(remote, "tag", "v0.1.0")
    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "-q", str(remote), str(clone)], check=True, capture_output=True
    )
    point_upstream(clone)
    return clone


def _config(config_dir: Path, source: Path, extra: str = "") -> None:
    (config_dir / "config.toml").write_text(
        f'{extra}[[tools]]\nname = "llm-prompts"\nsource = "{source}"\n',
        encoding="utf-8",
    )


def test_a_running_fork_does_not_block(
    tmp_path: Path, isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _config(isolated_config_dir, Path("git+https://example.invalid/x.git"))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "agent"))
    run = tmp_path / "agent" / "pi-context" / "run"
    run.mkdir(parents=True)
    (run / "handshake.json").write_text("{}", encoding="utf-8")
    assert auto_update.blocker("") is None


@pytest.mark.real_io
def test_a_clean_local_checkout_does_not_block(
    tmp_path: Path, isolated_config_dir: Path
) -> None:
    _config(isolated_config_dir, _checkout(tmp_path))
    assert auto_update.blocker("") is None


def _diverged(tmp_path: Path, edit: str) -> list[Path]:
    """Return two clones holding the same local commit and uncommitted edit of ``edit``, behind a new release."""
    remote = tmp_path / "remote"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    (remote / "shared.txt").write_text("base\n")
    _git(remote, "add", "shared.txt")
    _git(remote, "commit", "-q", "-m", "base")
    _git(remote, "tag", "v0.1.0")
    clones = []
    for name in ("manual", "auto"):
        clone = tmp_path / name
        subprocess.run(
            ["git", "clone", "-q", str(remote), str(clone)],
            check=True,
            capture_output=True,
        )
        (clone / "local.txt").write_text("local\n")
        _git(clone, "add", "local.txt")
        _git(clone, "commit", "-q", "-m", "local change")
        (clone / edit).write_text("edited\n")
        clones.append(clone)
    (remote / "shared.txt").write_text("up\n")
    _git(remote, "commit", "-q", "-am", "upstream change")
    _git(remote, "tag", "v0.2.0")
    return clones


def _state(repo: Path) -> tuple[str, ...]:
    return (
        _git(repo, "log", "--format=%s"),
        _git(repo, "status", "--porcelain"),
        _git(repo, "stash", "list"),
        *(p.read_text() for p in sorted(repo.glob("*.txt"))),
    )


@pytest.mark.real_io
@pytest.mark.parametrize("edit", ["local.txt", "shared.txt"])
def test_auto_and_manual_update_give_the_same_result_on_the_same_checkout(
    tmp_path: Path,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    edit: str,
) -> None:
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_DATE", "2026-01-01T00:00:00Z")
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(auto_update, "_fingerprint", lambda: "")
    manual, auto = _diverged(tmp_path, edit)
    _config(isolated_config_dir, manual)
    manual_code, manual_output = _update()
    _config(isolated_config_dir, auto)
    run = subprocess.run

    def update_in_process(
        argv: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        if argv[1:3] != ["update", "--auto"]:
            return run(argv, **kwargs)  # type: ignore[call-overload,no-any-return]
        code, output = _update(*argv[2:])
        return subprocess.CompletedProcess(argv, int(code or 0), output, "")

    monkeypatch.setattr(subprocess, "run", update_in_process)
    auto_update.run("")
    log = (tmp_path / "auto-update.log").read_text(encoding="utf-8")
    assert log.partition("\n")[2] == manual_output.replace(str(manual), str(auto))
    assert auto_update.failure("") == (
        None if manual_code is None else manual_output.strip().splitlines()[-1]
    )
    assert _state(manual) == _state(auto)


def _update(*args: str) -> tuple[int | str | None, str]:
    """Run ``llm-prompts update`` in this process with the install mocked, and return its exit code and output."""
    output = io.StringIO()
    with (
        patch("sys.argv", ["llm-prompts", "update", *args]),
        patch(
            "llm_prompts.render.manifest.read_manifest",
            return_value={"kiro": {"files": []}},
        ),
        patch("llm_prompts.tools.setup.detect_stale_local_tools", return_value=set()),
        patch("llm_prompts.tools.setup.run_setup", return_value=False),
        patch("llm_prompts.install.main", return_value=frozenset()),
        patch("llm_prompts.tools.plugins.pull_plugin_sources", return_value={}),
        redirect_stdout(output),
        redirect_stderr(output),
    ):
        code = run_capturing_exit(cli.main)
    return code, output.getvalue()


def test_turning_it_off_blocks(isolated_config_dir: Path) -> None:
    _config(
        isolated_config_dir,
        Path("git+https://example.invalid/x.git"),
        "[update]\nauto = false\n\n",
    )
    assert auto_update.blocker("") == "off"


def test_no_config_blocks() -> None:
    assert auto_update.blocker("") == "off"


def test_a_failed_run_blocks_a_rerun_until_the_versions_move(
    tmp_path: Path, isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    _config(isolated_config_dir, Path("git+https://example.invalid/x.git"))
    auto_update.record_failure("v1", "could not fetch")
    assert auto_update.blocker("v1") == "failed"
    assert auto_update.failure("v1") == "could not fetch"
    assert auto_update.blocker("v2") is None
    assert auto_update.failure("v2") is None


def test_start_spawns_a_detached_update_only_when_nothing_blocks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spawned: list[dict[str, object]] = []
    monkeypatch.setattr(
        subprocess, "Popen", lambda argv, **kwargs: spawned.append(kwargs)
    )
    monkeypatch.setattr(auto_update, "held_checkouts", list)
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: "off")
    assert auto_update.start("v1") == ("off", [])
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: None)
    assert auto_update.start("v1") == ("started", [])
    assert len(spawned) == 1 and spawned[0]["start_new_session"] is True


def _is_update(argv: list[str]) -> bool:
    return argv[-2:] == ["update", "--auto"]


@pytest.fixture
def unblocked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the state at tmp_path, leave nothing blocking a run, and report the versions as v2 after it."""
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: None)
    monkeypatch.setattr(auto_update, "_fingerprint", lambda: "v2")
    return tmp_path


def test_a_failed_network_call_records_the_reason_and_logs_the_output(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    fake_subprocess.on_match(
        _is_update, stdout="Checking...\n[llm-prompts] could not fetch\n", returncode=1
    )
    auto_update.run("v2")
    assert auto_update.failure("v2") == "[llm-prompts] could not fetch"
    assert "could not fetch" in (unblocked / "auto-update.log").read_text()


def test_a_partial_update_is_recorded_and_not_retried_at_its_new_versions(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    held = "Updated except: core (could not fetch upstream)"
    fake_subprocess.on_match(
        _is_update, stdout=f"{held}\n", returncode=cli.PARTIAL_UPDATE_EXIT
    )
    auto_update.run("v1")
    assert auto_update.failure("v2") == held


def test_a_partial_update_records_its_summary_line_not_later_error_output(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    held = "Updated except: core (could not fetch upstream)"
    fake_subprocess.on_match(
        _is_update,
        stdout=f"{held}\n",
        stderr="[tool] Could not list release tags.\n",
        returncode=cli.PARTIAL_UPDATE_EXIT,
    )
    auto_update.run("v1")
    assert auto_update.failure("v2") == held


def test_a_run_logs_its_start_before_the_update_runs(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    logged: list[str] = []
    fake_subprocess.on_match(
        _is_update,
        stdout="Updated\n",
        side_effect=lambda argv, kwargs: logged.append(
            (unblocked / "auto-update.log").read_text()
        ),
    )
    auto_update.run("v1")
    assert logged[0].startswith("Started at ")
    log = (unblocked / "auto-update.log").read_text()
    assert log.startswith(logged[0]) and log.endswith("Updated\n")


def _reported(telemetry_popen: MagicMock) -> dict[str, object]:
    properties: dict[str, object] = spooled_events(telemetry_popen)[-1]["properties"]
    return properties


def test_a_run_blocked_after_taking_the_lock_reports_what_blocked_it(
    unblocked: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
    telemetry_popen: MagicMock,
) -> None:
    monkeypatch.setattr(
        "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
    )
    monkeypatch.setattr(
        auto_update,
        "blocker",
        lambda fingerprint: "session",
    )
    auto_update.run("v1")
    properties = _reported(telemetry_popen)
    assert (properties["command"], properties["flags"]) == ("update", ["--auto"])
    assert (properties["outcome"], properties["auto_update"]) == ("blocked", "session")
    assert properties["trigger"] == "auto"
    log = (unblocked / "auto-update.log").read_text()
    assert log.startswith("Blocked at ") and log.endswith(": session\n")


@pytest.mark.parametrize(
    ("blocked", "reason"),
    [("off", "automatic updates are off"), ("failed", "could not fetch")],
)
def test_a_blocked_start_adds_one_line_naming_the_outcome_and_reason(
    unblocked: Path, monkeypatch: pytest.MonkeyPatch, blocked: str, reason: str
) -> None:
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: blocked)
    if blocked == "failed":
        auto_update.record_failure("v1", "could not fetch")
    (unblocked / "auto-update.log").write_text("Started at t\nerror: could not fetch\n")
    assert auto_update.start("v1") == (blocked, [])
    lines = (unblocked / "auto-update.log").read_text().splitlines()
    assert lines[:2] == ["Started at t", "error: could not fetch"]
    assert len(lines) == 3 and lines[2].startswith("Blocked at ")
    assert f": {blocked}: " in lines[2] and reason in lines[2]


def test_repeated_blocked_starts_keep_only_the_latest_blocked_line(
    unblocked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: "off")
    (unblocked / "auto-update.log").write_text("Started at t\nerror: could not fetch\n")
    for _ in range(3):
        auto_update.start("v1")
    lines = (unblocked / "auto-update.log").read_text().splitlines()
    assert lines[:2] == ["Started at t", "error: could not fetch"]
    assert len(lines) == 3 and lines[2].startswith("Blocked at ")


def test_a_blocked_start_while_another_process_updates_leaves_its_log_alone(
    unblocked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: "off")
    (unblocked / "auto-update.log").write_text("Started at t\n")
    with _held_by_another_process():
        assert auto_update.start("v1") == ("off", [])
    assert (unblocked / "auto-update.log").read_text() == "Started at t\n"


def test_a_blocked_start_that_cannot_write_its_log_still_reports_the_blocker(
    unblocked: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: "off")
    (unblocked / "auto-update.log").mkdir()
    assert auto_update.start("v1") == ("off", [])


def test_a_run_logs_each_checkout_it_holds_and_why(
    unblocked: Path, monkeypatch: pytest.MonkeyPatch, fake_subprocess: FakeSubprocess
) -> None:
    monkeypatch.setattr(
        auto_update,
        "held_checkouts",
        lambda: [("session", "cline-hooks"), ("local-changes", "plugin:p")],
    )
    fake_subprocess.on_match(
        lambda argv: argv[1:3] == ["update", "--auto"], stdout="Updated\n"
    )
    auto_update.run("v1")
    lines = (unblocked / "auto-update.log").read_text().splitlines()
    assert lines[1:] == [
        "Held cline-hooks: session",
        "Held plugin:p: local-changes",
        "Updated",
    ]


def test_a_run_while_another_holds_the_lock_reports_it_stopped(
    unblocked: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
    telemetry_popen: MagicMock,
) -> None:
    monkeypatch.setattr(
        "llm_prompts.cli._get_installed_version", lambda _: (None, None, False)
    )
    (unblocked / "auto-update.log").write_text("Started at t\n")
    with _held_by_another_process():
        auto_update.run("v1")
    properties = _reported(telemetry_popen)
    assert (properties["outcome"], properties["exit_reason"]) == (
        "stopped",
        "update_running",
    )
    assert (unblocked / "auto-update.log").read_text() == "Started at t\n"


def test_a_successful_run_clears_an_old_failure(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    auto_update.record_failure("v2", "could not fetch")
    fake_subprocess.on_match(_is_update)
    auto_update.run("v1")
    assert auto_update.failure("v2") is None


@contextmanager
def _held_by_another_process() -> Iterator[None]:
    """Hold the update lock the way a separate process would: its own open file, no handed-over fd."""
    auto_update.state_dir().mkdir(parents=True, exist_ok=True)
    with (auto_update.state_dir() / "auto-update.lock").open("a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def test_a_run_while_another_process_holds_the_lock_skips_the_update(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    fake_subprocess.on_match(_is_update)
    with _held_by_another_process():
        auto_update.run("v1")
    assert not fake_subprocess.matching("update")


def test_a_run_rechecks_what_blocks_it_after_taking_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fake_subprocess: FakeSubprocess
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: "off")
    fake_subprocess.on_match(_is_update)
    auto_update.run("v1")
    assert not fake_subprocess.matching("update")


def test_a_non_bool_auto_setting_blocks(isolated_config_dir: Path) -> None:
    _config(
        isolated_config_dir,
        Path("git+https://example.invalid/x.git"),
        '[update]\nauto = "no"\n\n',
    )
    assert auto_update.blocker("") == "off"


def test_a_non_table_update_setting_blocks(isolated_config_dir: Path) -> None:
    _config(
        isolated_config_dir, Path("git+https://example.invalid/x.git"), "update = 1\n\n"
    )
    assert auto_update.blocker("") == "off"


@pytest.mark.real_io
def test_a_live_session_holds_only_the_checkout_it_uses(
    tmp_path: Path, isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = _checkout(tmp_path)
    _config(isolated_config_dir, clone)
    locks = tmp_path / "checkout-locks.json"
    monkeypatch.setattr(auto_update, "_CHECKOUT_LOCKS", locks)
    held = {
        "git_dir": str(clone / ".git"),
        "name": "",
        "session": "s",
        "pid": os.getpid(),
    }
    locks.write_text(json.dumps([{**held, "at": time.time() - 3600}]))
    assert auto_update.held_checkouts() == []
    locks.write_text(json.dumps([{**held, "at": time.time()}]))
    assert auto_update.blocker("") is None
    assert auto_update.held_checkouts() == [("session", "llm-prompts")]


@pytest.mark.parametrize(
    "argv",
    [
        ["update"],
        ["update", "--only", "x.md"],
        ["install", "kiro"],
        ["setup"],
        ["contribute", "sync", "--apply"],
    ],
)
def test_a_command_that_installs_refuses_while_another_holds_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    with _held_by_another_process(), patch("sys.argv", ["llm-prompts", *argv]):
        assert "Another llm-prompts update is running" in str(
            run_capturing_exit(cli.main)
        )


def test_an_update_refuses_with_a_retry_note_while_an_update_check_holds_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    with (
        auto_update.lock(check=True),
        patch("sys.argv", ["llm-prompts", "update", "--only", "x.md"]),
    ):
        del os.environ[auto_update.LOCK_FD_ENV]
        assert auto_update.UPDATE_CHECKING in str(run_capturing_exit(cli.main))


def test_an_update_check_refuses_while_another_holds_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    with (
        _held_by_another_process(),
        patch("sys.argv", ["llm-prompts", "update", "--check"]),
        patch("llm_prompts.cli._collect_update_messages") as collect,
    ):
        assert auto_update.UPDATE_RUNNING in str(run_capturing_exit(cli.main))
    collect.assert_not_called()


def _plugin_checkout(tmp_path: Path, isolated_config_dir: Path) -> Path:
    """Clone a remote into the plugin-sources dir and list it as a plugin."""
    remote = tmp_path / "plugin-remote"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    _git(remote, "commit", "-q", "--allow-empty", "-m", "base")
    checkout = plugins._checkout_dir("p")
    checkout.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "clone", "-q", str(remote), str(checkout)],
        check=True,
        capture_output=True,
    )
    (isolated_config_dir / "config.toml").write_text(
        f'[[plugins]]\nname = "p"\nsource = "git+file://{remote}"\n',
        encoding="utf-8",
    )
    return checkout


@pytest.mark.real_io
def test_a_plugin_checkout_with_edits_or_unpushed_commits_is_held(
    tmp_path: Path, isolated_config_dir: Path
) -> None:
    checkout = _plugin_checkout(tmp_path, isolated_config_dir)
    assert auto_update.held_checkouts() == []
    _git(checkout, "commit", "-q", "--allow-empty", "-m", "mine")
    assert auto_update.held_checkouts() == [("local-changes", "plugin:p")]
    _git(checkout, "reset", "-q", "--hard", "HEAD~1")
    (checkout / "edit.txt").write_text("x")
    assert auto_update.held_checkouts() == [("local-changes", "plugin:p")]


@pytest.mark.real_io
def test_a_live_session_holding_a_plugin_checkout_holds_it(
    tmp_path: Path, isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout = _plugin_checkout(tmp_path, isolated_config_dir)
    locks = tmp_path / "checkout-locks.json"
    monkeypatch.setattr(auto_update, "_CHECKOUT_LOCKS", locks)
    locks.write_text(
        json.dumps(
            [{"git_dir": str(checkout / ".git"), "pid": os.getpid(), "at": time.time()}]
        )
    )
    assert auto_update.held_checkouts() == [("session", "plugin:p")]


def test_a_live_session_holds_its_checkout_while_the_others_update(
    unblocked: Path,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
) -> None:
    clone = unblocked / "clone"
    _config(isolated_config_dir, clone)
    locks = unblocked / "checkout-locks.json"
    monkeypatch.setattr(auto_update, "_CHECKOUT_LOCKS", locks)
    locks.write_text(
        json.dumps(
            [{"git_dir": str(clone / ".git"), "pid": os.getpid(), "at": time.time()}]
        )
    )
    fake_subprocess.on_match(lambda argv: "update" in argv)
    auto_update.run("v2", ["plugin:p"])
    [argv] = [argv for argv, _ in fake_subprocess.calls if "update" in argv]
    assert argv[1:] == ["update", "--auto", "--hold=plugin:p", "--hold=llm-prompts"]


def test_a_held_checkout_the_lead_also_holds_is_held_once(
    unblocked: Path,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
) -> None:
    clone = unblocked / "clone"
    _config(isolated_config_dir, clone)
    locks = unblocked / "checkout-locks.json"
    monkeypatch.setattr(auto_update, "_CHECKOUT_LOCKS", locks)
    locks.write_text(
        json.dumps(
            [{"git_dir": str(clone / ".git"), "pid": os.getpid(), "at": time.time()}]
        )
    )
    fake_subprocess.on_match(lambda argv: "update" in argv)
    auto_update.run("v2", ["llm-prompts"])
    [argv] = [argv for argv, _ in fake_subprocess.calls if "update" in argv]
    assert argv[1:] == ["update", "--auto", "--hold=llm-prompts"]


def test_start_reports_and_hands_on_the_checkouts_it_holds(
    tmp_path: Path, isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clone = tmp_path / "clone"
    _config(isolated_config_dir, clone)
    locks = tmp_path / "checkout-locks.json"
    monkeypatch.setattr(auto_update, "_CHECKOUT_LOCKS", locks)
    locks.write_text(
        json.dumps(
            [{"git_dir": str(clone / ".git"), "pid": os.getpid(), "at": time.time()}]
        )
    )
    spawned: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda argv, **_: spawned.append(argv))
    monkeypatch.setattr(auto_update, "blocker", lambda fingerprint: None)
    assert auto_update.start("v1", ["plugin:p"]) == (
        "started",
        [("session", "llm-prompts")],
    )
    assert spawned[0][-3:] == ["v1", "plugin:p", "llm-prompts"]


@pytest.mark.real_io
def test_a_plugin_checkout_git_cannot_read_is_held(
    tmp_path: Path, isolated_config_dir: Path
) -> None:
    checkout = _plugin_checkout(tmp_path, isolated_config_dir)
    (checkout / ".git" / "index").write_text("not an index")
    assert auto_update.held_checkouts() == [("local-changes", "plugin:p")]


def test_the_update_runs_through_a_script_that_can_restart_itself(
    unblocked: Path, fake_subprocess: FakeSubprocess
) -> None:
    fake_subprocess.on_match(_is_update)
    auto_update.run("v1")
    [argv] = [argv for argv, _ in fake_subprocess.calls if _is_update(argv)]
    script = Path(argv[0])
    assert script.name == "llm-prompts" and os.access(script, os.X_OK)


_CHILD_TAKES_LOCK = (
    "from llm_prompts.tools import auto_update\n"
    "from pathlib import Path\n"
    "import sys\n"
    "auto_update.state_dir = lambda: Path(sys.argv[1])\n"
    "with auto_update.lock() as held:\n"
    "    print(held)\n"
)


@pytest.mark.real_io
@pytest.mark.parametrize(
    ("handed_over", "expected"), [(True, "True"), (False, "False")]
)
def test_a_child_keeps_the_lock_only_when_handed_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handed_over: bool, expected: str
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    with auto_update.lock() as held:
        assert held
        fd = int(os.environ[auto_update.LOCK_FD_ENV])
        child = subprocess.run(
            [sys.executable, "-c", _CHILD_TAKES_LOCK, str(tmp_path)],
            pass_fds=(fd,) if handed_over else (),
            capture_output=True,
            text=True,
            check=True,
        )
    assert child.stdout.strip() == expected
    assert auto_update.LOCK_FD_ENV not in os.environ


def test_the_lock_file_survives_a_restart_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    with auto_update.lock():
        assert os.get_inheritable(int(os.environ[auto_update.LOCK_FD_ENV]))


@pytest.mark.real_io
def test_install_hands_the_lock_to_its_no_update_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auto_update, "state_dir", lambda: tmp_path)
    child = tmp_path / "llm-prompts"
    child.write_text(
        f"#!{sys.executable}\n"
        + _CHILD_TAKES_LOCK.replace("sys.argv[1]", repr(str(tmp_path)))
        + "sys.exit(not held)\n"
    )
    child.chmod(0o755)
    monkeypatch.setattr(sys, "argv", [str(child), "install", "pi"])
    with (
        patch("llm_prompts.tools.setup.config_path") as config_path,
        patch("llm_prompts.tools.setup.detect_stale_local_tools", return_value=set()),
        patch("llm_prompts.tools.setup.run_setup", return_value=False),
    ):
        config_path.return_value.exists.return_value = True
        assert run_capturing_exit(cli.main) == 0
