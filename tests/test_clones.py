"""Tests for migrating git-sourced tools to local clones."""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import time
import tomllib
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import FakeSubprocess

from llm_prompts.common.exit_reason import ExitReason
from llm_prompts.git import main_sync
from llm_prompts.tools import clones, repos, setup

pytestmark = pytest.mark.usefixtures("real_clone_migration")


@pytest.fixture(autouse=True)
def _package_names_are_tool_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clones, "package_name", lambda tool: str(tool["name"]))


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def remote(tmp_path: Path) -> Path:
    """A remote with a release tag and one commit after it."""
    remote = tmp_path / "remote"
    remote.mkdir()
    _git(remote, "init", "-q", "-b", "main")
    _git(remote, "commit", "-q", "--allow-empty", "-m", "base")
    _git(remote, "tag", "v0.1.0")
    _git(remote, "commit", "-q", "--allow-empty", "-m", "unreleased")
    return remote


def _write_config(config_dir: Path, *sources: str) -> None:
    blocks = "".join(
        f'# note {i}\n[[tools]]\nname = "tool{i}"\nsource = "{source}"\n\n'
        for i, source in enumerate(sources)
    )
    (config_dir / "config.toml").write_text(blocks, encoding="utf-8")


def _migrate(*, dry_run: bool = False) -> bool:
    return clones.migrate(setup._load_config(), dry_run=dry_run)


def _migration_fails(*, dry_run: bool = False) -> str:
    """Migrate, expecting it to stop, and return the stop's message."""
    with pytest.raises(ExitReason) as raised:
        _migrate(dry_run=dry_run)
    assert raised.value.reason == "source_migration_failed"
    return str(raised.value.code)


def _blocked(*, dry_run: bool = False) -> bool:
    try:
        clones.block_on_installed_edits(setup._load_config(), dry_run=dry_run)
    except ExitReason as raised:
        assert raised.reason == "installed_edits"
        return True
    return False


def _sources() -> list[str]:
    return [tool["source"] for tool in setup.read_config()["tools"]]


@pytest.fixture
def clone_shim(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str], Path]:
    """Put a git on PATH that runs a given shell body for `git clone`, with ``$dest`` set, and logs each clone."""
    real_git = shutil.which("git")
    bin_dir = tmp_path / "shim-bin"
    bin_dir.mkdir()
    log = tmp_path / "clones.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

    def install(body: str) -> Path:
        shim = bin_dir / "git"
        shim.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = clone ]; then\n'
            "  eval dest=\\${$#}\n"
            f'  echo "$GIT_TERMINAL_PROMPT $3" >> {log}\n'
            f"  {body}\n"
            "fi\n"
            f'exec {real_git} "$@"\n',
            encoding="utf-8",
        )
        shim.chmod(0o755)
        return log

    return install


def _leftover_of_a_killed_clone(dest: Path) -> None:
    """Leave what a git clone killed while indexing its pack leaves behind."""
    pack = dest / ".git" / "objects" / "pack"
    pack.mkdir(parents=True)
    (pack / "pack-0.keep").touch()
    (pack / "tmp_idx_0").touch()


