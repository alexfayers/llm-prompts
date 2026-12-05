"""Tests for the codex install target."""

from __future__ import annotations

from collections.abc import Container, Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
from conftest import fake_mcp_server

from llm_prompts.install import (
    _Agent,
    _AllExcept,
    _CodexAgent,
    _collect_content_srcs,
    _ensure_codex_doc_limit,
    get_managed_dirs,
)
from llm_prompts.install import main as install_main
from llm_prompts.render.manifest import read_rendered_rule, write_rendered_rules
from llm_prompts.render.template import render_template

pytestmark = pytest.mark.usefixtures("bare_tree")


def _make_rule(directory: Path, name: str, body: str = "body") -> Path:
    """Create a markdown rule file under directory and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(f"# {name}\n\n{body}\n", encoding="utf-8")
    return path


class TestRenderForCodex:
    def test_strips_frontmatter_and_normalises_body(self, tmp_path: Path) -> None:
        template = tmp_path / "rule.md"
        template.write_text(
            "---\ndescription: A rule\ncopilot_apply_to: '**'\n---\n\n"
            "# Heading\n\n\n\nBody text.\n",
            encoding="utf-8",
        )
        vars_file = tmp_path / "vars.json"
        vars_file.write_text("{}", encoding="utf-8")

        output = render_template(str(template), str(vars_file), "codex")

        assert "description:" not in output
        assert "---" not in output
        assert "# Heading" in output
        assert "\n\n\n" not in output
        assert output.endswith("\n")


class TestCollectContentSrcs:
    def test_overlay_wins_over_shared_and_orders_overlay_first(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        overlay = tmp_path / "overlay" / "shared" / "rules"
        _make_rule(shared, "coding.md", "shared-coding")
        _make_rule(shared, "git.md", "shared-git")
        _make_rule(overlay, "coding.md", "overlay-coding")

        agent = _Agent(
            name="codex", root_dir=root, dirs={"codex": {"rules": tmp_path / "dest"}}
        )
        collected = _collect_content_srcs(
            agent=agent,
            subdir="rules",
            shared_src=shared,
            overlay_srcs=[overlay],
            overlay_agent_srcs=[],
        )

        names = [name for name, _, _ in collected]
        sources = {name: src for name, src, _ in collected}
        assert names == ["coding.md", "git.md"]
        assert (
            sources["coding.md"]
            .read_text(encoding="utf-8")
            .endswith("overlay-coding\n")
        )

    def test_includes_agent_specific_when_not_in_shared(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        agent_rules = root / "codex" / "rules"
        _make_rule(shared, "coding.md", "shared-coding")
        _make_rule(agent_rules, "planning.md", "agent-planning")

        agent = _Agent(
            name="codex", root_dir=root, dirs={"codex": {"rules": tmp_path / "dest"}}
        )
        collected = _collect_content_srcs(
            agent=agent,
            subdir="rules",
            shared_src=shared,
            overlay_srcs=[],
            overlay_agent_srcs=[],
        )

        names = [name for name, _, _ in collected]
        agent_specific = {name: flag for name, _, flag in collected}
        assert names == ["coding.md", "planning.md"]
        assert agent_specific["coding.md"] is False
        assert agent_specific["planning.md"] is True


class TestCodexAgentsMdConcat:
    def _build(self, tmp_path: Path) -> _CodexAgent:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        _make_rule(shared, "000-canary.md", "canary body")
        _make_rule(shared, "coding.md", "coding body")
        _make_rule(root / "codex" / "rules", "planning.md", "planning body")
        (root / "codex" / "vars.json").write_text("{}", encoding="utf-8")
        dirs = {"codex": {"rules": tmp_path / "home" / ".codex"}}
        return _CodexAgent(name="codex", root_dir=root, dirs=dirs)

    def test_writes_single_agents_md_file(self, tmp_path: Path) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"

        installed = agent.install_rules(
            shared_src=shared, overlay_srcs=[], overlay_agent_srcs=[]
        )

        agents_md = tmp_path / "home" / ".codex" / "AGENTS.md"
        assert installed == {"AGENTS.md"}
        assert agents_md.is_file()
        assert not (tmp_path / "home" / ".codex" / "coding.md").exists()

    def test_concatenates_in_filename_order_deduped_bodies_only(
        self, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"

        agent.install_rules(shared_src=shared, overlay_srcs=[], overlay_agent_srcs=[])

        content = (tmp_path / "home" / ".codex" / "AGENTS.md").read_text(
            encoding="utf-8"
        )
        assert "---" not in content
        assert content.index("canary body") < content.index("coding body")
        assert content.index("coding body") < content.index("planning body")
        assert content.endswith("\n")
        assert "\n\n\n" not in content


@pytest.fixture
def rendered_rules_dir(tmp_path: Path) -> Iterator[Path]:
    """Redirect the rendered-rule cache to a temp directory for the duration of a test."""
    path = tmp_path / "rendered-rules"
    with patch("llm_prompts.render.manifest.rendered_rules_dir", return_value=path):
        yield path


class TestCodexAgentsMdSkip(TestCodexAgentsMdConcat):
    """Skip-set-aware AGENTS.md rendering, reusing the concat fixture's `_build`."""

    def _install(
        self, agent: _CodexAgent, shared: Path, skip_set: Container[Path] = frozenset()
    ) -> set[str]:
        """Call install_rules with the fixed empty overlay lists, varying only skip_set."""
        return agent.install_rules(
            shared_src=shared,
            overlay_srcs=[],
            overlay_agent_srcs=[],
            skip_set=skip_set,
        )

    def test_no_skip_contains_latest_text_of_every_rule(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"

        self._install(agent, shared)

        content = (tmp_path / "home" / ".codex" / "AGENTS.md").read_text(
            encoding="utf-8"
        )
        assert "canary body" in content
        assert "coding body" in content
        assert "planning body" in content

    def test_no_skip_cache_holds_every_rules_written_text(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"

        self._install(agent, shared)

        assert "canary body" in (read_rendered_rule("codex", "000-canary.md") or "")
        assert "coding body" in (read_rendered_rule("codex", "coding.md") or "")
        assert "planning body" in (read_rendered_rule("codex", "planning.md") or "")

    def test_skipped_rule_with_cached_text_uses_cached_text(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"
        coding_src = shared / "coding.md"
        write_rendered_rules("codex", {"coding.md": "old cached coding text"})

        self._install(agent, shared, skip_set=frozenset({coding_src.resolve()}))

        content = (tmp_path / "home" / ".codex" / "AGENTS.md").read_text(
            encoding="utf-8"
        )
        assert "old cached coding text" in content
        assert "coding body" not in content

    def test_skipping_one_rule_still_updates_others(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"
        coding_src = shared / "coding.md"
        write_rendered_rules("codex", {"coding.md": "old cached coding text"})

        self._install(agent, shared, skip_set=frozenset({coding_src.resolve()}))

        content = (tmp_path / "home" / ".codex" / "AGENTS.md").read_text(
            encoding="utf-8"
        )
        assert "canary body" in content
        assert "planning body" in content

    def test_skipped_rule_without_cache_leaves_existing_file_unchanged(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"
        coding_src = shared / "coding.md"
        agents_md = tmp_path / "home" / ".codex" / "AGENTS.md"
        agents_md.parent.mkdir(parents=True, exist_ok=True)
        existing = "previously installed content, unrelated to current sources\n"
        agents_md.write_text(existing, encoding="utf-8")

        self._install(agent, shared, skip_set=frozenset({coding_src.resolve()}))

        assert agents_md.read_text(encoding="utf-8") == existing

    def test_skipped_rule_without_cache_and_no_existing_file_writes_without_it(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"
        coding_src = shared / "coding.md"
        agents_md = tmp_path / "home" / ".codex" / "AGENTS.md"

        self._install(agent, shared, skip_set=frozenset({coding_src.resolve()}))

        assert agents_md.is_file()
        content = agents_md.read_text(encoding="utf-8")
        assert "coding body" not in content
        assert "canary body" in content
        assert "planning body" in content

    def test_only_rebuilds_from_cached_text_rendering_cache_misses(
        self, rendered_rules_dir: Path, tmp_path: Path
    ) -> None:
        agent = self._build(tmp_path)
        shared = agent.root_dir / "shared" / "rules"
        write_rendered_rules(
            "codex",
            {"000-canary.md": "cached canary text"},
        )

        self._install(
            agent,
            shared,
            skip_set=_AllExcept(frozenset({(shared / "coding.md").resolve()})),
        )

        content = (tmp_path / "home" / ".codex" / "AGENTS.md").read_text(
            encoding="utf-8"
        )
        assert "coding body" in content
        assert "cached canary text" in content
        assert "canary body" not in content
        assert "planning body" in content


@pytest.fixture
def codex_home(tmp_path: Path) -> Iterator[Path]:
    """Run `install codex` into a fake home with overlays and manifest redirected."""
    home = tmp_path / "home"
    home.mkdir()
    with (
        patch("llm_prompts.install.Path.home", return_value=home),
        patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
    ):
        install_main(["codex"])
        yield home


class TestCodexInstallLayout:
    def test_rules_land_in_single_agents_md(self, codex_home: Path) -> None:
        agents_md = codex_home / ".codex" / "AGENTS.md"
        assert agents_md.is_file()
        assert not (codex_home / ".codex" / "rules").exists()

    @pytest.mark.usefixtures("core_tree")
    def test_skills_materialize_into_codex_skills(self, codex_home: Path) -> None:
        skills = codex_home / ".codex" / "skills"
        assert (skills / "tdd").is_dir() and not (skills / "tdd").is_symlink()
        assert (skills / "git-usage").is_dir() and not (
            skills / "git-usage"
        ).is_symlink()

    @pytest.mark.usefixtures("core_tree")
    def test_ask_codex_excluded_from_codex_skills(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.install.shutil.which", return_value="/usr/bin/codex"),
        ):
            install_main(["codex"])

        skills = home / ".codex" / "skills"
        assert (skills / "tdd").is_dir() and not (skills / "tdd").is_symlink()
        assert not (skills / "ask-codex").exists()

    def test_reinstall_removes_stale_prompt(
        self, codex_home: Path, isolated_config_dir: Path
    ) -> None:
        manifest = isolated_config_dir / "installed.json"
        stray = codex_home / ".codex" / "prompts" / "stray.md"
        stray.parent.mkdir(parents=True)
        stray.write_text("stale", encoding="utf-8")
        import json

        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["agents"]["codex"]["files"].append(str(stray))
        manifest.write_text(json.dumps(data), encoding="utf-8")

        with (
            patch("llm_prompts.install.Path.home", return_value=codex_home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.install._running_as_installed_tool", return_value=True),
        ):
            install_main(["codex"])

        assert not stray.exists()


class TestCodexManagedDirs:
    def test_includes_skills_not_bare_codex_home(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        with patch("llm_prompts.install.Path.home", return_value=home):
            managed = set(get_managed_dirs())

        assert home / ".codex" / "skills" in managed
        assert home / ".codex" not in managed


class TestCodexDocLimit:
    def _write(
        self, tmp_path: Path, config: str, agents_md_bytes: int
    ) -> tuple[Path, Path]:
        config_path = tmp_path / "config.toml"
        config_path.write_text(config, encoding="utf-8")
        agents_md = tmp_path / "AGENTS.md"
        agents_md.write_text("x" * agents_md_bytes, encoding="utf-8")
        return config_path, agents_md

    def test_inserts_limit_before_first_table_when_over(self, tmp_path: Path) -> None:
        config = 'model = "gpt-5"\n\n[mcp_servers.foo]\ncommand = "foo"\n'
        config_path, agents_md = self._write(tmp_path, config, 40000)

        _ensure_codex_doc_limit(config_path, agents_md)

        text = config_path.read_text(encoding="utf-8")
        assert "project_doc_max_bytes = 65536" in text
        assert text.index("project_doc_max_bytes") < text.index("[mcp_servers.foo]")
        assert 'model = "gpt-5"' in text
        assert 'command = "foo"' in text

    def test_no_change_when_key_present(self, tmp_path: Path) -> None:
        config = "project_doc_max_bytes = 40000\n\n[t]\nx = 1\n"
        config_path, agents_md = self._write(tmp_path, config, 40000)

        _ensure_codex_doc_limit(config_path, agents_md)

        assert config_path.read_text(encoding="utf-8") == config

    def test_no_change_when_under_limit(self, tmp_path: Path) -> None:
        config = 'model = "gpt-5"\n\n[t]\nx = 1\n'
        config_path, agents_md = self._write(tmp_path, config, 100)

        _ensure_codex_doc_limit(config_path, agents_md)

        assert config_path.read_text(encoding="utf-8") == config

    def test_install_raises_limit_for_real_agents_md(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        codex_dir = home / ".codex"
        codex_dir.mkdir(parents=True)
        (codex_dir / "config.toml").write_text(
            'model = "gpt-5"\n\n[mcp_servers.foo]\ncommand = "foo"\n',
            encoding="utf-8",
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            install_main(["codex"])

        assert (codex_dir / "AGENTS.md").stat().st_size > 0
        config_text = (codex_dir / "config.toml").read_text(encoding="utf-8")
        agents_md_size = (codex_dir / "AGENTS.md").stat().st_size
        expected = agents_md_size > 32768
        assert ("project_doc_max_bytes = 65536" in config_text) is expected


class TestCodexReviewProfile:
    PROFILE = "llm-prompts-review"
    CONFIG = (
        '[mcp_servers.srv-a]\ncommand = "a"\n\n'
        '[mcp_servers.srv-r]\nurl = "http://mcp.test/mcp"\n\n'
        '[plugins."tool@market"]\nenabled = true\n'
    )

    @pytest.fixture
    def home(self, tmp_path: Path) -> Path:
        home = tmp_path / "home"
        (home / ".codex").mkdir(parents=True)
        return home

    @pytest.fixture
    def overlay(self, tmp_path: Path) -> Path:
        shared = tmp_path / "overlay" / "shared"
        skill = shared / "skills" / "ask-codex" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text(
            "---\nname: ask-codex\ndescription: d\n---\n\ncodex -p {{CODEX_REVIEW_PROFILE}}\n",
            encoding="utf-8",
        )
        agent = shared / "agents" / "reviewer.md"
        agent.parent.mkdir(parents=True)
        agent.write_text(
            "---\nname: reviewer\ndescription: d\nmcp_read_only: [srv-r]\n---\n\nbody\n",
            encoding="utf-8",
        )
        return tmp_path / "overlay"

    def _install(self, home: Path, overlay: Path, targets: list[str]) -> None:
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths", return_value=[overlay]
            ),
            patch("llm_prompts.install._running_as_installed_tool", return_value=True),
        ):
            install_main(targets)

    def test_claude_install_writes_profile_allowing_only_reviewer_read_only_tools(
        self, home: Path, overlay: Path, isolated_config_dir: Path
    ) -> None:
        import json
        import tomllib

        (home / ".codex" / "config.toml").write_text(self.CONFIG, encoding="utf-8")

        with fake_mcp_server(
            [{"name": "get", "annotations": {"readOnlyHint": True}}, {"name": "put"}]
        ):
            self._install(home, overlay, ["claude-code"])

        profile = home / ".codex" / f"{self.PROFILE}.config.toml"
        assert tomllib.loads(profile.read_text(encoding="utf-8")) == {
            "mcp_servers": {
                "srv-a": {"enabled": False},
                "srv-r": {"enabled_tools": ["get"]},
            },
            "plugins": {"tool@market": {"enabled": False}},
        }
        manifest = json.loads(
            (isolated_config_dir / "installed.json").read_text(encoding="utf-8")
        )
        assert str(profile) in manifest["agents"]["claude-code"]["files"]

    def test_pi_only_install_leaves_codex_review_profile_untouched(
        self, home: Path, overlay: Path, isolated_config_dir: Path
    ) -> None:
        (home / ".codex" / "config.toml").write_text(self.CONFIG, encoding="utf-8")

        self._install(home, overlay, ["pi"])

        assert not (home / ".codex" / f"{self.PROFILE}.config.toml").exists()
