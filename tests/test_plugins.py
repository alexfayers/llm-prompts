"""Tests for plugin-source cloning, discovery, and validation."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from conftest import FakeSubprocess

from llm_prompts import cli
from llm_prompts.common.exit_reason import ExitReason
from llm_prompts.tools import plugins, setup


class TestLoadPlugins:
    def test_no_config_returns_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert plugins._load_plugins() == []

    def test_config_without_plugins_returns_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = tmp_path / "config.toml"
        config.write_text('[[tools]]\nname = "x"\nsource = "https://x.git"\n')
        monkeypatch.setattr(setup, "config_path", lambda: config)
        assert plugins._load_plugins() == []

    def test_malformed_config_exits_naming_the_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = tmp_path / "config.toml"
        config.write_text('[[plugins]\nname = "a"\n')
        monkeypatch.setattr(setup, "config_path", lambda: config)
        with pytest.raises(ExitReason) as stopped:
            plugins._load_plugins()
        assert str(stopped.value.code).startswith(f"{config} is not valid TOML: ")

    def test_config_with_plugins_returns_all(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = tmp_path / "config.toml"
        config.write_text(
            '[[plugins]]\nname = "a"\nsource = "https://a.git"\n\n'
            '[[plugins]]\nname = "b"\nsource = "https://b.git"\n'
        )
        monkeypatch.setattr(setup, "config_path", lambda: config)
        result = plugins._load_plugins()
        assert [p["name"] for p in result] == ["a", "b"]


class TestValidatePlugins:
    def test_missing_name_is_error(self) -> None:
        errors = plugins._validate_plugins([{"source": "https://a.git"}])
        assert len(errors) == 1

    def test_non_git_source_is_error(self) -> None:
        errors = plugins._validate_plugins([{"name": "a", "source": "~/local/path"}])
        assert len(errors) == 1
        assert "a" in errors[0]

    def test_valid_git_url_has_no_errors(self) -> None:
        errors = plugins._validate_plugins(
            [{"name": "a", "source": "https://github.com/u/r.git"}]
        )
        assert errors == []

    def test_non_table_frontmatter_overrides_is_error(self) -> None:
        errors = plugins._validate_plugins(
            [
                {
                    "name": "a",
                    "source": "https://github.com/u/r.git",
                    "frontmatter_overrides": "nope",
                }
            ]
        )
        assert len(errors) == 1
        assert "frontmatter_overrides" in errors[0]

    def test_non_table_value_under_skill_name_is_error(self) -> None:
        errors = plugins._validate_plugins(
            [
                {
                    "name": "a",
                    "source": "https://github.com/u/r.git",
                    "frontmatter_overrides": {"skill-a": "nope"},
                }
            ]
        )
        assert len(errors) == 1
        assert "skill-a" in errors[0]

    def test_non_scalar_override_value_is_error(self) -> None:
        errors = plugins._validate_plugins(
            [
                {
                    "name": "a",
                    "source": "https://github.com/u/r.git",
                    "frontmatter_overrides": {"skill-a": {"key": [1, 2]}},
                }
            ]
        )
        assert len(errors) == 1
        assert "key" in errors[0]

    def test_str_bool_int_mix_scoped_to_one_skill_has_no_errors(self) -> None:
        errors = plugins._validate_plugins(
            [
                {
                    "name": "a",
                    "source": "https://github.com/u/r.git",
                    "frontmatter_overrides": {
                        "skill-a": {
                            "disable-model-invocation": False,
                            "description": "custom",
                            "priority": 1,
                        }
                    },
                }
            ]
        )
        assert errors == []


class TestStringifyOverride:
    def test_true_becomes_lowercase_true(self) -> None:
        assert plugins._stringify_override(True) == "true"

    def test_false_becomes_lowercase_false(self) -> None:
        assert plugins._stringify_override(False) == "false"

    def test_int_stringified(self) -> None:
        assert plugins._stringify_override(3) == "3"

    def test_str_passed_through(self) -> None:
        assert plugins._stringify_override("x") == "x"


def _make_skill(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text("# skill\n")


class TestDiscoverSkills:
    def test_single_skill_at_root_uses_checkout_name(self, tmp_path: Path) -> None:
        checkout = tmp_path / "i-have-adhd"
        checkout.mkdir()
        (checkout / "SKILL.md").write_text("# skill\n")
        result = plugins.discover_skills(checkout, None)
        assert result == [("i-have-adhd", checkout)]

    def test_nested_skills_use_leaf_names(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "engineering" / "tdd")
        _make_skill(checkout / "skills" / "productivity" / "focus")
        result = plugins.discover_skills(checkout, None)
        names = sorted(name for name, _ in result)
        assert names == ["focus", "tdd"]

    def test_subset_filters_to_requested(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "tdd")
        _make_skill(checkout / "skills" / "focus")
        result = plugins.discover_skills(checkout, ["tdd"])
        assert [name for name, _ in result] == ["tdd"]

    def test_unknown_subset_name_raises_listing_available(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "tdd")
        with pytest.raises(ValueError) as excinfo:
            plugins.discover_skills(checkout, ["nope"])
        message = str(excinfo.value)
        assert "nope" in message
        assert "tdd" in message

    def test_duplicate_leaf_name_first_wins(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "a" / "tdd")
        _make_skill(checkout / "skills" / "b" / "tdd")
        result = plugins.discover_skills(checkout, None)
        assert result == [("tdd", checkout / "skills" / "a" / "tdd")]
        assert "Duplicate skill name 'tdd'" in capsys.readouterr().err

    def test_unsupported_component_is_not_shown_by_default(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "tdd")
        (checkout / "hooks").mkdir()
        plugins.discover_skills(checkout, None)
        assert "not yet supported" not in capsys.readouterr().err

    def test_skill_outside_skills_dir_is_ignored(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "tdd")
        _make_skill(checkout / ".cursor" / "skills" / "tdd")
        result = plugins.discover_skills(checkout, None)
        assert result == [("tdd", checkout / "skills" / "tdd")]

    def test_skills_dir_takes_precedence_over_root(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        checkout = tmp_path / "example-plugin"
        checkout.mkdir()
        (checkout / "SKILL.md").write_text("# root\n")
        _make_skill(checkout / "skills" / "example-plugin")
        result = plugins.discover_skills(checkout, None)
        assert result == [("example-plugin", checkout / "skills" / "example-plugin")]
        assert "Duplicate" not in capsys.readouterr().err

    def test_empty_skills_dir_falls_back_to_root(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        (checkout / "skills").mkdir(parents=True)
        (checkout / "SKILL.md").write_text("# root\n")
        result = plugins.discover_skills(checkout, None)
        assert result == [("repo", checkout)]

    def test_symlinked_same_file_skipped_silently(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        checkout = tmp_path / "example-plugin"
        real = checkout / "skills" / "alpha" / "shared"
        _make_skill(real)
        alias = checkout / "skills" / "beta" / "shared"
        alias.mkdir(parents=True)
        (alias / "SKILL.md").symlink_to(real / "SKILL.md")
        result = plugins.discover_skills(checkout, None)
        assert result == [("shared", real)]
        assert "Duplicate" not in capsys.readouterr().err

    def test_different_names_same_file_both_kept(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        checkout = tmp_path / "example-plugin"
        real = checkout / "skills" / "alpha"
        _make_skill(real)
        alias = checkout / "skills" / "beta"
        alias.mkdir(parents=True)
        (alias / "SKILL.md").symlink_to(real / "SKILL.md")
        result = plugins.discover_skills(checkout, None)
        names = sorted(name for name, _ in result)
        assert names == ["alpha", "beta"]
        assert "Duplicate" not in capsys.readouterr().err


class TestDiscoverAgents:
    def test_default_agents_dir_is_searched_recursively(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        (checkout / "agents" / "nested").mkdir(parents=True)
        (checkout / "agents" / "a.md").write_text("a")
        (checkout / "agents" / "nested" / "b.md").write_text("b")
        (checkout / "agents" / "notes.txt").write_text("c")
        assert plugins.discover_agents(checkout) == [
            checkout / "agents" / "a.md",
            checkout / "agents" / "nested" / "b.md",
        ]

    def test_no_agents_dir_yields_nothing(self, tmp_path: Path) -> None:
        assert plugins.discover_agents(tmp_path) == []

    def _manifest(self, checkout: Path, agents: str) -> None:
        (checkout / ".claude-plugin").mkdir(parents=True)
        (checkout / ".claude-plugin" / "plugin.json").write_text(
            f'{{"agents": {agents}}}'
        )

    def test_manifest_agents_key_replaces_default(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        (checkout / "agents").mkdir(parents=True)
        (checkout / "agents" / "default.md").write_text("d")
        (checkout / "custom").mkdir()
        (checkout / "custom" / "c.md").write_text("c")
        self._manifest(checkout, '["./custom"]')
        assert plugins.discover_agents(checkout) == [checkout / "custom" / "c.md"]

    def test_manifest_accepts_agent_files(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        checkout.mkdir()
        (checkout / "one.md").write_text("1")
        self._manifest(checkout, '["./one.md", "./missing.md"]')
        assert plugins.discover_agents(checkout) == [checkout / "one.md"]

    @pytest.mark.parametrize("value", ["5", "true", '{"a": 1}', "null"])
    def test_non_string_or_list_agents_value_yields_nothing(
        self, tmp_path: Path, value: str
    ) -> None:
        checkout = tmp_path / "repo"
        (checkout / "agents").mkdir(parents=True)
        (checkout / "agents" / "a.md").write_text("a")
        self._manifest(checkout, value)
        assert plugins.discover_agents(checkout) == []

    def test_absent_agents_key_keeps_default(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        (checkout / "agents").mkdir(parents=True)
        (checkout / "agents" / "a.md").write_text("a")
        (checkout / ".claude-plugin").mkdir()
        (checkout / ".claude-plugin" / "plugin.json").write_text('{"name": "x"}')
        assert plugins.discover_agents(checkout) == [checkout / "agents" / "a.md"]

    def test_paths_outside_checkout_are_rejected(self, tmp_path: Path) -> None:
        checkout = tmp_path / "repo"
        checkout.mkdir()
        (tmp_path / "outside.md").write_text("x")
        (checkout / "agents").mkdir()
        (checkout / "agents" / "link.md").symlink_to(tmp_path / "outside.md")
        assert plugins.discover_agents(checkout) == []
        self._manifest(checkout, '["../outside.md"]')
        assert plugins.discover_agents(checkout) == []

    def test_does_not_warn_about_agents(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        checkout = tmp_path / "repo"
        _make_skill(checkout / "skills" / "tdd")
        (checkout / "agents").mkdir()
        plugins.discover_skills(checkout, None)
        assert "agents" not in capsys.readouterr().err


class TestEnsureCloned:
    def test_clones_when_missing(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        upstream = tmp_path / "upstream"
        plugin = {"name": "p", "source": f"git+file://{upstream}"}
        dest = plugins.ensure_cloned(plugin)
        assert dest is not None
        fake_subprocess.assert_sequence("clone")
        assert fake_subprocess.commands[0] == [
            "git",
            "clone",
            f"file://{upstream}",
            str(dest),
        ]

    def test_noop_when_already_cloned(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        plugin = {"name": "p", "source": f"git+file://{tmp_path / 'upstream'}"}
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        result = plugins.ensure_cloned(plugin)

        assert result == dest
        assert fake_subprocess.matching("clone") == []

    def test_returns_none_when_clone_fails(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        fake_subprocess.on("clone", returncode=1, stderr="fatal: repository not found")
        plugin = {"name": "p", "source": f"git+file://{tmp_path / 'does-not-exist'}"}
        assert plugins.ensure_cloned(plugin) is None


class TestPullPluginSources:
    def test_reset_hard_tracks_force_updated_upstream(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        upstream = tmp_path / "upstream"
        config = tmp_path / "config.toml"
        config.write_text(
            f'[[plugins]]\nname = "p"\nsource = "git+file://{upstream}"\n'
        )
        monkeypatch.setattr(setup, "config_path", lambda: config)
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        fake_subprocess.on(
            "rev-parse", "--short", "HEAD", stdout=["aaaaaaa\n", "bbbbbbb\n"]
        )
        fake_subprocess.on(
            "rev-parse", "--abbrev-ref", "origin/HEAD", stdout="origin/main\n"
        )

        plugins.pull_plugin_sources()

        fake_subprocess.assert_sequence(
            "rev-parse --short HEAD",
            "fetch",
            "rev-parse --abbrev-ref",
            "reset --hard",
            "rev-parse --short HEAD",
        )
        assert "[p] updated to bbbbbbb" in capsys.readouterr().out

    def test_no_output_when_already_up_to_date(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        upstream = tmp_path / "upstream"
        config = tmp_path / "config.toml"
        config.write_text(
            f'[[plugins]]\nname = "p"\nsource = "git+file://{upstream}"\n'
        )
        monkeypatch.setattr(setup, "config_path", lambda: config)
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        fake_subprocess.on("rev-parse", "--short", "HEAD", stdout="aaaaaaa\n")
        capsys.readouterr()

        plugins.pull_plugin_sources()

        assert capsys.readouterr().out == ""

    def test_reports_fetch_failure_instead_of_silently_skipping(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        upstream = tmp_path / "upstream"
        config = tmp_path / "config.toml"
        config.write_text(
            f'[[plugins]]\nname = "p"\nsource = "git+file://{upstream}"\n'
        )
        monkeypatch.setattr(setup, "config_path", lambda: config)
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        fake_subprocess.on("rev-parse", "--short", "HEAD", stdout="aaaaaaa\n")
        fake_subprocess.on(
            "fetch", returncode=128, stderr="fatal: unable to create '.../main.lock'"
        )
        capsys.readouterr()

        assert plugins.pull_plugin_sources() == {"p": "source_fetch_failed"}

        out = capsys.readouterr().out
        assert "[p] fetch failed" in out
        assert "main.lock" in out
        fake_subprocess.assert_sequence(
            "rev-parse --short HEAD",
            "fetch",
        )

    def test_prints_update_message_when_tip_changes(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        upstream = tmp_path / "upstream"
        config = tmp_path / "config.toml"
        config.write_text(
            f'[[plugins]]\nname = "p"\nsource = "git+file://{upstream}"\n'
        )
        monkeypatch.setattr(setup, "config_path", lambda: config)
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        fake_subprocess.on(
            "rev-parse", "--short", "HEAD", stdout=["aaaaaaa\n", "bbbbbbb\n"]
        )
        capsys.readouterr()

        plugins.pull_plugin_sources()

        assert "[p] updated to" in capsys.readouterr().out

    def test_prints_messages_in_config_order(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        fake_subprocess: FakeSubprocess,
    ) -> None:
        names = ["a", "b", "c"]
        config = tmp_path / "config.toml"
        config.write_text(
            "".join(
                f'[[plugins]]\nname = "{name}"\n'
                f'source = "git+file://{tmp_path / f"upstream-{name}"}"\n\n'
                for name in names
            )
        )
        monkeypatch.setattr(setup, "config_path", lambda: config)

        for name in names:
            dest = plugins._checkout_dir(name)
            (dest / ".git").mkdir(parents=True)
            fake_subprocess.on(
                "rev-parse",
                "--short",
                "HEAD",
                repo=dest,
                stdout=["aaaaaaa\n", "bbbbbbb\n"],
            )
        capsys.readouterr()

        plugins.pull_plugin_sources()

        printed = [
            line.split("]")[0][1:]
            for line in capsys.readouterr().out.splitlines()
            if line.startswith("[")
        ]
        assert printed == names


class TestPluginSourceMessages:
    def test_not_cloned_reports_missing(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        messages = plugins.plugin_source_messages(
            {"name": "p", "source": "https://x.git"}
        )
        assert len(messages) == 1
        assert "not cloned" in messages[0]

    def test_up_to_date_returns_empty(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        plugin = {"name": "p", "source": f"git+file://{tmp_path / 'upstream'}"}
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        fake_subprocess.on("rev-parse", "HEAD", stdout="aaaaaaa\n")
        fake_subprocess.on("ls-remote", stdout="aaaaaaa\tHEAD\n")

        assert plugins.plugin_source_messages(plugin) == []

    def test_update_available_lists_commit_subjects(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        plugin = {"name": "p", "source": f"git+file://{tmp_path / 'upstream'}"}
        dest = plugins._checkout_dir("p")
        (dest / ".git").mkdir(parents=True)

        fake_subprocess.on("rev-parse", "HEAD", stdout="aaaaaaa\n")
        fake_subprocess.on("ls-remote", stdout="bbbbbbb\tHEAD\n")
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            stdout=fake_subprocess.log_lines("second commit subject"),
        )

        messages = plugins.plugin_source_messages(plugin)
        assert len(messages) == 1
        assert messages[0] == (
            "[p] update available (aaaaaaa -> bbbbbbb, 1 commit):\n- second commit subject"
        )
        (log,) = fake_subprocess.matching("log")
        assert "aaaaaaa..bbbbbbb" in log

    def test_a_failed_target_write_fails_the_check(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        (plugins._checkout_dir("p") / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-parse", "HEAD", stdout="aaaaaaa\n")
        fake_subprocess.on("ls-remote", stdout="bbbbbbb\tHEAD\n")
        fake_subprocess.on("rev-parse", "--verify", stdout="ccccccc\n")
        fake_subprocess.on("update-ref", returncode=1, stderr="cannot lock ref")
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            stdout=fake_subprocess.log_lines("stale"),
        )
        config = tmp_path / "config.toml"
        config.touch()
        monkeypatch.setattr(setup, "config_path", lambda: config)
        monkeypatch.setattr(setup, "_load_config", lambda _config: [])
        monkeypatch.setattr(
            plugins,
            "_load_plugins",
            lambda _config: [{"name": "p", "source": f"git+file://{tmp_path}"}],
        )

        checked = cli._collect_update_messages()
        rebuilt = cli._collect_update_messages(
            previous=(cli._installed_fingerprint(), checked)
        )

        assert checked[0].startswith("[p] update check failed")
        assert rebuilt == checked

    def test_without_fetching_compares_against_the_resolved_target(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (plugins._checkout_dir("p") / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-parse", "HEAD", stdout="aaaaaaa\n")
        fake_subprocess.on(
            "rev-parse",
            "--verify",
            "--quiet",
            "refs/llm-prompts/upstream^{commit}",
            stdout="bbbbbbb\n",
        )
        fake_subprocess.on(
            "log",
            "--pretty=format:%s%n%b%x1e",
            stdout=fake_subprocess.log_lines("second commit subject"),
        )
        plugin = {"name": "p", "source": f"git+file://{tmp_path / 'upstream'}"}

        messages = plugins.plugin_source_messages(plugin, fetch=False)

        assert messages == [
            "[p] update available (aaaaaaa -> bbbbbbb, 1 commit):\n- second commit subject"
        ]
        assert fake_subprocess.matching("ls-remote") == []
        assert fake_subprocess.matching("fetch") == []
        (log,) = fake_subprocess.matching("log")
        assert "aaaaaaa..bbbbbbb" in log

    @pytest.mark.real_io
    def test_without_fetching_reuses_the_target_the_remote_check_resolved(
        self, tmp_path: Path
    ) -> None:
        upstream = tmp_path / "upstream"

        def git(*args: str) -> None:
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(upstream),
                    "-c",
                    "user.name=t",
                    "-c",
                    "user.email=t@t",
                    *args,
                ],
                check=True,
                capture_output=True,
            )

        upstream.mkdir()
        git("init", "-q", "-b", "main")
        git("commit", "-q", "--allow-empty", "-m", "tagged")
        git("tag", "both")
        git("switch", "-q", "-c", "both")
        (upstream / "skills" / "s").mkdir(parents=True)
        (upstream / "skills" / "s" / "SKILL.md").write_text("s\n")
        git("add", "skills")
        git("commit", "-q", "-m", "branched")
        git("switch", "-q", "main")
        plugin = {"name": "p", "source": f"git+file://{upstream}", "ref": "both"}
        assert plugins.ensure_cloned(plugin) is not None
        git("branch", "-q", "-D", "both")

        fetched = plugins.plugin_source_messages(plugin)

        assert plugins.plugin_source_messages(plugin, fetch=False) == fetched

    @pytest.fixture
    def outdated_plugin(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fake_subprocess: FakeSubprocess,
    ) -> dict[str, str]:
        (plugins._checkout_dir("p") / ".git").mkdir(parents=True)
        fake_subprocess.on("rev-parse", "HEAD", stdout="aaaaaaa\n")
        fake_subprocess.on("ls-remote", stdout="bbbbbbb\tHEAD\n")
        return {"name": "p", "source": f"git+file://{tmp_path / 'upstream'}"}

    def test_no_commits_touching_installed_files_reports_nothing(
        self, outdated_plugin: dict[str, str], fake_subprocess: FakeSubprocess
    ) -> None:
        fake_subprocess.on("log", "--pretty=format:%s%n%b%x1e", stdout="")

        assert plugins.plugin_source_messages(outdated_plugin) == []

    def test_unreadable_log_falls_back_to_short_shas(
        self, tmp_path: Path, fake_subprocess: FakeSubprocess
    ) -> None:
        (plugins._checkout_dir("p") / ".git").mkdir(parents=True)
        local, remote = "a" * 40, "b" * 40
        fake_subprocess.on("rev-parse", "HEAD", stdout=f"{local}\n")
        fake_subprocess.on("ls-remote", stdout=f"{remote}\tHEAD\n")
        fake_subprocess.on("log", "--pretty=format:%s%n%b%x1e", returncode=128)
        plugin = {"name": "p", "source": f"git+file://{tmp_path / 'upstream'}"}

        assert plugins.plugin_source_messages(plugin) == [
            "[p] update available (aaaaaaaa -> bbbbbbbb)"
        ]

    def test_log_is_limited_to_installed_skill_paths(
        self, outdated_plugin: dict[str, str], fake_subprocess: FakeSubprocess
    ) -> None:
        plugins.plugin_source_messages(outdated_plugin)

        (log,) = fake_subprocess.matching("log")
        assert log[log.index("--") + 1 :] == ["skills", "SKILL.md"]

    def test_log_is_limited_to_the_configured_skill_subset(
        self, outdated_plugin: dict[str, str], fake_subprocess: FakeSubprocess
    ) -> None:
        plugins.plugin_source_messages({**outdated_plugin, "skills": ["alpha"]})

        (log,) = fake_subprocess.matching("log")
        assert log[log.index("--") + 1 :] == [
            ":(glob)skills/**/alpha/**",
            "SKILL.md",
        ]
