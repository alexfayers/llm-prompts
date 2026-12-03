"""Tests for setup overlay/standalone inference across local and remote sources."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from conftest import FakeSubprocess

from llm_prompts import cli, network, setup
from llm_prompts.exit_reason import Reason

SHA = "0123456789abcdef0123456789abcdef01234567"
_REAL_RUN = subprocess.run


def _last_good(tools_dir: Path) -> Path:
    return tools_dir.with_name(f".{tools_dir.name}-last-good") / "core"


def _replace(path: Path, text: str) -> None:
    """Write a new file in place of the old one, as uv does."""
    path.unlink()
    path.write_text(text)


@pytest.fixture(autouse=True)
def _clear_fetch_cache() -> None:
    """Reset the lru_cache on the real remote fetch before each test."""
    setup._fetch_remote_pyproject.cache_clear()


class TestReadPyproject:
    def test_local_valid(self, tmp_path: Path) -> None:
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "x"\n', encoding="utf-8"
        )
        data = setup._read_pyproject({"name": "x", "source": str(tmp_path)})
        assert data == {"project": {"name": "x"}}

    def test_local_missing(self, tmp_path: Path) -> None:
        assert setup._read_pyproject({"name": "x", "source": str(tmp_path)}) is None

    def test_local_malformed(self, tmp_path: Path) -> None:
        (tmp_path / "pyproject.toml").write_text("not = = valid [[[", encoding="utf-8")
        assert setup._read_pyproject({"name": "x", "source": str(tmp_path)}) is None

    def test_git_source_uses_fetch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        canned = {"project": {"name": "remote"}}
        monkeypatch.setattr(setup, "_fetch_remote_pyproject", lambda url: canned)
        data = setup._read_pyproject(
            {"name": "x", "source": "git+https://github.com/user/repo.git"}
        )
        assert data == canned

    def test_bare_pypi_never_fetches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        mock = MagicMock()
        monkeypatch.setattr(setup, "_fetch_remote_pyproject", mock)
        assert setup._read_pyproject({"name": "x", "source": "some-package"}) is None
        mock.assert_not_called()


class TestInstallArgs:
    def test_a_remote_source_without_a_package_name_uses_its_config_name(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        source = "git+https://github.com/user/repo.git"
        assert setup.install_args({"Config_Name": source}) == [
            source,
            "--no-sources-package",
            "config-name",
        ]
        assert not fake_subprocess.matching("clone")


class TestFetchRemotePyproject:
    def test_git_missing(self, capsys: pytest.CaptureFixture[str]) -> None:
        with patch("llm_prompts.setup.shutil.which", return_value=None):
            assert setup._fetch_remote_pyproject("https://x/repo.git") is None
        assert "git not available" in capsys.readouterr().err

    def test_clone_non_zero(
        self, fake_subprocess: FakeSubprocess, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake_subprocess.on("clone", returncode=1)
        with patch("llm_prompts.setup.shutil.which", return_value="/usr/bin/git"):
            assert setup._fetch_remote_pyproject("https://x/repo.git") is None
        assert "could not clone" in capsys.readouterr().err

    def test_clone_timeout(
        self, fake_subprocess: FakeSubprocess, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake_subprocess.on(
            "clone", side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30)
        )
        with patch("llm_prompts.setup.shutil.which", return_value="/usr/bin/git"):
            assert setup._fetch_remote_pyproject("https://x/repo.git") is None
        assert "timed out" in capsys.readouterr().err


@pytest.mark.real_io
def test_remote_changes_lists_subjects_without_fetching_after_the_clone(
    tmp_path: Path,
) -> None:
    remote = tmp_path / "remote"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(remote)]
    subprocess.run(["git", "init", "-q", "-b", "main", str(remote)], check=True)
    subprocess.run([*git, "config", "uploadpack.allowFilter", "true"], check=True)
    shas = []
    for subject in ("base", "Add X"):
        (remote / "src").mkdir(exist_ok=True)
        (remote / "src" / "x.py").write_text(subject, encoding="utf-8")
        subprocess.run([*git, "add", "."], check=True)
        subprocess.run([*git, "commit", "-q", "-m", subject], check=True)
        shas.append(
            subprocess.run(
                [*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
            ).stdout.strip()
        )
    clone = network.run_with_retries

    def clone_then_go_offline(
        argv: list[str], **kwargs: Any
    ) -> subprocess.CompletedProcess[str]:
        result = clone(argv, **kwargs)
        remote.rename(tmp_path / "gone")
        return result

    with patch("llm_prompts.setup.run_with_retries", clone_then_go_offline):
        subjects, _ = setup._remote_changes(f"file://{remote}", shas[0], shas[1])

    assert subjects == ["Add X"]


def test_remote_changes_keeps_the_subjects_when_the_changelog_read_times_out(
    fake_subprocess: FakeSubprocess,
) -> None:
    fake_subprocess.on("log", stdout="Add X\n\x1e")
    fake_subprocess.on(
        "show", side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=30)
    )
    with patch("llm_prompts.setup.shutil.which", return_value="/usr/bin/git"):
        assert setup._remote_changes(
            "https://x/repo.git", "a", "b", read_changelog=True
        ) == (["Add X"], "")


class TestScriptNames:
    def test_declared_scripts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        data = {"project": {"scripts": {"foo": "pkg:main", "bar": "pkg:other"}}}
        monkeypatch.setattr(setup, "_fetch_remote_pyproject", lambda url: data)
        assert setup._script_names(
            {"name": "x", "source": "git+https://github.com/user/repo.git"}
        ) == ["foo", "bar"]

    def test_no_scripts(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            setup, "_fetch_remote_pyproject", lambda url: {"project": {}}
        )
        assert not setup._script_names(
            {"name": "x", "source": "git+https://github.com/user/repo.git"}
        )

    def test_bare_pypi(self) -> None:
        assert not setup._script_names({"name": "x", "source": "some-package"})


class TestValidatePaths:
    def test_bare_pypi_source_rejected(self) -> None:
        errors = setup._validate_paths(
            [{"name": "x", "source": "some-bare-package-name"}]
        )
        assert len(errors) == 1
        assert "some-bare-package-name" in errors[0]

    def test_git_url_source_ok(self) -> None:
        assert (
            setup._validate_paths(
                [{"name": "x", "source": "git+https://github.com/user/repo.git"}]
            )
            == []
        )

    def test_local_path_source_ok(self, tmp_path: Path) -> None:
        assert setup._validate_paths([{"name": "x", "source": str(tmp_path)}]) == []

    def test_a_missing_default_clone_says_how_to_clone_it(self) -> None:
        errors = setup._validate_paths(
            [{"name": "mcp-memory", "source": "~/.llm-prompts/mcp-memory"}]
        )

        assert len(errors) == 1
        assert errors[0].endswith(
            "Path does not exist: ~/.llm-prompts/mcp-memory. Check the clone warning above, then rerun setup."
        )


class TestShippedConfig:
    def test_each_tool_installs_from_its_clone(self) -> None:
        assert {
            "name": "mcp-memory",
            "source": "~/.llm-prompts/mcp-memory",
        } in tomllib.loads(setup._default_config())["tools"]

    def test_scripted_tools_are_installed_into_the_first_tools_env(
        self, isolated_home: Path
    ) -> None:
        tools: list[dict[str, Any]] = tomllib.loads(setup._default_config())["tools"]
        scripts = {
            "llm-prompts": '[project.scripts]\nllm-prompts = "x:main"\n',
            "cline-hooks": '[project.scripts]\ncline-hook = "x:main"\n',
            "mcp-memory": '[project]\nname = "mcp-memory"\n',
        }
        for name, pyproject in scripts.items():
            clone = isolated_home / ".llm-prompts" / name
            clone.mkdir(parents=True)
            (clone / "pyproject.toml").write_text(pyproject)

        env = setup._build_commands(tools, set())

        assert env.name == "llm-prompts"
        assert env.members == ["cline-hooks", "mcp-memory"]
        assert env.scripts == ["llm-prompts", "cline-hook"]
        assert env.install_cmd[
            env.install_cmd.index("--with-executables-from") + 1
        ] == ("cline-hooks")


class TestUvCommands:
    def test_all_tools_install_into_the_first_tools_env_and_upgrade_reinstalls_only_changed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(setup, "_fetch_remote_pyproject", lambda url: None)
        sources = {name: tmp_path / name for name in ("core", "cli", "lib")}
        for name, scripts in (("core", "core"), ("cli", "cli"), ("lib", "")):
            sources[name].mkdir()
            (sources[name] / "pyproject.toml").write_text(
                f'[project]\nname = "{name}"\n[project.scripts]\n'
                + (f'{scripts} = "{name}:main"\n' if scripts else ""),
                encoding="utf-8",
            )
        git_member = "git+https://example.com/git-member.git"
        tools: list[dict[str, Any]] = [
            {"name": "core", "source": str(sources["core"])},
            {"name": "cli", "source": str(sources["cli"])},
            {"name": "lib", "source": str(sources["lib"])},
            {"name": "git-member", "source": git_member},
        ]

        env = setup._build_commands(tools, {"cli"})

        assert env.install_cmd == [
            "uv",
            "tool",
            "install",
            str(sources["core"].resolve()),
            "--with",
            str(sources["cli"].resolve()),
            "--with",
            str(sources["lib"].resolve()),
            "--with",
            git_member,
            "--with-executables-from",
            "cli",
            "--no-sources-package",
            "core",
            "--no-sources-package",
            "cli",
            "--no-sources-package",
            "lib",
            "--no-sources-package",
            "git-member",
            "--reinstall",
            "--force",
        ]
        assert env.upgrade_cmd == [
            "uv",
            "tool",
            "upgrade",
            "core",
            "--reinstall-package",
            "cli",
        ]

    def test_upgrade_does_not_reinstall_a_held_git_dependency(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "core"\n'
            '[tool.uv.sources]\ndep = { git = "https://example.com/dep.git" }\n',
            encoding="utf-8",
        )
        tools: list[dict[str, Any]] = [{"name": "core", "source": str(tmp_path)}]

        assert "dep" in setup._build_commands(tools, set()).upgrade_cmd
        assert (
            "dep" not in setup._build_commands(tools, set(), hold={"dep"}).upgrade_cmd
        )

    def test_setup_without_uv_exits_with_message(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr("llm_prompts.setup.shutil.which", lambda name: None)

        with pytest.raises(SystemExit):
            setup._require_uv()

        assert "setup needs uv" in capsys.readouterr().err


class TestUvToolsDir:
    @pytest.mark.usefixtures("real_uv_tools_dir_query")
    def test_uses_path_printed_by_uv_tool_dir(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("uv", "tool", "dir", stdout=f"{tmp_path / 'printed'}\n")

        assert setup._uv_tools_dir() == tmp_path / "printed"

    @pytest.mark.usefixtures("real_uv_tools_dir_query")
    def test_falls_back_to_environment_when_uv_tool_dir_fails(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
        fake_subprocess.on("uv", "tool", "dir", returncode=2)

        assert setup._uv_tools_dir() == tmp_path / "tools"

    @pytest.mark.usefixtures("real_uv_tools_dir_query")
    def test_falls_back_to_environment_when_uv_is_missing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
        fake_subprocess.on("uv", "tool", "dir", side_effect=FileNotFoundError)

        assert setup._uv_tools_dir() == tmp_path / "tools"

    def test_uses_uv_tool_dir_when_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "tools"))
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))

        assert setup._uv_tools_dir() == tmp_path / "tools"

    def test_uses_xdg_data_home_when_set(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("UV_TOOL_DIR", raising=False)
        monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))

        assert setup._uv_tools_dir() == tmp_path / "data" / "uv" / "tools"

    def test_defaults_under_home_when_unset(
        self, isolated_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("UV_TOOL_DIR", raising=False)
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)

        assert setup._uv_tools_dir() == isolated_home / ".local/share/uv/tools"


class TestEnvDrift:
    @staticmethod
    def _receipt(requirements: list[str], entrypoints: list[str]) -> str:
        def table(names: list[str]) -> str:
            return ", ".join(f'{{ name = "{name}" }}' for name in names)

        return (
            f"[tool]\nrequirements = [{table(requirements)}]\n"
            f"entrypoints = [{table(entrypoints)}]\n"
        )

    @pytest.mark.parametrize(
        ("requirements", "entrypoints", "drifted"),
        [
            (["core", "cli"], ["core", "cli"], False),
            (["core"], ["core", "cli"], True),
            (["core", "cli"], ["core"], True),
            (None, None, True),
        ],
        ids=["complete", "missing-member", "missing-script", "no-receipt"],
    )
    def test_env_drifts_when_receipt_lacks_a_member_or_script(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        requirements: list[str] | None,
        entrypoints: list[str] | None,
        drifted: bool,
    ) -> None:
        monkeypatch.setattr(setup, "_uv_tools_dir", lambda: tmp_path)
        if requirements is not None and entrypoints is not None:
            (tmp_path / "core").mkdir()
            (tmp_path / "core" / "uv-receipt.toml").write_text(
                self._receipt(requirements, entrypoints), encoding="utf-8"
            )
        env = setup.SharedEnv("core", [], [], ["cli"], ["core", "cli"])

        assert setup._has_drifted(env) is drifted


@pytest.mark.real_io
def test_startup_check_ignores_modules_in_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    venv = Path(sys.executable).parent.parent
    monkeypatch.setattr(setup, "_uv_tools_dir", lambda: venv.parent)
    (tmp_path / "types.py").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    env = setup.SharedEnv(venv.name, [], [], [setup._OWN_PACKAGE], [])

    assert setup._startup_problem(env) is None


class TestChangedLocalTools:
    @pytest.fixture
    def checkouts(
        self,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> list[dict[str, Any]]:
        monkeypatch.setattr(
            setup, "_checkout_stamp_path", lambda: tmp_path / "checkout-stamp"
        )
        tools: list[dict[str, Any]] = [
            {"name": "core", "source": str(tmp_path / "core")},
            {"name": "overlay", "source": str(tmp_path / "overlay")},
            {"name": "remote", "source": "git+https://example.com/remote.git"},
        ]
        for tool in tools[:2]:
            repo = (tmp_path / tool["name"]).resolve()
            for verb in ("ls-files", "status", "diff"):
                fake_subprocess.on(verb, repo=repo, stdout=f"{tool['name']} {verb}")
        return tools

    def test_only_checkouts_that_differ_from_the_stamp_are_changed(
        self,
        tmp_path: Path,
        checkouts: list[dict[str, Any]],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        setup.write_checkout_stamp(checkouts)
        assert setup.detect_changed_local_tools(checkouts) == set()

        fake_subprocess.on(
            "status", repo=(tmp_path / "overlay").resolve(), stdout=" M file.py"
        )
        assert setup.detect_changed_local_tools(checkouts) == {"overlay"}

    def test_checkout_state_ignores_prompts(
        self,
        checkouts: list[dict[str, Any]],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        setup.detect_changed_local_tools(checkouts)

        git_calls = [argv for argv, _ in fake_subprocess.calls if argv[0] == "git"]
        assert git_calls
        assert all(argv[-1] == setup._NOT_PROMPTS for argv in git_calls)

    def test_source_state_covers_prompts(
        self,
        checkouts: list[dict[str, Any]],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        setup.source_state(checkouts[0]["source"])

        git_calls = [argv for argv, _ in fake_subprocess.calls if argv[0] == "git"]
        assert git_calls
        assert all(setup._NOT_PROMPTS not in argv for argv in git_calls)

    def test_every_local_tool_is_changed_without_a_stamp(
        self, checkouts: list[dict[str, Any]]
    ) -> None:
        assert setup.detect_changed_local_tools(checkouts) == {"core", "overlay"}

    def test_checkout_with_failing_git_is_changed(
        self,
        tmp_path: Path,
        checkouts: list[dict[str, Any]],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        setup.write_checkout_stamp(checkouts)
        fake_subprocess.on(
            "ls-files", repo=(tmp_path / "core").resolve(), returncode=128
        )
        assert setup.detect_changed_local_tools(checkouts) == {"core"}


class TestInstallPins:
    @pytest.fixture
    def tags(self, fake_subprocess: FakeSubprocess) -> FakeSubprocess:
        fake_subprocess.on("ls-remote", "--tags", stdout="a1\trefs/tags/v0.2.0\n")
        return fake_subprocess

    @pytest.mark.parametrize(
        ("tool", "pins"),
        [
            ({"name": "a", "source": "git+https://x/a.git"}, {"a": "v0.2.0"}),
            (
                {"name": "a", "source": "git+https://x/a.git", "ref": "dev"},
                {"a": "dev"},
            ),
            ({"name": "a", "source": "git+https://x/a.git@abc123"}, {}),
            ({"name": "a", "source": "~/git/a"}, {}),
        ],
    )
    def test_remote_tools_follow_the_latest_release_unless_a_ref_is_set(
        self, tags: FakeSubprocess, tool: dict[str, Any], pins: dict[str, str]
    ) -> None:
        assert setup._install_pins([tool]) == pins

    def test_remote_without_release_tags_follows_head(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("ls-remote", "--tags", stdout="")
        assert (
            setup._install_pins([{"name": "a", "source": "git+https://x/a.git"}]) == {}
        )

    def test_failed_lookup_exits_with_a_reason(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("ls-remote", returncode=128)
        with pytest.raises(SystemExit) as raised:
            setup._install_pins([{"name": "a", "source": "git+https://x/a.git"}])
        assert getattr(raised.value, "reason", None) == "tool_release_lookup_failed"

    def test_a_failed_lookup_during_an_update_keeps_the_installed_commit(
        self, fake_subprocess: FakeSubprocess, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_subprocess.on("ls-remote", returncode=128)
        monkeypatch.setattr("llm_prompts.cli._get_installed_commit", lambda _: "abc123")
        held: dict[str, Reason] = {}
        tools = [{"name": "a", "source": "git+https://x/a.git"}]

        assert setup._install_pins(tools, held=held) == {"a": "abc123"}
        assert held == {"a": "tool_release_lookup_failed"}

    @pytest.mark.parametrize(
        ("commit", "expected"), [("abc123", "abc123"), (None, "main")]
    )
    def test_a_held_tool_stays_at_its_installed_commit_without_a_lookup(
        self,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        commit: str | None,
        expected: str,
    ) -> None:
        fake_subprocess.on("ls-remote", returncode=128)
        monkeypatch.setattr("llm_prompts.cli._get_installed_commit", lambda _: commit)
        monkeypatch.setattr("llm_prompts.cli._get_installed_revision", lambda _: "main")
        tools = [{"name": "a", "source": "git+https://x/a.git", "ref": "main"}]
        assert setup._install_pins(tools, hold={"a"}) == {"a": expected}

    def test_install_command_pins_the_tool_source(self) -> None:
        tools = [{"name": "a", "source": "git+https://x/a.git"}]
        env = setup._build_commands(tools, set(), {"a": "v0.2.0"})
        assert "git+https://x/a.git@v0.2.0" in env.install_cmd

    def test_install_command_ignores_uv_sources_of_remote_tools(self) -> None:
        tools = [
            {"name": "a", "source": "git+https://x/a.git"},
            {"name": "b", "source": "git+https://x/b.git"},
        ]
        cmd = setup._build_commands(tools, set(), {"b": "v0.1.1"}).install_cmd
        flags = [
            cmd[i + 1] for i, arg in enumerate(cmd) if arg == "--no-sources-package"
        ]
        assert flags == ["a", "b"]


class TestRunSetup:
    @pytest.fixture
    def tools_dir(
        self,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> Path:
        tools: list[dict[str, Any]] = []
        for name in ("core", "cli"):
            source = tmp_path / name
            source.mkdir()
            (source / "pyproject.toml").write_text(
                f'[project]\nname = "{name}"\n[project.scripts]\n{name} = "{name}:main"\n'
            )
            tools.append({"name": name, "source": str(source)})
        tools_dir = tmp_path / "uv-tools"
        self.write_receipt(tools_dir, ["core", "cli"])
        monkeypatch.setattr(setup, "_load_config", lambda: tools)
        monkeypatch.setattr(setup, "_require_uv", lambda: None)
        monkeypatch.setattr(setup, "_uv_tools_dir", lambda: tools_dir)
        monkeypatch.setattr(
            setup, "_pyproject_stamp_path", lambda: tmp_path / "pyproject-stamp"
        )
        return tools_dir

    @staticmethod
    def write_receipt(tools_dir: Path, entrypoints: list[str]) -> None:
        names = ", ".join(f'{{ name = "{name}" }}' for name in entrypoints)
        (tools_dir / "core").mkdir(parents=True, exist_ok=True)
        (tools_dir / "core" / "uv-receipt.toml").write_text(
            f'[tool]\nrequirements = [{{ name = "core" }}, {{ name = "cli" }}]\n'
            f"entrypoints = [{names}]\n"
        )

    def test_second_run_without_checkout_changes_reinstalls_nothing(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        setup.run_setup()
        setup.run_setup()

        first, second = fake_subprocess.matching("uv", "tool", "upgrade")
        assert "--reinstall-package" in first
        assert "--reinstall-package" not in second
        assert not fake_subprocess.matching("uv", "tool", "install")

    def test_records_which_overlay_sources_are_public(
        self, tools_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        record = MagicMock()
        monkeypatch.setattr("llm_prompts.telemetry_core.record_public_sources", record)

        setup.run_setup()

        record.assert_called_once_with(setup._load_config())

    def test_upgrade_reports_a_change_unless_uv_says_there_was_nothing_to_upgrade(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("uv", "tool", "upgrade", stderr="Nothing to upgrade\n")
        setup.run_setup()
        assert setup.run_setup() is False

        fake_subprocess.on("uv", "tool", "upgrade", stdout="Updated core\n")
        assert setup.run_setup() is True

    def test_upgrade_refreshes_git_dependencies_without_reporting_a_change(
        self, tmp_path: Path, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tmp_path / "core" / "pyproject.toml").write_text(
            '[project]\nname = "core"\n[project.scripts]\ncore = "core:main"\n'
            '[tool.uv.sources]\nGit_Dep = { git = "https://example.com/git-dep.git" }\n'
            'local-dep = { path = "../local-dep" }\n',
            encoding="utf-8",
        )
        fake_subprocess.on("uv", "tool", "upgrade", stderr="Nothing to upgrade\n")
        setup.run_setup()

        assert setup.run_setup() is False

        *_, upgrade = fake_subprocess.matching("uv", "tool", "upgrade")
        assert upgrade == [
            "uv",
            "tool",
            "upgrade",
            "core",
            "--reinstall-package",
            "git-dep",
        ]

    @pytest.fixture
    def own_package(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(setup, "_OWN_PACKAGE", "core")

    def test_env_without_llm_prompts_is_not_probed_for_it(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        setup.run_setup()

        assert not fake_subprocess.matching(str(tools_dir / "core" / "bin" / "python"))

    @pytest.mark.usefixtures("own_package")
    def test_upgrade_that_leaves_the_env_unable_to_start_refreshes_every_dependency(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on_match(
            lambda argv: argv[0] == str(tools_dir / "core" / "bin" / "python"),
            returncode=[1, 0],
        )

        assert setup.run_setup() is True

        assert fake_subprocess.matching("uv", "tool", "upgrade")[-1] == [
            "uv",
            "tool",
            "upgrade",
            "core",
            "--reinstall",
        ]

    @pytest.mark.usefixtures("own_package")
    @pytest.mark.parametrize("tool_filter", [None, "cli"])
    def test_env_that_still_cannot_start_after_the_refresh_is_reported_without_traceback(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        capsys: pytest.CaptureFixture[str],
        tool_filter: str | None,
    ) -> None:
        fake_subprocess.on_match(
            lambda argv: argv[0] == str(tools_dir / "core" / "bin" / "python"),
            returncode=1,
            stderr="Traceback (most recent call last):\nModuleNotFoundError: No module named 'x'\n",
        )

        with pytest.raises(SystemExit) as raised:
            setup.run_setup(tool_filter)

        assert getattr(raised.value, "reason", None) == "tool_unstartable"
        err = capsys.readouterr().err
        assert "No module named 'x'" in err
        assert "Traceback" not in err

    @pytest.mark.usefixtures("own_package")
    def test_failed_upgrade_falls_back_to_an_install_that_is_also_verified(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("uv", "tool", "upgrade", returncode=1)
        fake_subprocess.on_match(
            lambda argv: argv[0] == str(tools_dir / "core" / "bin" / "python"),
            returncode=1,
        )

        with pytest.raises(SystemExit):
            setup.run_setup()

        assert fake_subprocess.matching("uv", "tool", "install")

    @pytest.mark.usefixtures("own_package")
    @pytest.mark.parametrize(
        ("tool_filter", "upgrade_code", "install_code", "startup_code", "reason"),
        [
            ("cli", 0, 1, 0, "tool_install_failed"),
            (None, 1, 1, 0, "tool_install_failed"),
            (None, 0, 0, 1, "tool_unstartable"),
        ],
        ids=["install", "upgrade", "self-test"],
    )
    def test_failed_update_restores_the_env_it_replaced(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        tool_filter: str | None,
        upgrade_code: int,
        install_code: int,
        startup_code: int,
        reason: str,
    ) -> None:
        marker = tools_dir / "core" / "version"
        marker.write_text("old")
        _last_good(tools_dir).mkdir(parents=True)
        (_last_good(tools_dir) / "version").write_text("stale")

        def replace_env(code: int) -> Callable[..., subprocess.CompletedProcess[str]]:
            def run(argv: list[str], kwargs: Any) -> subprocess.CompletedProcess[str]:
                _replace(marker, "new")
                return subprocess.CompletedProcess(argv, code, "", "")

            return run

        fake_subprocess.on(
            "uv", "tool", "upgrade", side_effect=replace_env(upgrade_code)
        )
        fake_subprocess.on(
            "uv", "tool", "install", side_effect=replace_env(install_code)
        )
        fake_subprocess.on_match(
            lambda argv: argv[0] == str(tools_dir / "core" / "bin" / "python"),
            returncode=[0, startup_code, startup_code, 0],
        )

        with pytest.raises(SystemExit) as raised:
            setup.run_setup(tool_filter)

        assert getattr(raised.value, "reason", None) == reason
        assert marker.read_text() == "old"
        assert not _last_good(tools_dir).exists()

    @pytest.mark.usefixtures("own_package")
    def test_failed_update_restores_the_receipt_uv_rewrote_in_place(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        receipt = tools_dir / "core" / "uv-receipt.toml"
        receipt.write_text("old")

        def rewrite_receipt(
            argv: list[str], kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            receipt.write_text("new")
            return subprocess.CompletedProcess(argv, 1, "", "")

        fake_subprocess.on("uv", "tool", "upgrade", side_effect=rewrite_receipt)
        fake_subprocess.on("uv", "tool", "install", side_effect=rewrite_receipt)

        with pytest.raises(SystemExit):
            setup.run_setup()

        assert receipt.read_text() == "old"

    @pytest.mark.usefixtures("own_package")
    def test_failed_update_after_a_cut_short_one_restores_the_copy_saved_before_it(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        marker = tools_dir / "core" / "version"
        marker.write_text("broken")
        _last_good(tools_dir).mkdir(parents=True)
        (_last_good(tools_dir) / "version").write_text("good")
        fake_subprocess.on("uv", "tool", "install", returncode=1)
        fake_subprocess.on_match(
            lambda argv: argv[0] == str(tools_dir / "core" / "bin" / "python"),
            returncode=[1, 0],
        )

        with pytest.raises(SystemExit):
            setup.run_setup("cli")

        assert marker.read_text() == "good"

    @pytest.mark.usefixtures("own_package")
    @pytest.mark.parametrize(
        ("break_restore", "fix"),
        [
            ("copy-gone", "Please reinstall it with: uv tool install"),
            ("entrypoint-gone", "Please reinstall it with: uv tool install"),
            ("rename-fails", "Run `llm-prompts-recover`, or reinstall it with"),
        ],
    )
    def test_failed_restore_keeps_the_update_error_and_names_the_fix(
        self,
        tmp_path: Path,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        break_restore: str,
        fix: str,
    ) -> None:
        entrypoint = tmp_path / "bin" / "core"
        entrypoint.parent.mkdir()
        entrypoint.write_text("")
        entrypoint.chmod(0o755)
        (tools_dir / "core" / "uv-receipt.toml").write_text(
            f'[tool]\nentrypoints = [{{ name = "core", install-path = "{entrypoint}" }}]\n'
        )

        def break_it(argv: list[str], kwargs: Any) -> subprocess.CompletedProcess[str]:
            if break_restore == "copy-gone":
                shutil.rmtree(_last_good(tools_dir))
            elif break_restore == "entrypoint-gone":
                entrypoint.unlink()
            return subprocess.CompletedProcess(argv, 1, "", "")

        rename = Path.rename

        def cross_device(self: Path, target: Path) -> Path:
            if self == _last_good(tools_dir):
                raise OSError(18, "Invalid cross-device link")
            return rename(self, target)

        if break_restore == "rename-fails":
            monkeypatch.setattr(Path, "rename", cross_device)
        fake_subprocess.on("uv", "tool", "install", side_effect=break_it)

        with pytest.raises(SystemExit) as raised:
            setup.run_setup("cli")

        assert getattr(raised.value, "reason", None) == "tool_install_failed"
        assert fix in capsys.readouterr().err
        assert (tools_dir / "core" / "uv-receipt.toml").exists()

    @pytest.mark.usefixtures("own_package")
    def test_copy_sits_next_to_the_real_tools_dir_when_it_is_a_symlink(
        self,
        tmp_path: Path,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        real = tmp_path / "real" / "uv-tools"
        real.parent.mkdir()
        tools_dir.rename(real)
        link = tmp_path / "link"
        link.symlink_to(real)
        monkeypatch.setattr(setup, "_uv_tools_dir", lambda: link)
        copies: list[bool] = []

        def install(argv: list[str], kwargs: Any) -> subprocess.CompletedProcess[str]:
            copies.append(_last_good(real).is_dir())
            return subprocess.CompletedProcess(argv, 1, "", "")

        fake_subprocess.on("uv", "tool", "install", side_effect=install)

        with pytest.raises(SystemExit):
            setup.run_setup("cli")

        assert copies == [True]
        assert not _last_good(link).parent.exists()

    def test_an_error_after_the_install_keeps_the_new_env(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        marker = tools_dir / "core" / "version"
        marker.write_text("old")

        def upgrade(argv: list[str], kwargs: Any) -> subprocess.CompletedProcess[str]:
            _replace(marker, "new")
            return subprocess.CompletedProcess(argv, 0, "", "")

        fake_subprocess.on("uv", "tool", "upgrade", side_effect=upgrade)
        monkeypatch.setattr(
            "llm_prompts.telemetry_core.record_public_sources",
            MagicMock(side_effect=OSError("boom")),
        )

        with pytest.raises(OSError, match="boom"):
            setup.run_setup()

        assert marker.read_text() == "new"

    def test_a_good_update_removes_the_recover_script(
        self, tmp_path: Path, tools_dir: Path
    ) -> None:
        entrypoint = tmp_path / "bin" / "core"
        entrypoint.parent.mkdir()
        entrypoint.write_text("")
        entrypoint.chmod(0o755)
        (tools_dir / "core" / "uv-receipt.toml").write_text(
            f'[tool]\nentrypoints = [{{ name = "core", install-path = "{entrypoint}" }}]\n'
        )

        setup.run_setup()

        assert not (tmp_path / "bin" / "llm-prompts-recover").exists()

    def test_update_runs_without_a_copy_when_the_env_cannot_be_copied(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        def full_disk(source: Path, destination: Path, **kwargs: Any) -> None:
            destination.mkdir()
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(shutil, "copytree", full_disk)

        setup.run_setup()

        assert fake_subprocess.matching("uv", "tool", "upgrade")
        assert "No space left on device" in capsys.readouterr().err
        assert sorted(p.name for p in tools_dir.iterdir()) == ["core"]
        assert not list(_last_good(tools_dir).parent.glob("*"))

    @staticmethod
    def prepare_recover(tmp_path: Path, tools_dir: Path) -> Path:
        env_dir = tools_dir / "core"
        bin_dir = tmp_path / "bin"
        (env_dir / "uv-receipt.toml").write_text(
            '[tool]\nrequirements = [{ name = "core" }, { name = "cli" }]\n'
            f'entrypoints = [{{ name = "core", install-path = "{bin_dir / "core"}" }},'
            ' { name = "cli" }]\n'
        )
        bin_dir.mkdir()
        (env_dir / "bin").mkdir()
        (env_dir / "bin" / "python").write_text("#!/bin/sh\n")
        (env_dir / "bin" / "python").chmod(0o755)
        (env_dir / "version").write_text("old")
        setup._snapshot(env_dir, _last_good(tools_dir))
        _replace(env_dir / "version", "new")
        return bin_dir / "llm-prompts-recover"

    def test_snapshot_links_the_env_files(self, tools_dir: Path) -> None:
        env_dir = tools_dir / "core"
        (env_dir / "version").write_text("old")

        setup._snapshot(env_dir, _last_good(tools_dir))

        assert (_last_good(tools_dir) / "version").samefile(env_dir / "version")

    @pytest.mark.real_io
    def test_recover_script_restores_the_env_an_interrupted_update_replaced(
        self, tmp_path: Path, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        _REAL_RUN([self.prepare_recover(tmp_path, tools_dir)], check=True)

        assert (tools_dir / "core" / "version").read_text() == "old"
        assert not _last_good(tools_dir).exists()

    @pytest.mark.real_io
    def test_recover_script_fails_and_keeps_the_copy_when_the_env_cannot_be_removed(
        self, tmp_path: Path, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        script = self.prepare_recover(tmp_path, tools_dir)
        locked = tools_dir / "core" / "locked"
        locked.mkdir()
        (locked / "file").write_text("")
        locked.chmod(0o500)
        try:
            result = _REAL_RUN([script], capture_output=True, text=True)
        finally:
            locked.chmod(0o700)

        assert result.returncode != 0
        assert (_last_good(tools_dir) / "version").read_text() == "old"

    @pytest.mark.parametrize(("installed", "installs"), [("v1", 1), ("v2", 0)])
    def test_installed_release_differing_from_the_pin_forces_an_install(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        installed: str,
        installs: int,
    ) -> None:
        monkeypatch.setattr(
            setup, "_install_pins", lambda tools, hold, held: {"core": "v2"}
        )
        monkeypatch.setattr(
            "llm_prompts.cli._get_installed_revision", lambda name: installed
        )

        setup.run_setup()

        assert len(fake_subprocess.matching("uv", "tool", "install")) == installs

    @staticmethod
    def write_origin(tools_dir: Path, url: str, revision: str | None = None) -> None:
        dist_info = tools_dir / "core" / "lib" / "site-packages" / "core-0.1.dist-info"
        dist_info.mkdir(parents=True)
        vcs_info = {"vcs_info": {"requested_revision": revision}} if revision else {}
        (dist_info / "direct_url.json").write_text(json.dumps({"url": url, **vcs_info}))

    @pytest.mark.parametrize(
        ("installed_from", "configured", "installs", "revision"),
        [
            ("file:///elsewhere", "{core}", 1, None),
            ("file://{core}", "{core}", 0, None),
            ("https://github.com/o/other", "git+https://github.com/o/r.git", 1, None),
            ("https://github.com/o/r", "git+https://github.com/o/r.git", 0, None),
            ("ssh://git@github.com/o/r.git", "git+ssh://github.com/o/r@v1", 0, None),
            ("https://github.com/o/r", "git+https://github.com/o/r@v2", 1, "v1"),
            ("https://github.com/o/r", "git+https://github.com/o/r@v2", 0, "v2"),
            ("https://github.com/o/r", "git+https://github.com/o/r.git", 1, "v1"),
        ],
    )
    def test_installed_source_differing_from_the_configured_one_forces_an_install(
        self,
        tmp_path: Path,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        installed_from: str,
        configured: str,
        installs: int,
        revision: str | None,
    ) -> None:
        core = str(tmp_path / "core")
        tools = [
            {"name": "core", "source": configured.format(core=core)},
            {"name": "cli", "source": str(tmp_path / "cli")},
        ]
        monkeypatch.setattr(setup, "_load_config", lambda: tools)
        monkeypatch.setattr(setup, "_install_pins", lambda tools, hold, held: {})
        monkeypatch.setattr(setup, "_read_pyproject", lambda tool: None)
        self.write_origin(tools_dir, installed_from.format(core=core), revision)

        setup.run_setup()

        assert len(fake_subprocess.matching("uv", "tool", "install")) == installs

    def test_forced_reinstall_reports_a_change_even_if_uv_says_nothing_to_upgrade(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("uv", "tool", "upgrade", stderr="Nothing to upgrade\n")

        assert setup.run_setup() is True

    @pytest.mark.parametrize(
        ("installed_at", "upgrades", "installs"), [("v1", 0, 1), (SHA, 1, 0)]
    )
    def test_a_held_remote_tool_at_a_tag_installs_pinned_at_its_commit(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        installed_at: str,
        upgrades: int,
        installs: int,
    ) -> None:
        monkeypatch.setattr(
            setup, "_install_pins", lambda tools, hold, held: {"cli": SHA}
        )
        monkeypatch.setattr(cli, "_get_installed_revision", lambda name: installed_at)

        setup.run_setup(hold={"cli"})

        assert len(fake_subprocess.matching("uv", "tool", "upgrade")) == upgrades
        installed = fake_subprocess.matching("uv", "tool", "install")
        assert len(installed) == installs
        assert all(any(arg.endswith(f"cli@{SHA}") for arg in c) for c in installed)

    def test_a_held_tool_that_is_also_a_git_dependency_installs_at_its_commit(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(setup, "_git_dependencies", lambda tools: ["cli"])
        monkeypatch.setattr(
            setup, "_install_pins", lambda tools, hold, held: {"cli": SHA}
        )

        setup.run_setup("cli", hold={"cli"})

        assert len(fake_subprocess.matching("uv", "tool", "install")) == 1

    def test_a_held_tool_with_no_installed_commit_stops_before_any_fetch(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            setup, "_install_pins", lambda tools, hold, held: {"cli": "v1"}
        )
        monkeypatch.setattr(cli, "_get_installed_revision", lambda name: "v1")

        with pytest.raises(SystemExit) as raised:
            setup.run_setup(hold={"cli"})

        assert getattr(raised.value, "reason", None) == "held_source_needs_install"
        assert not fake_subprocess.matching("uv", "tool", "upgrade")
        assert not fake_subprocess.matching("uv", "tool", "install")

    def test_a_held_git_dependency_stops_a_full_install(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(setup, "_git_dependencies", lambda tools: ["dep"])

        with pytest.raises(SystemExit) as raised:
            setup.run_setup("cli", hold={"dep"})

        assert getattr(raised.value, "reason", None) == "held_source_needs_install"
        assert not fake_subprocess.matching("uv", "tool", "install")
        assert not _last_good(tools_dir).exists()

    @pytest.mark.parametrize("held", [None, {}], ids=["raise", "record"])
    def test_a_failed_upgrade_that_stops_on_a_held_source_restores_the_env_it_broke(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        held: dict[str, Reason] | None,
    ) -> None:
        monkeypatch.setattr(setup, "_git_dependencies", lambda tools: ["dep"])
        marker = tools_dir / "core" / "version"
        marker.write_text("old")
        problem: list[str] = []
        monkeypatch.setattr(
            setup, "_startup_problem", lambda env: problem[0] if problem else None
        )

        def break_env(argv: list[str], kwargs: Any) -> subprocess.CompletedProcess[str]:
            _replace(marker, "new")
            problem.append("broken")
            return subprocess.CompletedProcess(argv, 1, "", "")

        fake_subprocess.on("uv", "tool", "upgrade", side_effect=break_env)

        with pytest.raises(SystemExit) as raised:
            setup.run_setup(hold={"dep"}, held=held)

        assert getattr(raised.value, "reason", None) == "held_source_needs_install"
        assert marker.read_text() == "old"
        assert not _last_good(tools_dir).exists()

    def test_an_update_keeps_the_env_when_a_full_install_would_fetch_a_held_source(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(setup, "_git_dependencies", lambda tools: ["dep"])
        held: dict[str, Reason] = {}

        setup.run_setup("cli", hold={"dep"}, held=held)

        assert held == {"core": "held_source_needs_install"}
        assert not fake_subprocess.matching("uv", "tool", "install")

    @staticmethod
    def fail_install(
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        problem: str | None,
    ) -> None:
        fake_subprocess.on("uv", "tool", "install", returncode=1, stderr="boom\n")
        (tools_dir / "core" / "bin").mkdir(parents=True, exist_ok=True)
        (tools_dir / "core" / "bin" / "python").touch()
        monkeypatch.setattr(setup, "_startup_problem", lambda env: problem)

    def test_an_update_keeps_a_startable_env_whose_install_fails(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.fail_install(tools_dir, fake_subprocess, monkeypatch, None)
        held: dict[str, Reason] = {}

        assert setup.run_setup("cli", held=held) is False

        assert held == {"core": "tool_install_failed"}
        assert not (tools_dir.parent / "pyproject-stamp").exists()

    @pytest.mark.parametrize("env_has_script", [True, False])
    def test_an_update_stops_and_restores_the_script_a_failed_install_removed(
        self,
        tmp_path: Path,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        env_has_script: bool,
    ) -> None:
        self.fail_install(tools_dir, fake_subprocess, monkeypatch, None)
        script = tools_dir / "core" / "bin" / "core"
        if env_has_script:
            script.write_text("")
            script.chmod(0o755)
        entrypoint = tmp_path / "bin" / "core"
        entrypoint.parent.mkdir()
        entrypoint.write_text("")
        entrypoint.chmod(0o755)
        (tools_dir / "core" / "uv-receipt.toml").write_text(
            f'[tool]\nentrypoints = [{{ name = "core", install-path = "{entrypoint}" }}]\n'
        )
        marker = tools_dir / "core" / "version"
        marker.write_text("old")

        def half_install(
            argv: list[str], kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            _replace(marker, "new")
            entrypoint.unlink()
            return subprocess.CompletedProcess(argv, 1, "", "")

        fake_subprocess.on("uv", "tool", "install", side_effect=half_install)

        with pytest.raises(SystemExit) as raised:
            setup.run_setup("cli", held={})

        assert getattr(raised.value, "reason", None) == "tool_install_failed"
        assert marker.read_text() == "old"
        assert not (tmp_path / "pyproject-stamp").exists()
        err = capsys.readouterr().err
        if env_has_script:
            assert entrypoint.readlink() == script
            assert "Update failed, restored the previous env." in err
        else:
            assert f"The restored env is broken ({entrypoint} is missing)" in err

    def test_an_update_stops_when_a_failed_install_leaves_an_unstartable_env(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        self.fail_install(tools_dir, fake_subprocess, monkeypatch, "broken")

        with pytest.raises(SystemExit) as raised:
            setup.run_setup("cli", held={})

        assert getattr(raised.value, "reason", None) == "tool_install_failed"

    def test_named_tool_forces_a_full_reinstall_of_the_shared_env(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        setup.run_setup("cli")

        assert not fake_subprocess.matching("uv", "tool", "upgrade")
        assert len(fake_subprocess.matching("uv", "tool", "install")) == 1
        assert not fake_subprocess.matching("uv", "tool", "uninstall")

    def test_full_install_removes_members_old_tool_envs_then_installs_again(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        (tools_dir / "cli").mkdir()

        setup.run_setup("core")

        install, uninstall, reinstall = [
            c for c in fake_subprocess.commands if c[0] == "uv"
        ]
        assert install[:3] == ["uv", "tool", "install"]
        assert uninstall == ["uv", "tool", "uninstall", "cli"]
        assert reinstall == install
        assert "[cli] removed old tool env" in capsys.readouterr().out

    def test_failed_reinstall_after_removing_member_envs_keeps_the_new_env(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tools_dir / "cli").mkdir()
        marker = tools_dir / "core" / "version"
        marker.write_text("old")

        def install(argv: list[str], kwargs: Any) -> subprocess.CompletedProcess[str]:
            code = 1 if marker.read_text() == "new" else 0
            _replace(marker, "new")
            return subprocess.CompletedProcess(argv, code, "", "")

        fake_subprocess.on("uv", "tool", "install", side_effect=install)

        with pytest.raises(SystemExit):
            setup.run_setup("core")

        assert marker.read_text() == "new"
        assert not _last_good(tools_dir).exists()

    def test_upgrade_run_retries_removing_a_leftover_member_env(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tools_dir / "cli").mkdir()

        setup.run_setup()

        assert [c[:3] for c in fake_subprocess.commands if c[0] == "uv"] == [
            ["uv", "tool", "upgrade"],
            ["uv", "tool", "uninstall"],
            ["uv", "tool", "install"],
        ]

    def test_failed_install_keeps_members_old_tool_envs(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (tools_dir / "cli").mkdir()
        fake_subprocess.on("uv", "tool", "install", returncode=1)

        with pytest.raises(SystemExit):
            setup.run_setup("core")

        assert not fake_subprocess.matching("uv", "tool", "uninstall")

    def test_unknown_tool_name_exits(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        with pytest.raises(SystemExit):
            setup.run_setup("missing")

        assert "No tool named 'missing'" in capsys.readouterr().err
        assert not fake_subprocess.commands

    def test_config_name_differing_from_the_package_name_does_not_drift(
        self,
        tools_dir: Path,
        fake_subprocess: FakeSubprocess,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        source = tmp_path / "camel"
        source.mkdir()
        (source / "pyproject.toml").write_text('[project]\nname = "Camel_Tool"\n')
        tools: list[dict[str, Any]] = [
            {"name": "core", "source": str(tmp_path / "core")},
            {"name": "CamelTool", "source": str(source)},
        ]
        monkeypatch.setattr(setup, "_load_config", lambda: tools)
        self.write_receipt(tools_dir, ["core"])
        receipt = tools_dir / "core" / "uv-receipt.toml"
        receipt.write_text(
            receipt.read_text().replace('{ name = "cli" }', '{ name = "camel-tool" }')
        )

        setup.run_setup()

        assert not fake_subprocess.matching("uv", "tool", "install")
        install_cmd = setup._build_commands(tools, set()).install_cmd
        assert install_cmd[-4:-2] == ["--no-sources-package", "camel-tool"]

        setup.run_setup(force_reinstall={"CamelTool"})

        assert len(fake_subprocess.matching("uv", "tool", "install")) == 1

    def test_upgrade_that_drops_scripts_falls_back_to_a_full_install(
        self, tools_dir: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        self.write_receipt(tools_dir, ["core"])

        setup.run_setup()

        assert len(fake_subprocess.matching("uv", "tool", "install")) == 1


class TestRunParallelOrdered:
    def test_empty_input_returns_empty_list(self) -> None:
        assert setup._run_parallel_ordered([]) == []

    def test_preserves_submission_order(self) -> None:
        calls = [lambda: ["a"], lambda: ["b"], lambda: ["c"]]
        assert setup._run_parallel_ordered(calls) == [["a"], ["b"], ["c"]]


class TestRemoteHead:
    def test_returns_remote_sha(self, fake_subprocess: FakeSubprocess) -> None:
        fake_subprocess.on("ls-remote", stdout="deadbeef\tHEAD\n")
        assert setup._remote_head("https://x/repo.git", None) == "deadbeef"

    def test_returns_none_on_empty_output(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("ls-remote", stdout="")
        assert setup._remote_head("https://x/repo.git", "main") is None


class TestLatestReleaseTag:
    def test_picks_highest_stable_tag_with_its_peeled_commit(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on(
            "ls-remote",
            "--tags",
            stdout=(
                "a1\trefs/tags/v0.9.0\n"
                "b1\trefs/tags/v0.10.0\n"
                "b2\trefs/tags/v0.10.0^{}\n"
                "c1\trefs/tags/v0.11.0-rc1\n"
                "d1\trefs/tags/v0.2.0\n"
            ),
        )
        assert setup._latest_release_tag("https://x/repo.git") == ("v0.10.0", "b2")
        assert fake_subprocess.matching("ls-remote")[0][-3:] == [
            "--tags",
            "https://x/repo.git",
            "v*",
        ]

    def test_none_without_release_tags(self, fake_subprocess: FakeSubprocess) -> None:
        fake_subprocess.on("ls-remote", "--tags", stdout="a1\trefs/tags/v1-beta\n")
        assert setup._latest_release_tag("https://x/repo.git") is None


CHANGELOG = """# Changelog