@pytest.mark.real_io
def test_a_git_source_becomes_a_clone_at_its_release(
    remote: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _migrate() is True
    clone = isolated_home / ".llm-prompts" / "tool0"
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")
    assert _sources() == ["~/.llm-prompts/tool0"]
    assert "# note 0" in (isolated_config_dir / "config.toml").read_text("utf-8")
    out = capsys.readouterr().out
    assert f"[tool0] cloned it to {clone}" in out
    assert str(remote) not in out
    assert 'source = "~/.llm-prompts/tool0"' in out


@pytest.mark.real_io
def test_a_second_run_changes_nothing(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    _write_config(isolated_config_dir, f"git+file://{remote}")
    _migrate()
    clone = isolated_home / ".llm-prompts" / "tool0"
    (clone / "notes.txt").write_text("mine", encoding="utf-8")
    _git(clone, "commit", "-q", "--allow-empty", "-m", "local")
    head = _git(clone, "rev-parse", "HEAD")
    assert _migrate() is False
    assert _git(clone, "rev-parse", "HEAD") == head
    assert (clone / "notes.txt").read_text("utf-8") == "mine"


@pytest.mark.real_io
def test_an_existing_clone_with_local_edits_is_reused_untouched(
    remote: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    subprocess.run(
        ["git", "clone", "-q", f"file://{remote}", str(clone)],
        check=True,
        capture_output=True,
    )
    _git(clone, "commit", "-q", "--allow-empty", "-m", "local")
    (clone / "scratch.txt").write_text("mine", encoding="utf-8")
    head = _git(clone, "rev-parse", "HEAD")
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _migrate() is True
    assert _git(clone, "rev-parse", "HEAD") == head
    assert (clone / "scratch.txt").exists()
    assert _sources() == ["~/.llm-prompts/tool0"]
    assert f"reusing the clone at {clone}" in capsys.readouterr().out


@pytest.mark.real_io
def test_a_folder_holding_another_repository_stops_with_how_to_fix_it(
    remote: Path,
    tmp_path: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
) -> None:
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    clone = isolated_home / ".llm-prompts" / "tool0"
    clone.parent.mkdir()
    subprocess.run(
        ["git", "clone", "-q", str(other), str(clone)],
        check=True,
        capture_output=True,
    )
    _write_config(isolated_config_dir, f"git+file://{remote}")
    message = _migration_fails()
    assert _sources() == [f"git+file://{remote}"]
    assert f"[tool0] {clone} is not a clone of its repository" in message
    assert f"Move {clone} away" in message


@pytest.mark.real_io
def test_a_folder_holding_a_file_stops_the_migration(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    (isolated_home / ".llm-prompts").mkdir()
    (isolated_home / ".llm-prompts" / "tool0").write_text("x", encoding="utf-8")
    _write_config(isolated_config_dir, f"git+file://{remote}")
    _migration_fails()
    assert _sources() == [f"git+file://{remote}"]


@pytest.mark.real_io
def test_a_failed_clone_migrates_the_rest_then_stops(
    remote: Path,
    tmp_path: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
) -> None:
    missing = f"git+file://{tmp_path / 'missing'}"
    _write_config(isolated_config_dir, missing, f"git+file://{remote}")
    message = _migration_fails()
    assert _sources() == [missing, "~/.llm-prompts/tool1"]
    assert "[tool0] clone failed" in message
    assert "clone it to" in message


@pytest.mark.real_io
def test_a_source_with_an_inline_ref_becomes_a_clone_that_keeps_the_ref(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    _write_config(isolated_config_dir, f"git+file://{remote}@v0.1.0")
    assert _migrate() is True
    clone = isolated_home / ".llm-prompts" / "tool0"
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")
    assert setup.read_config()["tools"] == [
        {"name": "tool0", "source": "~/.llm-prompts/tool0", "ref": "v0.1.0"}
    ]
    assert main_sync.point_upstream(clone, "v0.1.0")
    assert _git(clone, "rev-parse", main_sync.UPSTREAM) == _git(
        remote, "rev-parse", "v0.1.0"
    )


@pytest.mark.real_io
def test_a_source_following_a_branch_becomes_a_clone_of_that_branch(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    _git(remote, "branch", "dev", "v0.1.0")
    (isolated_config_dir / "config.toml").write_text(
        f'[[tools]]\nname = "b"\nsource = "git+file://{remote}"\nref = "dev"\n\n'
        '[[tools]]\nname = "c"\nsource = "~/git/c"\n',
        encoding="utf-8",
    )
    assert _migrate() is True
    clone = isolated_home / ".llm-prompts" / "b"
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "dev")
    assert [tool["source"] for tool in setup.read_config()["tools"]] == [
        "~/.llm-prompts/b",
        "~/git/c",
    ]
    assert setup.read_config()["tools"][0]["ref"] == "dev"
    assert not (isolated_home / ".llm-prompts" / "c").exists()
    assert main_sync.point_upstream(clone, "dev")
    assert _git(clone, "rev-parse", main_sync.UPSTREAM) == _git(
        remote, "rev-parse", "dev"
    )


@pytest.mark.real_io
def test_a_clone_pinned_to_a_commit_follows_that_commit(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    sha = _git(remote, "rev-parse", "v0.1.0")
    _write_config(isolated_config_dir, f"git+file://{remote}@{sha}")
    assert _migrate() is True
    clone = isolated_home / ".llm-prompts" / "tool0"
    assert _git(clone, "rev-parse", "HEAD") == sha
    assert main_sync.point_upstream(clone, sha)
    assert _git(clone, "rev-parse", main_sync.UPSTREAM) == sha


@pytest.mark.real_io
def test_a_dry_run_clones_and_edits_nothing(
    remote: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _migrate(dry_run=True) is False
    assert not (isolated_home / ".llm-prompts").exists()
    assert _sources() == [f"git+file://{remote}"]
    assert "[tool0] would clone" in capsys.readouterr().out


def test_the_config_stays_valid_toml_when_tools_share_other_tables(
    isolated_config_dir: Path,
) -> None:
    text = '[update]\nauto = false\n\n[[tools]]\nsource = "git+x"\nname = "a"\n\n[[plugins]]\nname = "a"\nsource = "git+p"\n'
    repointed = clones._repoint(text, "a", "~/.llm-prompts/a")
    assert repointed is not None
    parsed = tomllib.loads(repointed)
    assert parsed["tools"][0]["source"] == "~/.llm-prompts/a"
    assert parsed["plugins"][0]["source"] == "git+p"


def test_setup_migrates_before_installing_and_uses_the_new_sources(
    isolated_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_config(isolated_config_dir, "git+https://example.invalid/a.git")
    monkeypatch.setattr(setup, "_require_uv", lambda: None)

    def migrate(tools: list[dict[str, str]], *, dry_run: bool = False) -> bool:
        (isolated_config_dir / "config.toml").write_text(
            '[[tools]]\nname = "tool0"\nsource = "~/.llm-prompts/tool0"\n',
            encoding="utf-8",
        )
        return True

    def stop(tools: list[dict[str, str]]) -> set[str]:
        raise _Reached([tool["source"] for tool in tools])

    monkeypatch.setattr(clones, "migrate", migrate)
    monkeypatch.setattr(setup, "detect_changed_local_tools", stop)
    with pytest.raises(_Reached) as reached:
        setup.run_setup()
    assert reached.value.args[0] == ["~/.llm-prompts/tool0"]


def test_a_dry_run_of_setup_plans_the_install_from_the_clone_it_would_make(
    isolated_config_dir: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _write_config(isolated_config_dir, "git+https://example.invalid/a.git")
    monkeypatch.setattr(setup, "_require_uv", lambda: None)
    assert setup.run_setup(dry_run=True) is False
    out = capsys.readouterr().out
    assert f"uv tool install {isolated_home / '.llm-prompts' / 'tool0'} " in out
    assert "uv tool install git+" not in out
    assert not any(
        fake_subprocess.matching(verb) for verb in ("clone", "fetch", "ls-remote")
    )


class _Reached(Exception):
    pass


def _install(name: str, files: dict[str, str]) -> Path:
    """Install a package into the shared env of tool0 with a RECORD for ``files``."""
    site = setup._uv_tools_dir() / "tool0" / "lib" / "site-packages"
    dist_info = site / f"{name}-1.0.dist-info"
    dist_info.mkdir(parents=True)
    rows = []
    for path, content in files.items():
        (site / path).parent.mkdir(parents=True, exist_ok=True)
        (site / path).write_text(content, encoding="utf-8")
        digest = base64.urlsafe_b64encode(hashlib.sha256(content.encode()).digest())
        rows.append(f"{path},sha256={digest.rstrip(b'=').decode()},{len(content)}")
    (dist_info / "RECORD").write_text("\n".join(rows) + "\n", encoding="utf-8")
    return site


@pytest.mark.real_io
def test_an_installed_copy_with_edits_blocks_the_run_and_names_the_files(
    remote: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    site = _install("tool0", {"tool0/rules.md": "shipped", "tool0/skill.md": "x"})
    (site / "tool0" / "rules.md").write_text("mine", encoding="utf-8")
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _blocked() is True
    assert _sources() == [f"git+file://{remote}"]
    assert not (isolated_home / ".llm-prompts").exists()
    err = capsys.readouterr().err
    assert "tool0/rules.md" in err
    assert "tool0/skill.md" not in err


@pytest.mark.real_io
def test_a_dry_run_warns_of_edits_without_blocking(
    remote: Path, isolated_config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    site = _install("tool0", {"tool0/rules.md": "shipped"})
    (site / "tool0" / "rules.md").write_text("mine", encoding="utf-8")
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _blocked(dry_run=True) is False
    assert "tool0/rules.md" in capsys.readouterr().err


@pytest.mark.real_io
def test_a_deleted_installed_file_counts_as_an_edit(
    remote: Path, isolated_config_dir: Path
) -> None:
    site = _install("tool0", {"tool0/rules.md": "shipped"})
    (site / "tool0" / "rules.md").unlink()
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _blocked() is True


@pytest.mark.real_io
def test_an_unedited_installed_copy_does_not_block(
    remote: Path, isolated_config_dir: Path
) -> None:
    _install("tool0", {"tool0/rules.md": "shipped"})
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _blocked() is False
    assert _migrate() is True


@pytest.mark.real_io
def test_edits_in_one_installed_tool_block_the_whole_run(
    remote: Path,
    isolated_config_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    site = _install("tool1", {"tool1/rules.md": "shipped"})
    (site / "tool1" / "rules.md").write_text("mine", encoding="utf-8")
    _write_config(
        isolated_config_dir,
        f"git+file://{remote}",
        f"git+file://{remote}@v0.1.0",
        "~/git/local",
    )
    assert _blocked() is True
    assert "[tool1] its installed copy has edits" in capsys.readouterr().err


@pytest.mark.real_io
def test_a_config_without_git_sources_is_not_checked(
    isolated_config_dir: Path,
) -> None:
    site = _install("tool0", {"tool0/rules.md": "shipped"})
    (site / "tool0" / "rules.md").write_text("mine", encoding="utf-8")
    _write_config(isolated_config_dir, "/local/path")
    assert _blocked() is False


@pytest.mark.real_io
def test_setup_stops_before_upgrading_or_reinstalling_over_edits(
    remote: Path,
    isolated_config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_subprocess: FakeSubprocess,
) -> None:
    site = _install("tool0", {"tool0/rules.md": "shipped"})
    (site / "tool0" / "rules.md").write_text("mine", encoding="utf-8")
    _write_config(isolated_config_dir, f"git+file://{remote}@v0.1.0")
    monkeypatch.setattr(setup, "_require_uv", lambda: None)
    with pytest.raises(ExitReason) as raised:
        setup.run_setup()
    assert raised.value.reason == "installed_edits"
    assert fake_subprocess.matching("uv") == []


def test_only_the_source_value_changes(isolated_config_dir: Path) -> None:
    text = '[[tools]]\nname = "a" # first\nsource = "git+x" # keep me\ntest = """\nsource = 1\n"""\n'
    repointed = clones._repoint(text, "a", "~/.llm-prompts/a")
    assert repointed == text.replace('"git+x"', '"~/.llm-prompts/a"')


@pytest.mark.parametrize(
    "text",
    [
        '[[tools]]\nname = "a"\nsource = """\ngit+x"""\n',
        '[[tools]]\nname = "a"\nsource = "git+x" extra\n',
        '[[tools]]\nname = "b"\nsource = "git+x"\n',
        '[[tools]]\nname = "a"\nnote = """\n[[tools]]\nname = "a"\nsource = "y"\n"""\n',
    ],
)
def test_an_edit_that_would_not_leave_valid_config_is_refused(text: str) -> None:
    assert clones._repoint(text, "a", "~/.llm-prompts/a") is None


@pytest.mark.real_io
def test_the_config_keeps_its_permissions_and_leaves_no_temp_file(
    remote: Path, isolated_config_dir: Path
) -> None:
    _write_config(isolated_config_dir, f"git+file://{remote}")
    config = isolated_config_dir / "config.toml"
    config.chmod(0o600)
    assert _migrate() is True
    assert config.stat().st_mode & 0o777 == 0o600
    assert [path.name for path in isolated_config_dir.iterdir()] == ["config.toml"]


@pytest.mark.real_io
def test_credentials_in_a_url_never_reach_the_output(
    tmp_path: Path,
    isolated_config_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = f"git+file://user:secret@{tmp_path / 'missing'}"
    _write_config(isolated_config_dir, url)
    _migrate(dry_run=True)
    message = _migration_fails()
    out, err = capsys.readouterr()
    assert "secret" not in out + err + message


@pytest.mark.real_io
def test_a_failed_clone_logs_a_fixed_warning_without_git_output(
    isolated_config_dir: Path,
    clone_shim: Callable[[str], Path],
    capsys: pytest.CaptureFixture[str],
) -> None:
    clone_shim(
        "echo \"fatal: unable to access 'https://host/r.git/?token=secret'\" >&2; exit 128"
    )
    _write_config(isolated_config_dir, "git+https://host/r.git?token=secret")
    message = _migration_fails()
    out, err = capsys.readouterr()
    assert "secret" not in out + err + message
    assert "[tool0] clone failed." in message


@pytest.mark.real_io
def test_a_stalled_clone_is_tried_once_and_stops_the_migration(
    isolated_config_dir: Path,
    isolated_home: Path,
    clone_shim: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log = clone_shim("sleep 30")
    monkeypatch.setattr(clones, "CLONE_TIMEOUT", 0.2)
    _write_config(isolated_config_dir, "git+https://u:p@example.invalid/r.git")
    err = _migration_fails()
    assert log.read_text(encoding="utf-8").splitlines() == [
        "0 https://u:p@example.invalid/r.git"
    ]
    assert not any((isolated_home / ".llm-prompts").iterdir())
    assert "longer than" in err
    assert "p@" not in err
    assert "h/r" not in err


@pytest.mark.real_io
def test_a_timed_out_clone_leaves_no_folder_when_its_git_children_keep_writing(
    isolated_config_dir: Path,
    isolated_home: Path,
    clone_shim: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clone_shim(
        '(sleep 0.5; mkdir -p "$dest/.git/objects/pack"; touch "$dest/.git/objects/pack/x.keep") & sleep 30'
    )
    monkeypatch.setattr(clones, "CLONE_TIMEOUT", 0.2)
    _write_config(isolated_config_dir, "git+https://example.invalid/r.git")
    assert "longer than" in _migration_fails()
    time.sleep(1)
    assert not any((isolated_home / ".llm-prompts").iterdir())


@pytest.mark.real_io
def test_the_leftover_of_a_killed_clone_is_replaced_by_a_fresh_clone(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    _leftover_of_a_killed_clone(clone)
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _migrate()
    assert _sources() == ["~/.llm-prompts/tool0"]
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")


@pytest.mark.real_io
def test_a_repository_without_commits_holding_staged_work_is_kept(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    clone.mkdir(parents=True)
    _git(clone, "init", "-q")
    (clone / "notes").write_text("x", encoding="utf-8")
    _git(clone, "add", "notes")
    (clone / "notes").unlink()
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert "is not a clone of its repository" in _migration_fails()
    assert (clone / ".git" / "index").exists()


@pytest.mark.real_io
@pytest.mark.parametrize(
    "extra", ["notes", ".git/HEAD", ".git/objects/ab/cdef", ".git/objects/pack/notes"]
)
def test_a_leftover_holding_anything_more_is_kept(
    remote: Path, isolated_config_dir: Path, isolated_home: Path, extra: str
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    _leftover_of_a_killed_clone(clone)
    (clone / extra).parent.mkdir(parents=True, exist_ok=True)
    (clone / extra).write_text("x", encoding="utf-8")
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert "is not a clone of its repository" in _migration_fails()
    assert (clone / extra).read_text(encoding="utf-8") == "x"


@pytest.mark.real_io
def test_a_folder_made_during_the_clone_is_kept_and_named(
    remote: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
    clone_shim: Callable[[str], Path],
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    clone_shim(f'mkdir -p "{clone}"; echo x > "{clone}/work"')
    _write_config(isolated_config_dir, f"git+file://{remote}")
    err = _migration_fails()
    assert f"{clone} appeared during the clone" in err
    assert (clone / "work").read_text(encoding="utf-8") == "x\n"
    assert [entry.name for entry in clone.parent.iterdir()] == ["tool0"]


@pytest.mark.real_io
def test_a_link_to_a_leftover_clones_into_the_linked_folder(
    remote: Path, tmp_path: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    target = tmp_path / "elsewhere" / "tool0"
    _leftover_of_a_killed_clone(target)
    link = isolated_home / ".llm-prompts" / "tool0"
    link.parent.mkdir(parents=True)
    link.symlink_to(target)
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _migrate()
    assert link.is_symlink()
    assert _git(target, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")


@pytest.mark.real_io
@pytest.mark.parametrize("loop", [False, True], ids=["dangling", "loop"])
def test_a_link_to_no_folder_stops_the_migration_and_clones_nowhere(
    loop: bool,
    remote: Path,
    tmp_path: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
) -> None:
    link = isolated_home / ".llm-prompts" / "tool0"
    link.parent.mkdir(parents=True)
    target = link if loop else tmp_path / "missing" / "tool0"
    link.symlink_to(target)
    _write_config(isolated_config_dir, f"git+file://{remote}")
    err = _migration_fails()
    assert f"{link} is a link to no folder" in err
    assert "Traceback" not in err
    assert link.is_symlink()
    assert not (tmp_path / "missing").exists()


@pytest.mark.real_io
def test_only_old_partial_clones_of_the_tool_are_removed(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    parent = isolated_home / ".llm-prompts"
    old, fresh, other, dotted = (
        parent / ".tool0.old_1234.partial",
        parent / ".tool0.new_1234.partial",
        parent / ".tool1.old_1234.partial",
        parent / ".tool0.x.old_1234.partial",
    )
    for partial in (old, fresh, other, dotted):
        partial.mkdir(parents=True)
    stale = time.time() - 2 * clones.STALE_PARTIAL_AGE
    for partial in (old, other, dotted):
        os.utime(partial, (stale, stale))
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert _migrate()
    assert sorted(entry.name for entry in parent.iterdir()) == sorted(
        [fresh.name, other.name, dotted.name, "tool0"]
    )


@pytest.mark.real_io
def test_ctrl_c_during_a_clone_stops_its_git_and_leaves_no_folder(
    isolated_home: Path,
    clone_shim: Callable[[str], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marker = isolated_home / "still-running"
    clone_shim(f'(sleep 0.5; touch "{marker}") & sleep 30')
    wait = subprocess.Popen.wait

    def interrupted(self: subprocess.Popen[str], timeout: float | None = None) -> int:
        if timeout is not None:
            time.sleep(0.1)
            raise KeyboardInterrupt
        return wait(self)

    monkeypatch.setattr(subprocess.Popen, "wait", interrupted)
    dest = isolated_home / ".llm-prompts" / "tool0"
    with pytest.raises(KeyboardInterrupt):
        clones._clone("https://example.invalid/r.git", dest, "")
    time.sleep(1)
    assert not marker.exists()
    assert not any(dest.parent.iterdir())


@pytest.mark.real_io
def test_a_git_step_that_stalls_after_the_clone_stops_the_migration(
    remote: Path,
    isolated_config_dir: Path,
    isolated_home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real_git = shutil.which("git")
    shim = tmp_path / "stall-bin" / "git"
    shim.parent.mkdir()
    shim.write_text(
        f'#!/bin/sh\n[ "$3" = tag ] && sleep 5\nexec {real_git} "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(clones, "GIT_TIMEOUT", 0.2)
    _write_config(isolated_config_dir, f"git+file://{remote}")
    assert "[tool0] git took longer than 0.2 seconds" in _migration_fails()
    assert not any((isolated_home / ".llm-prompts").iterdir())


@pytest.mark.real_io
def test_crlf_line_endings_survive_the_edit(
    remote: Path, isolated_config_dir: Path
) -> None:
    config = isolated_config_dir / "config.toml"
    original = (
        f'# c\r\n[[tools]]\r\nname = "tool0"\r\nsource = "git+file://{remote}"\r\n'
    )
    config.write_bytes(original.encode())
    assert _migrate() is True
    assert (
        config.read_bytes()
        == original.replace(f"git+file://{remote}", "~/.llm-prompts/tool0").encode()
    )


def _clone_remote(remote: Path, clone: Path) -> None:
    subprocess.run(
        ["git", "clone", "-q", f"file://{remote}", str(clone)],
        check=True,
        capture_output=True,
    )


@pytest.mark.real_io
def test_a_reused_clean_clone_checks_out_the_ref(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    _clone_remote(remote, clone)
    _write_config(isolated_config_dir, f"git+file://{remote}@v0.1.0")
    assert _migrate() is True
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")
    assert setup.read_config()["tools"][0]["ref"] == "v0.1.0"


@pytest.mark.real_io
def test_a_reused_clone_with_its_own_work_stops_and_says_to_check_out_the_ref(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    clone = isolated_home / ".llm-prompts" / "tool0"
    _clone_remote(remote, clone)
    _git(clone, "commit", "-q", "--allow-empty", "-m", "local")
    head = _git(clone, "rev-parse", "HEAD")
    _write_config(isolated_config_dir, f"git+file://{remote}@v0.1.0")
    message = _migration_fails()
    assert f"Check out v0.1.0 in {clone}" in message
    assert _git(clone, "rev-parse", "HEAD") == head
    assert _sources() == [f"git+file://{remote}@v0.1.0"]


@pytest.mark.real_io
def test_a_missing_ref_removes_the_new_clone_and_says_to_fix_the_ref(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    _write_config(isolated_config_dir, f"git+file://{remote}@nope")
    message = _migration_fails()
    assert "its ref nope is not in the clone" in message
    assert "Set ref to a branch, tag or commit in the repository" in message
    assert "git can reach" not in message
    assert not (isolated_home / ".llm-prompts" / "tool0").exists()


@pytest.mark.real_io
def test_a_failed_clone_with_a_ref_says_to_check_out_the_ref(
    tmp_path: Path, isolated_config_dir: Path
) -> None:
    _write_config(isolated_config_dir, f"git+file://{tmp_path / 'missing'}@dev")
    assert "yourself and check out dev, then rerun" in _migration_fails()


@pytest.mark.real_io
def test_the_inline_ref_wins_over_the_ref_field(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    _git(remote, "branch", "dev")
    (isolated_config_dir / "config.toml").write_text(
        f'[[tools]]\nname = "tool0"\nsource = "git+file://{remote}@v0.1.0"\nref = "dev"\n',
        encoding="utf-8",
    )
    assert _migrate() is True
    clone = isolated_home / ".llm-prompts" / "tool0"
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")
    assert setup.read_config()["tools"] == [
        {"name": "tool0", "source": "~/.llm-prompts/tool0", "ref": "v0.1.0"}
    ]


@pytest.mark.real_io
def test_the_ref_is_cut_from_the_path_and_the_query_kept(
    isolated_config_dir: Path, clone_shim: Callable[[str], Path]
) -> None:
    log = clone_shim("exit 128")
    _write_config(isolated_config_dir, "git+https://host/r.git@v1?token=s")
    _migration_fails()
    assert log.read_text(encoding="utf-8").split() == [
        "0",
        "https://host/r.git?token=s",
    ]


@pytest.mark.real_io
def test_a_source_with_a_fragment_stops_without_cloning(
    remote: Path, isolated_config_dir: Path, isolated_home: Path
) -> None:
    source = f"git+file://{remote}@v0.1.0#subdirectory=x"
    _write_config(isolated_config_dir, source)
    assert "#subdirectory=x" in _migration_fails()
    assert not (isolated_home / ".llm-prompts" / "tool0").exists()
    assert _sources() == [source]


def test_a_dry_run_stops_on_a_source_with_a_fragment(
    isolated_config_dir: Path, isolated_home: Path
) -> None:
    _write_config(isolated_config_dir, "git+https://host/r.git@v1#subdirectory=x")
    assert "#subdirectory=x" in _migration_fails(dry_run=True)
    assert not (isolated_home / ".llm-prompts").exists()


@pytest.mark.real_io
def test_a_failed_config_edit_names_the_ref_to_set(
    remote: Path, isolated_config_dir: Path
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        f'[[tools]]\nname = "tool0"\nsource = """\ngit+file://{remote}@v0.1.0"""\n',
        encoding="utf-8",
    )
    assert 'and ref = "v0.1.0" there' in _migration_fails()


def test_a_ref_added_to_crlf_config_keeps_crlf() -> None:
    text = '[[tools]]\r\nname = "a"\r\nsource = "git+x@v1"\r\n'
    assert clones._repoint(text, "a", "~/.llm-prompts/a", "v1") == (
        '[[tools]]\r\nname = "a"\r\nsource = "~/.llm-prompts/a"\r\nref = "v1"\r\n'
    )


@pytest.mark.real_io
@pytest.mark.parametrize("ref", ["gone-branch", "0123456789abcdef"])
def test_a_ref_that_is_no_branch_tag_or_known_commit_points_nowhere(
    remote: Path, tmp_path: Path, ref: str
) -> None:
    clone = tmp_path / "clone"
    _clone_remote(remote, clone)
    _git(clone, "branch", "gone-branch")
    assert main_sync.point_upstream(clone, ref) is False


@pytest.mark.real_io
def test_a_missing_default_clone_is_cloned_at_its_release(
    remote: Path,
    tmp_path: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("LLM_PROMPTS_REPO_BASE", f"file://{tmp_path}/")
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--bare",
            str(remote),
            repos.clone_url("mcp-memory").removeprefix("file://"),
        ],
        check=True,
    )
    tools = [{"name": "mcp-memory", "source": "~/.llm-prompts/mcp-memory"}]

    clones.clone_missing(tools)

    clone = isolated_home / ".llm-prompts" / "mcp-memory"
    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")
    assert f"[mcp-memory] cloned it to {clone}" in capsys.readouterr().out
    assert setup._validate_paths(tools) == []


@pytest.mark.real_io
def test_a_failed_default_clone_names_the_failure(
    tmp_path: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("LLM_PROMPTS_REPO_BASE", f"file://{tmp_path}")

    clones.clone_missing(
        [{"name": "mcp-memory", "source": "~/.llm-prompts/mcp-memory"}]
    )

    assert capsys.readouterr().err.startswith("[mcp-memory] clone failed. ")
    assert not (isolated_home / ".llm-prompts" / "mcp-memory").exists()


@pytest.mark.real_io
def test_a_missing_default_clone_replaces_the_leftover_of_a_killed_clone(
    remote: Path,
    tmp_path: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LLM_PROMPTS_REPO_BASE", f"file://{tmp_path}/")
    subprocess.run(
        [
            "git",
            "clone",
            "-q",
            "--bare",
            str(remote),
            repos.clone_url("mcp-memory").removeprefix("file://"),
        ],
        check=True,
    )
    clone = isolated_home / ".llm-prompts" / "mcp-memory"
    _leftover_of_a_killed_clone(clone)

    clones.clone_missing(
        [{"name": "mcp-memory", "source": "~/.llm-prompts/mcp-memory"}]
    )

    assert _git(clone, "rev-parse", "HEAD") == _git(remote, "rev-parse", "v0.1.0")


def test_a_clone_comes_from_github_unless_the_repo_base_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LLM_PROMPTS_REPO_BASE", raising=False)
    github = repos.clone_url("mcp-memory")
    monkeypatch.setenv("LLM_PROMPTS_REPO_BASE", "https://example.test/fork/")

    assert github == f"{repos.repo_url('mcp-memory')}.git"
    assert repos.clone_url("mcp-memory") == "https://example.test/fork/memory.git"


def test_a_tool_off_its_default_clone_is_not_cloned(
    isolated_home: Path, fake_subprocess: FakeSubprocess
) -> None:
    (isolated_home / ".llm-prompts" / "llm-prompts").mkdir(parents=True)
    (isolated_home / ".llm-prompts" / "llm-prompts" / "x").touch()

    clones.clone_missing(
        [
            {"name": "mcp-memory", "source": "~/git/mcp-memory"},
            {"name": "other", "source": "~/.llm-prompts/other"},
            {"name": "llm-prompts", "source": "~/.llm-prompts/llm-prompts"},
        ]
    )

    assert fake_subprocess.calls == []


def test_setup_clones_missing_defaults_before_checking_paths(
    isolated_config_dir: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    (isolated_config_dir / "config.toml").write_text(
        '[[tools]]\nname = "mcp-memory"\nsource = "~/.llm-prompts/mcp-memory"\n',
        encoding="utf-8",
    )

    def clone_missing(tools: object, *, dry_run: bool = False) -> set[str]:
        (isolated_home / ".llm-prompts" / "mcp-memory").mkdir(parents=True)
        return set()

    monkeypatch.setattr(clones, "clone_missing", clone_missing)

    def stop() -> None:
        raise ExitReason("uv_missing")

    monkeypatch.setattr(setup, "_require_uv", stop)

    with pytest.raises(ExitReason) as raised:
        setup.run_setup()

    assert raised.value.reason == "uv_missing"


def test_a_dry_run_names_the_clone_it_would_make(
    isolated_home: Path,
    fake_subprocess: FakeSubprocess,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pending = clones.clone_missing(
        [{"name": "mcp-memory", "source": "~/.llm-prompts/mcp-memory"}], dry_run=True
    )

    assert pending == {"mcp-memory"}
    assert fake_subprocess.calls == []
    assert "[mcp-memory] would clone it to" in capsys.readouterr().out