## [0.3.0](https://x/compare/v0.2.0...v0.3.0) (2026-03-01)


### Features

* three

## [0.2.0](https://x/compare/v0.1.0...v0.2.0) (2026-02-01)

### Bug Fixes

* two

## [0.1.0](https://x/compare/v0.0.1...v0.1.0) (2026-01-01)

* one
"""


class TestReleaseNotes:
    def test_lists_the_sections_after_old_up_to_new_newest_first(self) -> None:
        assert setup.release_notes(CHANGELOG, "v0.1.0", "v0.3.0") == [
            (
                "## [0.3.0](https://x/compare/v0.2.0...v0.3.0) (2026-03-01)\n"
                "### Features\n* three"
            ),
            (
                "## [0.2.0](https://x/compare/v0.1.0...v0.2.0) (2026-02-01)\n"
                "### Bug Fixes\n* two"
            ),
        ]

    def test_empty_when_new_is_not_newer(self) -> None:
        assert setup.release_notes(CHANGELOG, "v0.3.0", "v0.3.0") == []

    def test_empty_without_a_changelog(self) -> None:
        assert setup.release_notes("", "v0.1.0", "v0.3.0") == []


class TestCommitSubjectsBetween:
    def test_lists_subjects_between_shas(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            repo=repo,
            stdout=fake_subprocess.log_lines("third", "second"),
        )
        assert setup._commit_subjects_between(repo, "base", "tip") == [
            "third",
            "second",
        ]

    def test_keeps_only_listed_commit_body_lines_with_their_subject(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            repo=repo,
            stdout=fake_subprocess.log_lines(
                "feat: batch\n\n* feat: a\n\n* feat: b\n\nmore text\n", "fix: c"
            ),
        )
        assert setup._commit_subjects_between(repo, "base", "tip") == [
            "feat: batch\n* feat: a\n* feat: b",
            "fix: c",
        ]

    def test_drops_merge_commits_listed_in_a_squash_body(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            repo=repo,
            stdout=fake_subprocess.log_lines(
                "feat: batch\n\n* feat: a\n\n* Merge branch 'main' into feat/a\n"
            ),
        )
        assert setup._commit_subjects_between(repo, "base", "tip") == [
            "feat: batch\n* feat: a"
        ]

    def test_squash_with_listed_commits_is_headed_by_its_pr_number(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            repo=repo,
            stdout=fake_subprocess.log_lines(
                "feat: add foo (+1 more) (#101)\n\n* feat: add foo\n\n* feat: add bar\n"
            ),
        )
        assert setup._commit_subjects_between(repo, "base", "tip") == [
            "PR #101\n* feat: add foo\n* feat: add bar"
        ]

    def test_more_suffix_is_stripped_from_a_subject(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            repo=repo,
            stdout=fake_subprocess.log_lines("feat: add foo (+2 more) (#101)"),
        )
        assert setup._commit_subjects_between(repo, "base", "tip") == [
            "feat: add foo (#101)"
        ]

    def test_skips_merge_commits(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on("log", "--pretty=format:%s%n%b%x1e", repo=repo)
        setup._commit_subjects_between(repo, "base", "tip")
        assert "--no-merges" in fake_subprocess.matching("log")[0]

    def test_returns_none_on_failure(
        self, fake_subprocess: FakeSubprocess, tmp_path: Path
    ) -> None:
        repo = tmp_path / "repo"
        fake_subprocess.on("log", "--pretty=format:%s%n%b%x1e", repo=repo, returncode=1)
        assert setup._commit_subjects_between(repo, "nope1", "nope2") is None


class TestFormatUpdateMessage:
    def test_lists_subjects(self) -> None:
        result = setup._format_update_message("core", ["Add feature X", "Fix bug Y"])
        assert len(result) == 1
        assert result[0] == ("[core] update available:\n- Add feature X\n- Fix bug Y")

    def test_caps_list_and_reports_remainder(self) -> None:
        subjects = [f"commit {i}" for i in range(25)]
        result = setup._format_update_message("core", subjects, cap=20)
        body = result[0]
        assert "- commit 19" in body
        assert "- commit 20" not in body
        assert "... and 5 more" in body

    def test_release_lists_every_section_under_its_changelog_link(self) -> None:
        sections = [f"## [0.{i}.0]\n* change {i}" for i in range(25)]
        body = setup._format_update_message(
            "core",
            None,
            release=("v0.0.0", "v0.24.0"),
            changelog="https://x/CHANGELOG.md",
            sections=sections,
        )[0]
        assert body.startswith(
            "[core] update available (v0.0.0 -> v0.24.0):\n"
            "Changelog: https://x/CHANGELOG.md\n"
            "- ## [0.0.0]\n  * change 0\n"
        )
        assert body.endswith("- ## [0.24.0]\n  * change 24")

    def test_release_without_sections_caps_its_commit_subjects(self) -> None:
        subjects = [f"commit {i}" for i in range(25)]
        body = setup._format_update_message(
            "core", subjects, release=("v0.1.0", "v0.2.0"), cap=20
        )[0]
        assert "- commit 19" in body
        assert "- commit 20" not in body
        assert body.endswith("... and 5 more")

    def test_indents_body_lines_under_their_subject(self) -> None:
        result = setup._format_update_message(
            "core", ["feat: batch\n* feat: a\n* feat: b", "fix: c"]
        )
        assert result[0] == (
            "[core] update available:\n"
            "- feat: batch\n"
            "  * feat: a\n"
            "  * feat: b\n"
            "- fix: c"
        )

    def test_cap_counts_commits_not_body_lines(self) -> None:
        messages = [f"commit {i}\nbody {i}" for i in range(21)]
        body = setup._format_update_message("core", messages, cap=20)[0]
        assert "  body 19" in body
        assert "commit 20" not in body
        assert "... and 1 more" in body

    def test_falls_back_to_sha_pair_when_subjects_missing(self) -> None:
        assert setup._format_update_message(
            "core", None, local="abc123aa", remote="def456bb"
        ) == ["[core] update available (abc123aa -> def456bb)"]

    def test_falls_back_to_bare_message_without_shas(self) -> None:
        assert setup._format_update_message("core", []) == ["[core] update available"]
