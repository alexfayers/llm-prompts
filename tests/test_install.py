"""Tests for env-gated rule installation."""

from __future__ import annotations

import importlib.resources
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from conftest import FakeSubprocess, run_capturing_exit

from llm_prompts.cli import PARTIAL_UPDATE_EXIT
from llm_prompts.common.console import log
from llm_prompts.home import config_dir, set_root
from llm_prompts.install import (
    _GATING_FRONTMATTER_KEYS,
    AGENT_CLASSES,
    _Agent,
    _carry_forward,
    _cleanup_stale,
    _collect_content_srcs,
    _get_dirs,
    _install_agents,
    _install_content,
    _install_linked,
    _install_pi_packages,
    _install_plugin_skills,
    _install_rendered,
    _install_skills,
    _linked_content,
    _materialize_builtin_skill,
    _materialize_override_skill,
    _migrate_curl_pi,
    _parse_roles,
    _passes_gate,
    _pi_definitions,
    _rendered_content,
    _sync_pi_version,
    _targets_agent,
    get_source_for_managed_file,
    partial_source,
    prompts_dir,
    try_enable_task_tools_claude_code,
    try_install_hooks_claude_code,
    try_install_hooks_pi,
    try_install_memory_claude_code,
    try_install_memory_pi,
    user_binary,
)
from llm_prompts.install import main as install_main
from llm_prompts.render.manifest import AgentManifest
from llm_prompts.render.template import (
    _read_text,
    env_set,
    render_template,
    resolve_frontmatter,
    split_frontmatter,
    strip_gating_keys,
)
from llm_prompts.size.guard import Violation
from llm_prompts.size.limits import AGENT_DESCRIPTION_CHARS, FINALS
from llm_prompts.tools.setup import _running_as_installed_tool


def _make_rule(directory: Path, name: str, body: str = "body") -> Path:
    """Create a markdown rule file under directory and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(body, encoding="utf-8")
    return path


class TestEnvVarSet:
    def test_true_when_set_in_os_environ(self) -> None:
        with patch.dict("os.environ", {"MY_FLAG": "1"}):
            assert env_set("MY_FLAG") is True

    @pytest.mark.parametrize("value", ["0", "false", "off", "2"])
    def test_false_when_claude_reads_the_value_as_off(
        self, tmp_path: Path, value: str
    ) -> None:
        with (
            patch.dict("os.environ", {"MY_FLAG": value}),
            patch.object(Path, "home", return_value=tmp_path),
        ):
            assert env_set("MY_FLAG") is False

    def test_false_when_unset_and_no_settings_file(self, tmp_path: Path) -> None:
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(Path, "home", return_value=tmp_path),
        ):
            assert env_set("MY_FLAG") is False

    def test_true_when_set_in_claude_settings_env_block(self, tmp_path: Path) -> None:
        settings_dir = tmp_path / ".claude"
        settings_dir.mkdir()
        (settings_dir / "settings.json").write_text(
            '{"env": {"MY_FLAG": "1"}}', encoding="utf-8"
        )
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(Path, "home", return_value=tmp_path),
        ):
            assert env_set("MY_FLAG") is True

    def test_false_when_settings_json_is_malformed(self, tmp_path: Path) -> None:
        settings_dir = tmp_path / ".claude"
        settings_dir.mkdir()
        (settings_dir / "settings.json").write_text("not json", encoding="utf-8")
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(Path, "home", return_value=tmp_path),
        ):
            assert env_set("MY_FLAG") is False


class TestPassesGate:
    def test_true_when_no_frontmatter(self, tmp_path: Path) -> None:
        rule = _make_rule(tmp_path, "rule.md", "# Rule\n\nbody\n")
        assert _passes_gate(rule) is True

    def test_true_when_required_env_is_set(self, tmp_path: Path) -> None:
        rule = _make_rule(
            tmp_path,
            "rule.md",
            "---\nload_when: env:MY_FLAG\n---\n\n# Rule\n",
        )
        with patch.dict("os.environ", {"MY_FLAG": "1"}):
            assert _passes_gate(rule) is True

    def test_false_when_required_env_is_unset(self, tmp_path: Path) -> None:
        rule = _make_rule(
            tmp_path,
            "rule.md",
            "---\nload_when: env:MY_FLAG\n---\n\n# Rule\n",
        )
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.object(Path, "home", return_value=tmp_path),
        ):
            assert _passes_gate(rule) is False

    def test_deferred_load_when_passes(self, tmp_path: Path) -> None:
        rule = _make_rule(tmp_path, "rule.md", "---\nload_when: env:MY_FLAG\n---\n")
        with patch.dict("os.environ", {}, clear=True):
            assert _passes_gate(rule, deferred=True) is True

    @pytest.mark.parametrize(
        ("key", "roles"),
        [
            ("roles: worker", {"worker"}),
            ("load_when: custom-kind", {"when:custom-kind"}),
        ],
    )
    def test_deprecated_gate_is_decided_at_install(
        self, tmp_path: Path, key: str, roles: set[str]
    ) -> None:
        content = f"---\n{key}\nrequires_command: sometool\n---\n"
        rule = _make_rule(tmp_path, "rule.md", content)
        with patch("llm_prompts.install.shutil.which", return_value=None):
            assert _passes_gate(rule, deferred=True) is False
        assert _parse_roles(content, "rule.md") == frozenset(roles)

    def test_blank_deprecated_gate_passes(self, tmp_path: Path) -> None:
        content = "---\nrequires_env:\n---\n"
        assert _passes_gate(_make_rule(tmp_path, "rule.md", content)) is True
        assert _parse_roles(content, "rule.md") == frozenset({"core"})

    def test_unknown_load_when_kind_passes(self, tmp_path: Path) -> None:
        rule = _make_rule(tmp_path, "rule.md", "---\nload_when: custom-kind\n---\n")
        assert _passes_gate(rule) is True

    def test_true_when_required_command_present(self, tmp_path: Path) -> None:
        rule = _make_rule(
            tmp_path,
            "rule.md",
            "---\nload_when: tool:mytool\n---\n\n# Rule\n",
        )
        with patch("llm_prompts.install.shutil.which", return_value="/usr/bin/mytool"):
            assert _passes_gate(rule) is True

    def test_false_when_required_command_absent(self, tmp_path: Path) -> None:
        rule = _make_rule(
            tmp_path,
            "rule.md",
            "---\nload_when: tool:mytool\n---\n\n# Rule\n",
        )
        with patch("llm_prompts.install.shutil.which", return_value=None):
            assert _passes_gate(rule) is False

    def test_true_when_source_is_unreadable(self, tmp_path: Path) -> None:
        assert _passes_gate(tmp_path / "missing.md") is True


class TestCollectContentSrcsEnvGate:
    def test_gated_file_excluded_when_env_unset(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        _make_rule(shared, "coding.md", "# coding\n")
        _make_rule(
            shared,
            "agent-teams.md",
            "---\nload_when: env:MY_FLAG\n---\n\n# Agent teams\n",
        )
        agent = _Agent(
            name="claude-code",
            root_dir=root,
            dirs={"claude-code": {"rules": tmp_path / "dest"}},
        )

        with (
            patch.dict("os.environ", {}, clear=True),
            patch("llm_prompts.install.Path.home", return_value=tmp_path / "home"),
        ):
            collected = _collect_content_srcs(
                agent=agent,
                subdir="rules",
                shared_src=shared,
                overlay_srcs=[],
                overlay_agent_srcs=[],
            )

        names = [name for name, _, _ in collected]
        assert names == ["coding.md"]

    def test_gated_file_included_when_env_set(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        _make_rule(shared, "coding.md", "# coding\n")
        _make_rule(
            shared,
            "agent-teams.md",
            "---\nload_when: env:MY_FLAG\n---\n\n# Agent teams\n",
        )
        agent = _Agent(
            name="claude-code",
            root_dir=root,
            dirs={"claude-code": {"rules": tmp_path / "dest"}},
        )

        with patch.dict("os.environ", {"MY_FLAG": "1"}):
            collected = _collect_content_srcs(
                agent=agent,
                subdir="rules",
                shared_src=shared,
                overlay_srcs=[],
                overlay_agent_srcs=[],
            )

        names = [name for name, _, _ in collected]
        assert names == ["agent-teams.md", "coding.md"]

    def test_exclude_targets_skips_named_agent_only(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        _make_rule(shared, "coding.md", "# coding\n")
        _make_rule(shared, "claude-only.md", "---\nexclude_targets: pi\n---\n\n# C\n")

        def collected_names(agent_name: str) -> list[str]:
            agent = _Agent(
                name=agent_name,
                root_dir=root,
                dirs={agent_name: {"rules": tmp_path / "dest"}},
            )
            collected = _collect_content_srcs(agent, "rules", shared, [], [])
            return [name for name, _, _ in collected]

        assert collected_names("pi") == ["coding.md"]
        assert collected_names("claude-code") == ["claude-only.md", "coding.md"]

    def test_targets_installs_to_listed_agents_only(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        _make_rule(shared, "coding.md", "# coding\n")
        _make_rule(shared, "cc-only.md", "---\ntargets: claude-code\n---\n\n# C\n")

        def collected_names(agent_name: str) -> list[str]:
            agent = _Agent(
                name=agent_name,
                root_dir=root,
                dirs={agent_name: {"rules": tmp_path / "dest"}},
            )
            collected = _collect_content_srcs(agent, "rules", shared, [], [])
            return [name for name, _, _ in collected]

        assert collected_names("pi") == ["coding.md"]
        assert collected_names("claude-code") == ["cc-only.md", "coding.md"]


class TestSourceFile:
    def _install(self, tmp_path: Path) -> Path:
        shared = tmp_path / "prompts" / "shared" / "rules"
        _make_rule(shared, "r.md", f"---\nsource_file: {tmp_path}/ext/*.md\n---\n\nx\n")
        _make_rule(tmp_path / "prompts" / "claude-code", "vars.json", "{}")
        dest = tmp_path / "dest"
        dirs = {"claude-code": {"rules": dest}}
        agent = _Agent(name="claude-code", root_dir=tmp_path / "prompts", dirs=dirs)
        _install_content(agent, "rules", shared, [], [])
        return dest / "r.md"

    def test_newest_matching_file_becomes_body(self, tmp_path: Path) -> None:
        _make_rule(tmp_path / "ext", "a.md", "old")
        os.utime(tmp_path / "ext" / "a.md", (1, 1))
        _make_rule(tmp_path / "ext", "b.md", "new")
        assert self._install(tmp_path).read_text(encoding="utf-8") == "new\n"

    def test_no_match_skips_rule(self, tmp_path: Path) -> None:
        assert not self._install(tmp_path).exists()


class TestTargetsAgent:
    def test_every_agent_when_keys_absent(self, tmp_path: Path) -> None:
        rule = _make_rule(tmp_path, "rule.md", "---\nname: x\n---\n\n# Rule\n")
        assert _targets_agent(rule, "codex")

    def test_exclude_targets_comma_separated_strips_whitespace(
        self, tmp_path: Path
    ) -> None:
        rule = _make_rule(
            tmp_path, "rule.md", "---\nexclude_targets: codex, cline\n---\n"
        )
        assert not _targets_agent(rule, "codex")
        assert not _targets_agent(rule, "cline")
        assert _targets_agent(rule, "pi")

    def test_every_agent_when_source_is_unreadable(self, tmp_path: Path) -> None:
        assert _targets_agent(tmp_path / "missing.md", "codex")

    def test_targets_lists_the_only_agents(self, tmp_path: Path) -> None:
        rule = _make_rule(
            tmp_path,
            "rule.md",
            "---\ntargets: claude-code, pi\nexclude_targets: pi\n---\n",
        )
        assert _targets_agent(rule, "claude-code")
        assert not _targets_agent(rule, "pi")
        assert not _targets_agent(rule, "codex")


class TestInstallSkillsGating:
    def _make_skill(self, skills_src: Path, name: str, skill_md: str) -> None:
        skill_dir = skills_src / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")

    def test_load_when_tool_unsatisfied_skill_not_materialized(
        self, tmp_path: Path
    ) -> None:
        skills_src = tmp_path / "skills_src"
        self._make_skill(skills_src, "plain", "# Plain\n")
        self._make_skill(skills_src, "gated", "---\nload_when: tool:sometool\n---\n")
        agents_dir = tmp_path / "agents"
        vars_path = tmp_path / "vars.json"

        with patch("llm_prompts.install.shutil.which", return_value=None):
            managed = _install_skills(
                [skills_src], agents_dir, "claude-code", vars_path
            )

        plain = agents_dir / "skills" / "plain"
        assert plain.is_dir() and not plain.is_symlink()
        assert (agents_dir / "skills" / "gated").exists() is False
        assert "plain" in managed
        assert "gated" not in managed

    def test_exclude_targets_skips_named_agent_only(self, tmp_path: Path) -> None:
        skills_src = tmp_path / "skills_src"
        self._make_skill(
            skills_src,
            "ask-codex",
            "---\nload_when: tool:sometool\nexclude_targets: codex\n---\n",
        )
        vars_path = tmp_path / "vars.json"

        codex_agents = tmp_path / "codex_agents"
        with patch(
            "llm_prompts.install.shutil.which", return_value="/usr/bin/sometool"
        ):
            codex_managed = _install_skills(
                [skills_src], codex_agents, "codex", vars_path
            )

        assert (codex_agents / "skills" / "ask-codex").exists() is False
        assert "ask-codex" not in codex_managed

        cc_agents = tmp_path / "cc_agents"
        with patch(
            "llm_prompts.install.shutil.which", return_value="/usr/bin/sometool"
        ):
            cc_managed = _install_skills(
                [skills_src], cc_agents, "claude-code", vars_path
            )

        ask_codex = cc_agents / "skills" / "ask-codex"
        assert ask_codex.is_dir() and not ask_codex.is_symlink()
        assert "ask-codex" in cc_managed
        assert "load_when" not in (ask_codex / "SKILL.md").read_text()

    @pytest.mark.parametrize(
        ("target", "installed"), [("pi", True), ("claude-code", False)]
    )
    def test_ask_codex_needs_codex_on_path_except_on_pi(
        self, tmp_path: Path, target: str, installed: bool
    ) -> None:
        skills_src = tmp_path / "skills_src"
        shutil.copytree(
            Path(str(importlib.resources.files("llm_prompts")))
            / "prompts/shared/skills/ask-codex",
            skills_src / "ask-codex",
        )

        with patch("llm_prompts.install.shutil.which", return_value=None):
            managed = _install_skills(
                [skills_src], tmp_path / "agents", target, tmp_path / "vars.json"
            )

        assert ("ask-codex" in managed) is installed

    def test_overlay_skill_overrides_base_on_name_collision(
        self, tmp_path: Path
    ) -> None:
        base_dir = tmp_path / "base"
        self._make_skill(base_dir, "shared-only", "# Shared\nBASE\n")
        self._make_skill(base_dir, "collide", "# Collide\nBASE-COLLIDE\n")
        overlay_dir = tmp_path / "overlay"
        self._make_skill(overlay_dir, "collide", "# Collide\nOVERLAY-COLLIDE\n")
        self._make_skill(overlay_dir, "overlay-only", "# Overlay\nOVL\n")
        agents_dir = tmp_path / "agents"
        vars_path = tmp_path / "vars.json"

        managed = _install_skills(
            [overlay_dir, base_dir], agents_dir, "claude-code", vars_path
        )

        collide = agents_dir / "skills" / "collide"
        assert collide.is_dir() and not collide.is_symlink()
        assert "OVERLAY-COLLIDE" in (collide / "SKILL.md").read_text(encoding="utf-8")
        assert managed == {"shared-only", "collide", "overlay-only"}

    def test_overlay_files_are_added_into_the_core_skill_dir(
        self, tmp_path: Path
    ) -> None:
        layers = {
            "base": {"a.txt": "base", "ref/one.md": "1", "ref/x": "b"},
            "overlay": {"a.txt": "overlay", "ref/two.md": "2", "ref/x": "o"},
        }
        for layer, files in layers.items():
            for relative, text in files.items():
                (tmp_path / layer / "s" / relative).parent.mkdir(
                    parents=True, exist_ok=True
                )
                (tmp_path / layer / "s" / relative).write_text(text, encoding="utf-8")
        self._make_skill(tmp_path / "base", "s", "# S\nBASE\n")

        _install_skills(
            [tmp_path / "overlay", tmp_path / "base"],
            tmp_path / "agents",
            "claude-code",
            tmp_path / "vars.json",
        )

        skill = tmp_path / "agents" / "skills" / "s"
        assert "BASE" in (skill / "SKILL.md").read_text(encoding="utf-8")
        assert {
            path.relative_to(skill).as_posix(): path.read_text(encoding="utf-8")
            for path in skill.rglob("*")
            if path.is_file() and path.name not in {"SKILL.md", ".llm-prompts"}
        } == {"a.txt": "overlay", "ref/one.md": "1", "ref/two.md": "2", "ref/x": "o"}


class TestLiveHandoffInstall:
    SKILLS = prompts_dir("llm_prompts") / "shared" / "skills"
    LIVE_POINTER = "/skills/handoff/live.md"

    def _install(self, tmp_path: Path, agent: str) -> Path:
        _install_skills(
            [self.SKILLS],
            tmp_path / "agents",
            agent,
            prompts_dir("llm_prompts") / agent / "vars.json",
        )
        return tmp_path / "agents" / "skills" / "handoff"

    @pytest.mark.parametrize("agent", ["claude-code", "pi"])
    def test_with_herdr_on_path_the_skill_sends_the_handoff_live(
        self, tmp_path: Path, herdr_stub: Path, agent: str
    ) -> None:
        installed = self._install(tmp_path, agent)

        assert self.LIVE_POINTER in (installed / "SKILL.md").read_text(encoding="utf-8")
        assert "HANDOFF-ACK" in (installed / "live.md").read_text(encoding="utf-8")

    @pytest.mark.parametrize(
        ("agent", "new_session_only"), [("claude-code", False), ("pi", True)]
    )
    def test_only_pi_limits_live_handoff_to_new_sessions(
        self, tmp_path: Path, herdr_stub: Path, agent: str, new_session_only: bool
    ) -> None:
        text = (self._install(tmp_path, agent) / "SKILL.md").read_text(encoding="utf-8")

        assert ("when starting a new session," in text) is new_session_only

    @pytest.mark.parametrize(
        ("agent", "names_compact_now"), [("claude-code", False), ("pi", True)]
    )
    def test_only_pi_names_the_compact_now_tool(
        self, tmp_path: Path, herdr_stub: Path, agent: str, names_compact_now: bool
    ) -> None:
        text = (self._install(tmp_path, agent) / "SKILL.md").read_text(encoding="utf-8")

        assert ("compact_now" in text) is names_compact_now

    def test_pi_writes_handoff_md_outside_herdr(
        self, tmp_path: Path, herdr_stub: Path
    ) -> None:
        text = (self._install(tmp_path, "pi") / "SKILL.md").read_text(encoding="utf-8")

        assert "Only for a disk handoff or outside Herdr, write" in text

    @pytest.mark.parametrize(
        ("agent", "uses_send_message"), [("claude-code", True), ("pi", False)]
    )
    def test_only_claude_code_sends_the_handoff_with_send_message(
        self, tmp_path: Path, herdr_stub: Path, agent: str, uses_send_message: bool
    ) -> None:
        text = (self._install(tmp_path, agent) / "live.md").read_text(encoding="utf-8")

        assert ("`SendMessage`" in text) is uses_send_message
        assert text.endswith("\n")

    @pytest.mark.parametrize("agent", ["claude-code", "pi"])
    def test_without_herdr_the_skill_has_no_live_pointer(
        self, tmp_path: Path, agent: str
    ) -> None:
        installed = self._install(tmp_path, agent)

        assert self.LIVE_POINTER not in (installed / "SKILL.md").read_text(
            encoding="utf-8"
        )

    def test_installing_only_looks_for_herdr_without_running_it(
        self, tmp_path: Path, herdr_stub: Path
    ) -> None:
        self._install(tmp_path, "pi")

        assert not herdr_stub.exists()


class TestInstallPluginSkills:
    def _make_skill(self, parent: Path, name: str, skill_md: str) -> Path:
        skill_dir = parent / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
        return skill_dir

    def test_plugin_skill_installed_as_symlink(self, tmp_path: Path) -> None:
        src = self._make_skill(tmp_path / "checkout", "tdd", "# TDD\n")
        agents_dir = tmp_path / "agents"

        managed = _install_plugin_skills(
            [("tdd", src, {})], agents_dir, "claude-code", set()
        )

        dest = agents_dir / "skills" / "tdd"
        assert dest.is_symlink()
        assert dest.resolve() == src.resolve()
        assert "tdd" in managed

    def test_collision_with_managed_skill_is_skipped(self, tmp_path: Path) -> None:
        src = self._make_skill(tmp_path / "checkout", "tdd", "# PLUGIN\n")
        agents_dir = tmp_path / "agents"
        existing = agents_dir / "skills" / "tdd"
        existing.mkdir(parents=True)
        (existing / "SKILL.md").write_text("# BUILTIN\n", encoding="utf-8")

        managed = _install_plugin_skills(
            [("tdd", src, {})], agents_dir, "claude-code", {"tdd"}
        )

        assert existing.is_symlink() is False
        assert (existing / "SKILL.md").read_text(encoding="utf-8") == "# BUILTIN\n"
        assert "tdd" not in managed

    def test_load_when_gate_skips_skill(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "checkout", "gated", "---\nload_when: tool:sometool\n---\n"
        )
        agents_dir = tmp_path / "agents"

        with patch("llm_prompts.install.shutil.which", return_value=None):
            managed = _install_plugin_skills(
                [("gated", src, {})], agents_dir, "claude-code", set()
            )

        assert (agents_dir / "skills" / "gated").exists() is False
        assert "gated" not in managed

    @pytest.mark.parametrize(
        "gate", ["load_when: tool:sometool", "requires_command: sometool"]
    )
    def test_target_load_when_overrides_load_when(
        self, tmp_path: Path, gate: str
    ) -> None:
        src = self._make_skill(
            tmp_path / "checkout", "gated", f"---\n{gate}\npi_load_when: []\n---\n"
        )

        with patch("llm_prompts.install.shutil.which", return_value=None):
            installed = {
                agent: _install_plugin_skills(
                    [("gated", src, {})], tmp_path / agent, agent, set()
                )
                for agent in ("pi", "claude-code")
            }

        assert installed == {"pi": {"gated"}, "claude-code": set()}

    def test_invalid_condition_skips_skill(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        src = self._make_skill(
            tmp_path / "checkout", "old", "---\nrequires_absent_command: x\n---\n"
        )
        agents_dir = tmp_path / "agents"

        managed = _install_plugin_skills(
            [("old", src, {})], agents_dir, "claude-code", set()
        )

        assert "old" not in managed
        assert (
            "requires_absent_command is no longer supported" in capsys.readouterr().err
        )

    def test_duplicate_plugin_name_first_wins(self, tmp_path: Path) -> None:
        first = self._make_skill(tmp_path / "a", "dup", "# FIRST\n")
        second = self._make_skill(tmp_path / "b", "dup", "# SECOND\n")
        agents_dir = tmp_path / "agents"

        managed = _install_plugin_skills(
            [("dup", first, {}), ("dup", second, {})],
            agents_dir,
            "claude-code",
            set(),
        )

        dest = agents_dir / "skills" / "dup"
        assert dest.resolve() == first.resolve()
        assert managed == {"dup"}

    def test_override_materializes_directory_no_override_stays_symlink(
        self, tmp_path: Path
    ) -> None:
        src_a = self._make_skill(tmp_path / "checkout", "skill-a", "# a\n")
        src_b = self._make_skill(tmp_path / "checkout", "skill-b", "# b\n")
        agents_dir = tmp_path / "agents"

        managed = _install_plugin_skills(
            [
                ("skill-a", src_a, {"disable-model-invocation": "false"}),
                ("skill-b", src_b, {}),
            ],
            agents_dir,
            "claude-code",
            set(),
        )

        dest_a = agents_dir / "skills" / "skill-a"
        dest_b = agents_dir / "skills" / "skill-b"
        assert dest_a.is_dir() and not dest_a.is_symlink()
        assert dest_b.is_symlink()
        assert managed == {"skill-a", "skill-b"}


class TestMaterializeOverrideSkill:
    def _make_skill(
        self, parent: Path, name: str, skill_md: str, *extra_files: str
    ) -> Path:
        skill_dir = parent / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
        for extra in extra_files:
            (skill_dir / extra).write_text("extra", encoding="utf-8")
        return skill_dir

    def test_override_materializes_real_directory_with_patched_skill_md(
        self, tmp_path: Path
    ) -> None:
        src = self._make_skill(
            tmp_path / "checkout",
            "adhd",
            "---\ndisable-model-invocation: true\n---\n\nBody.\n",
        )
        dest = tmp_path / "dest" / "adhd"
        managed: set[str] = set()

        _materialize_override_skill(
            src, dest, {"disable-model-invocation": "false"}, managed
        )

        assert dest.is_dir() and not dest.is_symlink()
        content = (dest / "SKILL.md").read_text(encoding="utf-8")
        assert "disable-model-invocation: false" in content
        assert "adhd" in managed

    def test_sibling_files_symlinked_and_stay_live(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "checkout", "adhd", "# adhd\n", "reference.md"
        )
        dest = tmp_path / "dest" / "adhd"

        _materialize_override_skill(src, dest, {"name": "adhd"}, set())

        sibling = dest / "reference.md"
        assert sibling.is_symlink()
        (src / "reference.md").write_text("changed", encoding="utf-8")
        assert sibling.read_text(encoding="utf-8") == "changed"

    def test_bytecode_cache_is_not_linked(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "checkout", "adhd", "# adhd\n", "reference.md"
        )
        (src / "__pycache__").mkdir()
        (src / "__pycache__" / "tool.cpython-312.pyc").write_bytes(b"")
        (src / "tool.pyc").write_bytes(b"")
        dest = tmp_path / "dest" / "adhd"

        _materialize_override_skill(src, dest, {"name": "adhd"}, set())

        assert sorted(os.listdir(dest)) == [".llm-prompts", "SKILL.md", "reference.md"]

    def test_sibling_removed_upstream_is_pruned(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "checkout", "adhd", "# adhd\n", "reference.md"
        )
        dest = tmp_path / "dest" / "adhd"
        _materialize_override_skill(src, dest, {"name": "adhd"}, set())
        assert (dest / "reference.md").exists()

        (src / "reference.md").unlink()
        _materialize_override_skill(src, dest, {"name": "adhd"}, set())

        assert not (dest / "reference.md").exists()

    def test_idempotent_second_run_rewrites_nothing(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "checkout",
            "adhd",
            "---\ndisable-model-invocation: true\n---\n\nBody.\n",
        )
        dest = tmp_path / "dest" / "adhd"
        _materialize_override_skill(
            src, dest, {"disable-model-invocation": "false"}, set()
        )
        before = (dest / "SKILL.md").stat().st_mtime_ns

        _materialize_override_skill(
            src, dest, {"disable-model-invocation": "false"}, set()
        )

        after = (dest / "SKILL.md").stat().st_mtime_ns
        assert before == after

    def test_prior_plain_symlink_converts_to_real_directory(
        self, tmp_path: Path
    ) -> None:
        src = self._make_skill(tmp_path / "checkout", "adhd", "# adhd\n")
        dest = tmp_path / "dest" / "adhd"
        dest.parent.mkdir(parents=True)
        dest.symlink_to(src)

        _materialize_override_skill(src, dest, {"name": "adhd"}, set())

        assert dest.is_dir() and not dest.is_symlink()

    def test_removing_overrides_converts_materialized_dir_back_to_symlink(
        self, tmp_path: Path
    ) -> None:
        src = self._make_skill(tmp_path / "checkout", "adhd", "# adhd\n")
        dest = tmp_path / "dest" / "adhd"
        _materialize_override_skill(src, dest, {"name": "adhd"}, set())
        assert dest.is_dir() and not dest.is_symlink()

        managed: set[str] = set()
        from llm_prompts.install import _install_symlink

        _install_symlink(src, dest, "plugin skill", managed)

        assert dest.is_symlink()
        assert dest.resolve() == src.resolve()


class TestMaterializeBuiltinSkill:
    def _make_skill(
        self, parent: Path, name: str, skill_md: str, *extra_files: str
    ) -> Path:
        skill_dir = parent / name
        skill_dir.mkdir(parents=True, exist_ok=True)
        (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
        for extra in extra_files:
            (skill_dir / extra).write_text("extra", encoding="utf-8")
        return skill_dir

    def _write_vars(self, tmp_path: Path, variables: dict[str, str]) -> Path:
        path = tmp_path / "vars.json"
        path.write_text(json.dumps(variables), encoding="utf-8")
        return path

    def test_skill_md_variables_substituted(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "src", "session-end", "# Session end\n\n{{TOOL_COMPLETE}}.\n"
        )
        dest = tmp_path / "dest" / "session-end"
        vars_path = self._write_vars(tmp_path, {"TOOL_COMPLETE": "mark done"})

        _materialize_builtin_skill(src, dest, vars_path, set())

        content = (dest / "SKILL.md").read_text(encoding="utf-8")
        assert "mark done." in content
        assert "{{TOOL_COMPLETE}}" not in content

    def test_unreplaced_variable_left_to_the_size_guard(self, tmp_path: Path) -> None:
        src = self._make_skill(tmp_path / "src", "leaky", "# Leaky\n\n{{MISSING}}.\n")
        dest = tmp_path / "dest" / "leaky"
        vars_path = self._write_vars(tmp_path, {})

        with patch("llm_prompts.install.log") as mock_log:
            _materialize_builtin_skill(src, dest, vars_path, set())

        assert not any("MISSING" in str(call.args) for call in mock_log.call_args_list)

    def test_frontmatter_intact_after_substitution(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "src",
            "session-end",
            "---\nname: session-end\ndescription: Wrap up.\n---\n\n{{TOOL_COMPLETE}}.\n",
        )
        dest = tmp_path / "dest" / "session-end"
        vars_path = self._write_vars(tmp_path, {"TOOL_COMPLETE": "mark done"})

        _materialize_builtin_skill(src, dest, vars_path, set())

        content = (dest / "SKILL.md").read_text(encoding="utf-8")
        assert "name: session-end" in content
        assert "description: Wrap up." in content

    def test_part_rendered_with_the_skill_variables(self, tmp_path: Path) -> None:
        src = self._make_skill(tmp_path / "src", "handoff", "# Handoff\n")
        part = src / "live.md"
        part.write_text(
            '{% if AGENT == "pi" %}pi step{% else %}other step{% endif %}\n',
            encoding="utf-8",
        )
        dest = tmp_path / "dest" / "handoff"
        dest.mkdir(parents=True)
        (dest / "live.md").symlink_to(part)
        vars_path = self._write_vars(tmp_path, {"AGENT": "pi"})

        _materialize_builtin_skill(src, dest, vars_path, set())

        assert not (dest / "live.md").is_symlink()
        assert (dest / "live.md").read_text(encoding="utf-8") == "pi step\n"
        assert "{% if" in part.read_text(encoding="utf-8")

    def test_nested_part_rendered_with_the_skill_variables(
        self, tmp_path: Path
    ) -> None:
        src = self._make_skill(tmp_path / "src", "handoff", "# Handoff\n")
        (src / "parts").mkdir()
        part = src / "parts" / "live.md"
        part.write_text('{% if AGENT == "pi" %}pi{% else %}other{% endif %}\n')
        dest = tmp_path / "dest" / "handoff"
        vars_path = self._write_vars(tmp_path, {"AGENT": "pi"})

        _materialize_builtin_skill(src, dest, vars_path, set())

        rendered = dest / "parts" / "live.md"
        assert not rendered.is_symlink()
        assert rendered.read_text(encoding="utf-8") == "pi\n"

    def test_skill_dir_variable_is_the_installed_skill_path(
        self, tmp_path: Path
    ) -> None:
        src = self._make_skill(
            tmp_path / "src", "tidy-code", 'run "{{SKILL_DIR}}/x.py"\n'
        )
        (src / "part.md").write_text("see {{SKILL_DIR}}/y.md\n", encoding="utf-8")
        dest = tmp_path / "dest" / "tidy-code"
        vars_path = self._write_vars(tmp_path, {})

        _materialize_builtin_skill(src, dest, vars_path, set())

        assert (dest / "SKILL.md").read_text(encoding="utf-8") == f'run "{dest}/x.py"\n'
        assert (dest / "part.md").read_text(encoding="utf-8") == f"see {dest}/y.md\n"

    def test_skill_dir_variable_is_absolute_for_a_relative_destination(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        src = self._make_skill(tmp_path / "src", "tidy-code", "{{SKILL_DIR}}/x.py\n")
        vars_path = self._write_vars(tmp_path, {})
        monkeypatch.chdir(tmp_path)

        _materialize_builtin_skill(src, Path("dest") / "tidy-code", vars_path, set())

        assert (tmp_path / "dest" / "tidy-code" / "SKILL.md").read_text(
            encoding="utf-8"
        ) == f"{tmp_path}/dest/tidy-code/x.py\n"

    def test_siblings_still_resolve_and_stay_live(self, tmp_path: Path) -> None:
        src = self._make_skill(
            tmp_path / "src", "tidy-code", "# Tidy code\n", "reference.txt"
        )
        dest = tmp_path / "dest" / "tidy-code"
        vars_path = self._write_vars(tmp_path, {})

        _materialize_builtin_skill(src, dest, vars_path, set())

        sibling = dest / "reference.txt"
        assert sibling.is_symlink()
        (src / "reference.txt").write_text("changed", encoding="utf-8")
        assert sibling.read_text(encoding="utf-8") == "changed"

    @pytest.mark.real_io
    def test_companion_script_still_runs(self, tmp_path: Path) -> None:
        src = self._make_skill(tmp_path / "src", "tidy-code", "# Tidy code\n")
        (src / "check.py").write_text("print('ok')\n", encoding="utf-8")
        dest = tmp_path / "dest" / "tidy-code"
        vars_path = self._write_vars(tmp_path, {})

        _materialize_builtin_skill(src, dest, vars_path, set())

        completed = subprocess.run(
            [sys.executable, str(dest / "check.py")],
            capture_output=True,
            text=True,
            check=True,
        )
        assert completed.stdout.strip() == "ok"

    def test_missing_vars_file_defaults_to_no_substitution(
        self, tmp_path: Path
    ) -> None:
        src = self._make_skill(tmp_path / "src", "session-end", "{{TOOL_COMPLETE}}.\n")
        dest = tmp_path / "dest" / "session-end"

        _materialize_builtin_skill(src, dest, tmp_path / "missing-vars.json", set())

        content = (dest / "SKILL.md").read_text(encoding="utf-8")
        assert "{{TOOL_COMPLETE}}" in content


class TestMainValidatesPlugins:
    def test_invalid_plugin_entry_exits_before_touching_disk(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch(
                "llm_prompts.tools.plugins._load_plugins",
                return_value=[{"source": "https://x.git"}],
            ),
            pytest.raises(SystemExit),
        ):
            install_main(["claude-code"])

        assert not (home / ".claude" / "skills").exists()

    def test_frontmatter_overrides_scoped_per_skill_name(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()
        checkout = tmp_path / "checkout"
        (checkout / "skills" / "skill-a").mkdir(parents=True)
        (checkout / "skills" / "skill-a" / "SKILL.md").write_text(
            "---\ndisable-model-invocation: true\n---\n\nBody.\n", encoding="utf-8"
        )
        (checkout / "skills" / "skill-b").mkdir(parents=True)
        (checkout / "skills" / "skill-b" / "SKILL.md").write_text(
            "---\ndisable-model-invocation: true\n---\n\nBody.\n", encoding="utf-8"
        )

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch(
                "llm_prompts.tools.plugins._load_plugins",
                return_value=[
                    {
                        "name": "multi",
                        "source": "https://x.git",
                        "frontmatter_overrides": {
                            "skill-a": {"disable-model-invocation": False}
                        },
                    }
                ],
            ),
            patch("llm_prompts.tools.plugins.ensure_cloned", return_value=checkout),
        ):
            install_main(["claude-code"])

        dest_a = home / ".claude" / "skills" / "skill-a"
        dest_b = home / ".claude" / "skills" / "skill-b"
        assert dest_a.is_dir() and not dest_a.is_symlink()
        content_a = (dest_a / "SKILL.md").read_text(encoding="utf-8")
        assert "disable-model-invocation: false" in content_a
        assert dest_b.is_symlink()


class TestRunningAsInstalledTool:
    @pytest.fixture(autouse=True)
    def clear_uv_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("UV_TOOL_DIR", raising=False)
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)

    def test_true_inside_uv_tools_dir(
        self, isolated_home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tool_env = isolated_home / ".local" / "share" / "uv" / "tools" / "core"
        tool_env.mkdir(parents=True)
        monkeypatch.setattr(sys, "prefix", str(tool_env))

        assert _running_as_installed_tool()

    def test_true_inside_uv_tool_dir_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tool_env = tmp_path / "custom-tools" / "core"
        tool_env.mkdir(parents=True)
        monkeypatch.setenv("UV_TOOL_DIR", str(tmp_path / "custom-tools"))
        monkeypatch.setattr(sys, "prefix", str(tool_env))

        assert _running_as_installed_tool()

    def test_false_outside_uv_tools_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkout_env = tmp_path / "checkout" / ".venv"
        checkout_env.mkdir(parents=True)
        monkeypatch.setattr(sys, "prefix", str(checkout_env))

        assert not _running_as_installed_tool()


class TestMainStaleCleanupGate:
    def _install_with_overlay_only_file(
        self, tmp_path: Path, *, trusted: bool
    ) -> tuple[Path, MagicMock]:
        from llm_prompts.render.manifest import write_manifest

        home = tmp_path / "home"
        overlay_only = home / ".claude" / "rules" / "overlay-only.md"
        overlay_only.parent.mkdir(parents=True)
        overlay_only.write_text("overlay content", encoding="utf-8")
        write_manifest("claude-code", [str(overlay_only)])
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch(
                "llm_prompts.install._running_as_installed_tool",
                return_value=trusted,
            ),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])
        return overlay_only, mock_log

    def test_untrusted_run_keeps_overlay_files_and_warns(self, tmp_path: Path) -> None:
        from llm_prompts.render.manifest import read_manifest

        overlay_only, mock_log = self._install_with_overlay_only_file(
            tmp_path, trusted=False
        )

        assert overlay_only.exists()
        assert str(overlay_only) in read_manifest()["claude-code"]["files"]
        logged_warn = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "warn"
        ]
        assert any(
            "Skipped stale-file and package cleanup" in line for line in logged_warn
        )

    def test_trusted_run_removes_stale_files(self, tmp_path: Path) -> None:
        overlay_only, _ = self._install_with_overlay_only_file(tmp_path, trusted=True)

        assert not overlay_only.exists()

    @pytest.mark.parametrize(("folder", "listed"), [("rules", False), ("agents", True)])
    def test_rule_now_joined_is_removed_without_summary(
        self, tmp_path: Path, folder: str, listed: bool
    ) -> None:
        from llm_prompts.render.manifest import write_manifest

        home = tmp_path / "home"
        legacy = home / ".claude" / folder / "synthetic-rule.md"
        legacy.parent.mkdir(parents=True)
        legacy.write_text("old rule", encoding="utf-8")
        write_manifest("claude-code", [str(legacy)])
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.install._running_as_installed_tool", return_value=True),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])

        assert not legacy.exists()
        assert listed == any(
            "Removed stale files" in call.args[1] for call in mock_log.call_args_list
        )


class TestMainChangeSummary:
    def _run(self, tmp_path: Path, agents: list[str]) -> list[tuple[str, str]]:
        home = tmp_path / "home"
        home.mkdir(exist_ok=True)
        overlay = tmp_path / "overlay"
        _make_rule(overlay / "shared" / "rules", "synthetic.md")
        skill = overlay / "shared" / "skills" / "synthetic-skill"
        _make_rule(skill, "SKILL.md", "---\nname: synthetic-skill\n---\n")
        _make_rule(skill, "reference.md")
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay],
            ),
            patch(
                "llm_prompts.size.guard._discover_overlay_paths",
                return_value=[overlay],
            ),
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
            patch("llm_prompts.install._running_as_installed_tool", return_value=True),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(agents)
        return [(call.args[0], call.args[1]) for call in mock_log.call_args_list]

    def test_groups_installed_files_across_agents(self, tmp_path: Path) -> None:
        logged = self._run(tmp_path, ["claude-code", "kiro"])

        lines = [message for level, message in logged if level == "success"]
        rules = [line for line in lines if line.startswith("Installed rules:")]
        assert len(rules) == 1
        assert "synthetic.md" in rules[0]
        assert rules[0].endswith("(2 agents)")
        assert not any(line.startswith("Installed rules/") for line in lines)

    def test_groups_skills_without_listing_their_sibling_files(
        self, tmp_path: Path
    ) -> None:
        logged = self._run(tmp_path, ["claude-code", "kiro"])

        lines = [message for level, message in logged if level == "success"]
        assert "Installed skills: synthetic-skill (2 agents)" in lines
        assert not any(line.startswith("Updated skills") for line in lines)
        assert not any("sibling" in line for line in lines)

    def test_reports_a_skill_whose_only_change_is_a_sibling_file(
        self, tmp_path: Path
    ) -> None:
        skill = tmp_path / "overlay" / "shared" / "skills" / "synthetic-skill"
        self._run(tmp_path, ["claude-code"])

        _make_rule(skill, "extra.md")
        added = self._run(tmp_path, ["claude-code"])
        (skill / "extra.md").unlink()
        removed = self._run(tmp_path, ["claude-code"])

        assert ("success", "Updated skills: synthetic-skill (claude-code)") in added
        assert ("success", "Updated skills: synthetic-skill (claude-code)") in removed

    def test_expected_state_lines_stay_out_of_the_default_output(
        self, tmp_path: Path
    ) -> None:
        unmanaged = tmp_path / "home" / ".claude" / "rules" / "mine.md"
        _make_rule(unmanaged.parent, "mine.md")

        logged = self._run(tmp_path, ["claude-code"])

        assert {level for level, _ in logged} <= {"success", "debug"}
        assert ("debug", "Non-managed file in claude-code rules: mine.md") in logged

    def test_reports_nothing_when_nothing_changed(self, tmp_path: Path) -> None:
        self._run(tmp_path, ["claude-code"])

        logged = self._run(tmp_path, ["claude-code"])

        assert [m for level, m in logged if level == "success"] == []


class TestCompanionToolOutput:
    def _install_memory(
        self,
        fake_subprocess: FakeSubprocess,
        *,
        returncode: int = 0,
        service_exists: bool = True,
        tool_output: str = "memory MCP server already configured in Pi.\n",
        tool_error: str = "",
    ) -> list[tuple[str, str]]:
        fake_subprocess.on("mcp-memory", "setup-service", stdout="service set up\n")
        fake_subprocess.on(
            "mcp-memory",
            "install",
            "pi",
            stdout=tool_output,
            stderr=tool_error,
            returncode=returncode,
        )
        with (
            patch("shutil.which", return_value="mcp-memory"),
            patch(
                "llm_prompts.install._memory_service_exists",
                return_value=service_exists,
            ),
            patch("llm_prompts.install.log") as mock_log,
        ):
            try_install_memory_pi()
        return [(call.args[0], call.args[1]) for call in mock_log.call_args_list]

    def test_output_is_shown_only_with_verbose(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        logged = self._install_memory(fake_subprocess)

        assert logged == [("debug", "memory MCP server already configured in Pi.")]

    def test_output_is_shown_as_a_warning_when_the_tool_fails(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        logged = self._install_memory(fake_subprocess, returncode=1)

        assert logged == [("warn", "memory MCP server already configured in Pi.")]

    def test_error_output_is_shown_as_a_warning_when_the_tool_succeeds(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        logged = self._install_memory(fake_subprocess, tool_error="mcp add failed\n")

        assert ("warn", "mcp add failed") in logged

    def test_a_silent_failure_is_shown_as_a_warning_with_its_return_code(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        logged = self._install_memory(fake_subprocess, returncode=3, tool_output="")

        assert logged == [("warn", "mcp-memory install pi failed with exit code 3")]

    def test_service_setup_output_is_shown_only_with_verbose(
        self, fake_subprocess: FakeSubprocess
    ) -> None:
        logged = self._install_memory(fake_subprocess, service_exists=False)

        assert ("debug", "service set up") in logged


class TestUserWideBinaries:
    def test_hooks_run_the_user_wide_binary_not_the_venv_one(
        self,
        fake_subprocess: FakeSubprocess,
        venv_and_user_bins: tuple[Path, Path],
    ) -> None:
        _, user_bin = venv_and_user_bins

        try_install_hooks_claude_code()

        assert fake_subprocess.commands == [
            [str(user_bin / "cline-hook"), "install", "claude-code"]
        ]

    def test_memory_setup_runs_the_user_wide_binary_not_the_venv_one(
        self,
        fake_subprocess: FakeSubprocess,
        venv_and_user_bins: tuple[Path, Path],
    ) -> None:
        _, user_bin = venv_and_user_bins
        binary = str(user_bin / "mcp-memory")

        with patch("llm_prompts.install._memory_service_exists", return_value=False):
            try_install_memory_claude_code()

        assert fake_subprocess.commands == [
            [binary, "install", "claude-code"],
            [binary, "setup-service"],
        ]

    def test_nothing_runs_when_only_a_venv_has_the_binary(
        self,
        fake_subprocess: FakeSubprocess,
        venv_and_user_bins: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        venv_bin, _ = venv_and_user_bins
        monkeypatch.setenv("PATH", str(venv_bin))

        try_install_hooks_claude_code()
        try_install_memory_claude_code()

        assert fake_subprocess.commands == []

    def test_user_wide_lookup_still_skips_venvs_when_cline_hooks_lacks_it(
        self,
        venv_and_user_bins: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        venv_bin, user_bin = venv_and_user_bins
        monkeypatch.setitem(sys.modules, "cline_hooks.core.user_install", None)

        assert user_binary("cline-hook") == str(user_bin / "cline-hook")

        monkeypatch.setenv("PATH", str(venv_bin))

        assert user_binary("cline-hook") is None

    def test_pi_hooks_run_the_user_wide_binary(
        self,
        fake_subprocess: FakeSubprocess,
        venv_and_user_bins: tuple[Path, Path],
    ) -> None:
        _, user_bin = venv_and_user_bins

        failed = try_install_hooks_pi()

        assert not failed
        assert fake_subprocess.commands == [
            [str(user_bin / "cline-hook"), "install", "pi"]
        ]

    def test_pi_hooks_are_skipped_when_only_a_venv_has_the_binary(
        self,
        fake_subprocess: FakeSubprocess,
        venv_and_user_bins: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        venv_bin, _ = venv_and_user_bins
        monkeypatch.setenv("PATH", str(venv_bin))

        failed = try_install_hooks_pi()

        assert not failed
        assert fake_subprocess.commands == []


class TestMainReadCache:
    def test_main_rereads_files_cached_by_an_earlier_run(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()
        source = tmp_path / "source.txt"
        source.write_text("one", encoding="utf-8")
        mtime_ns = source.stat().st_mtime_ns
        assert _read_text(source) == "one"
        source.write_text("two", encoding="utf-8")
        os.utime(source, ns=(mtime_ns, mtime_ns))
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.tools.plugins._load_plugins", return_value=[]),
        ):
            install_main(["claude-code"])

        assert _read_text(source) == "two"


@pytest.mark.real_prompts
class TestMainShippedPrompts:
    def test_size_check_passes_for_own_prompts_dir(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        home.mkdir()
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            install_main(["claude-code"])

        assert (home / ".claude" / "skills").exists()


class TestMainRunsSizeGuard:
    def test_single_violation_does_not_block_other_installs(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import CheckResult

        home = tmp_path / "home"
        home.mkdir()
        failing_result = CheckResult(
            passed=False,
            artifacts=[],
            violations=[self._violation(tmp_path / "coding.md")],
            report="Prompt-size guard failed:\n  [rule_bytes] coding.md ...",
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
        ):
            install_main(["claude-code"])

        assert (home / ".claude" / "skills").exists()

    def test_collection_violation_freezes_only_that_agent(self, tmp_path: Path) -> None:
        from llm_prompts.size.guard import CheckResult, Violation
        from llm_prompts.size.limits import COLLECTION_BYTES

        home = tmp_path / "home"
        home.mkdir()
        violation = Violation(
            metric=COLLECTION_BYTES,
            target="claude-code",
            dest_name="claude-code",
            actual=999_999,
            threshold=50_000,
            source=tmp_path / "claude-code",
        )
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=[violation], report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
        ):
            dirs = _get_dirs()
            install_main(["claude-code", "kiro"])

        assert not dirs["claude-code"]["rules"].exists()
        assert dirs["kiro"]["rules"].exists()

    def test_frozen_agent_logged_at_error_level(self, tmp_path: Path) -> None:
        from llm_prompts.size.guard import CheckResult, Violation
        from llm_prompts.size.limits import COLLECTION_BYTES

        home = tmp_path / "home"
        home.mkdir()
        violation = Violation(
            metric=COLLECTION_BYTES,
            target="claude-code",
            dest_name="claude-code",
            actual=999_999,
            threshold=50_000,
            source=tmp_path / "claude-code",
        )
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=[violation], report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])

        logged_error = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "error"
        ]
        assert any("claude-code" in line for line in logged_error)

    def test_frozen_agent_makes_result_truthy(self, tmp_path: Path) -> None:
        from llm_prompts.size.guard import CheckResult, Violation
        from llm_prompts.size.limits import COLLECTION_BYTES

        home = tmp_path / "home"
        home.mkdir()
        violation = Violation(
            metric=COLLECTION_BYTES,
            target="claude-code",
            dest_name="claude-code",
            actual=999_999,
            threshold=50_000,
            source=tmp_path / "claude-code",
        )
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=[violation], report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
        ):
            result = install_main(["claude-code"])

        assert result == "size_guard_failed"

    def test_blocking_violation_report_logged_at_error_level(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import CheckResult, format_report

        home = tmp_path / "home"
        home.mkdir()
        violation = self._violation(tmp_path / "a.md")
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=[violation], report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])

        logged_error = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "error"
        ]
        for line in format_report([violation]).splitlines():
            assert line in logged_error

    def test_skipped_skill_logs_directory_name_not_skill_md(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import CheckResult, Violation
        from llm_prompts.size.limits import SKILL_BODY_BYTES

        home = tmp_path / "home"
        home.mkdir()
        skill_src = tmp_path / "skills" / "big-skill" / "SKILL.md"
        skill_src.parent.mkdir(parents=True)
        skill_src.write_text("Body\n", encoding="utf-8")
        violation = Violation(
            metric=SKILL_BODY_BYTES,
            target="claude-code",
            dest_name="big-skill",
            actual=99_999,
            threshold=5_000,
            source=skill_src,
        )
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=[violation], report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])

        logged_error = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "error"
        ]
        assert any(
            "big-skill" in line and "SKILL.md" not in line for line in logged_error
        )

    def test_violation_for_one_target_leaves_other_targets_installed(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import CheckResult, Violation

        home = tmp_path / "home"
        home.mkdir()
        overlay_root = tmp_path / "overlay"
        rule_src = _make_rule(
            overlay_root / "shared" / "rules", "shared.md", "new content"
        )
        violation = Violation(
            metric="rule_bytes",
            target="claude-code",
            dest_name="shared.md",
            actual=99_999,
            threshold=5_000,
            source=rule_src,
        )
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=[violation], report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay_root],
            ),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
        ):
            dirs = _get_dirs()
            install_main(["claude-code", "kiro"])

        assert not (dirs["claude-code"]["rules"] / "shared.md").exists()
        assert "new content" in (dirs["kiro"]["rules"] / "shared.md").read_text(
            encoding="utf-8"
        )

    def test_skipped_prompt_logged_and_returned(self, tmp_path: Path) -> None:
        from llm_prompts.size.guard import CheckResult

        home = tmp_path / "home"
        home.mkdir()
        violation_source = tmp_path / "a.md"
        failing_result = CheckResult(
            passed=False,
            artifacts=[],
            violations=[self._violation(violation_source)],
            report="failed",
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            skipped = install_main(["claude-code"])

        assert skipped == "size_guard_failed"
        logged_error = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "error"
        ]
        assert any(violation_source.name in line for line in logged_error)

    def test_skipped_prompt_stays_carried_forward_across_repeated_runs(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.render.manifest import read_manifest, write_manifest
        from llm_prompts.size.guard import CheckResult

        home = tmp_path / "home"
        home.mkdir()
        overlay_root = tmp_path / "overlay"
        rule_src = _make_rule(
            overlay_root / "shared" / "rules", "synthetic-carry.md", "new content"
        )
        failing_result = CheckResult(
            passed=False,
            artifacts=[],
            violations=[self._violation(rule_src)],
            report="failed",
        )

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay_root],
            ),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
        ):
            dest = _get_dirs()["claude-code"]["rules"] / "synthetic-carry.md"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text("old content", encoding="utf-8")
            write_manifest("claude-code", [str(dest)])

            for _ in range(2):
                install_main(["claude-code"])
                assert dest.read_text(encoding="utf-8") == "old content"
                assert str(dest) in read_manifest()["claude-code"]["files"]

    @staticmethod
    def _violation(source: Path) -> Violation:
        return Violation(
            metric="rule_bytes",
            target="claude-code",
            dest_name=source.name,
            actual=99_999,
            threshold=5_000,
            source=source,
        )

    def _install_with_baseline(
        self, tmp_path: Path, violations: list[Violation], baseline: dict[Path, str]
    ) -> tuple[Path, MagicMock]:
        from llm_prompts.size.guard import CheckResult

        home = tmp_path / "home"
        home.mkdir()
        failing_result = CheckResult(
            passed=False, artifacts=[], violations=violations, report="failed"
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"], size_baseline=baseline)
        return home, mock_log

    def test_violation_in_updated_file_warns_and_installs(self, tmp_path: Path) -> None:
        from llm_prompts.size.guard import snapshot_sources

        src = tmp_path / "src"
        src.mkdir()
        rule_b = src / "b.md"
        rule_b.write_text("old", encoding="utf-8")
        baseline = snapshot_sources([src])
        rule_b.write_text("new and oversized", encoding="utf-8")

        home, mock_log = self._install_with_baseline(
            tmp_path, [self._violation(rule_b)], baseline
        )

        assert (home / ".claude" / "skills").exists()
        levels = {call.args[0] for call in mock_log.call_args_list}
        assert "error" not in levels
        logged_warn = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "warn"
        ]
        assert any("b.md" in line for line in logged_warn)

    def test_untouched_violation_skips_while_pulled_violation_still_installs(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import snapshot_sources

        src = tmp_path / "src"
        src.mkdir()
        rule_a = src / "a.md"
        rule_b = src / "b.md"
        rule_a.write_text("oversized all along", encoding="utf-8")
        rule_b.write_text("old", encoding="utf-8")
        baseline = snapshot_sources([src])
        rule_b.write_text("new and oversized", encoding="utf-8")

        home, mock_log = self._install_with_baseline(
            tmp_path,
            [self._violation(rule_a), self._violation(rule_b)],
            baseline,
        )

        assert (home / ".claude" / "skills").exists()
        logged_warn = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "warn"
        ]
        assert any("b.md" in line for line in logged_warn)

    def test_passing_check_logs_parked_state_matching_the_shared_helper(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import Artifact, CheckResult, parked_state_lines
        from llm_prompts.size.limits import FINALS, RULE_BYTES

        home = tmp_path / "home"
        home.mkdir()
        artifact = Artifact(
            RULE_BYTES,
            "claude-code",
            "coding.md",
            FINALS[RULE_BYTES] + 1,
            tmp_path / "coding.md",
        )
        passing_result = CheckResult(
            passed=True,
            artifacts=[artifact],
            violations=[],
            report="All prompt-size checks passed.",
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=passing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])

        # This is the parity the pre-flight and `llm-prompts check` must share:
        # both report a parked schedule through the exact same helper.
        expected_lines = parked_state_lines([artifact])
        assert expected_lines
        logged_debug = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "debug"
        ]
        for line in expected_lines:
            assert line in logged_debug

    def test_declaration_error_aborts_before_touching_disk(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import CheckResult

        home = tmp_path / "home"
        home.mkdir()
        failing_result = CheckResult(
            passed=False,
            artifacts=[],
            violations=[],
            report="Prompt-size allowance declarations invalid:\n"
            "  bad.json: unknown metric 'nope'",
            declaration_errors=["bad.json: unknown metric 'nope'"],
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=failing_result),
            patch("llm_prompts.install.log") as mock_log,
            pytest.raises(SystemExit),
        ):
            install_main(["claude-code"])

        assert not (home / ".claude" / "skills").exists()
        logged_error = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "error"
        ]
        assert any("unknown metric" in line for line in logged_error)

    def test_stale_allowance_logged_without_aborting(self, tmp_path: Path) -> None:
        from llm_prompts.size.guard import CheckResult

        home = tmp_path / "home"
        home.mkdir()
        passing_result = CheckResult(
            passed=True,
            artifacts=[],
            violations=[],
            report="All prompt-size checks passed.",
            stale=["overlay.json: allowance for 'rule_bytes.x.md' is stale"],
        )
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard.check", return_value=passing_result),
            patch("llm_prompts.install.log") as mock_log,
        ):
            install_main(["claude-code"])

        assert (home / ".claude" / "skills").exists()
        logged_warn = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "warn"
        ]
        assert any("is stale" in line for line in logged_warn)


class TestCarryForward:
    def test_kept_when_previously_installed(self, tmp_path: Path) -> None:
        dest = tmp_path / "dest.md"
        previous_manifest: dict[str, AgentManifest] = {
            "test-agent": {"files": [str(dest)]}
        }

        kept = _carry_forward("test-agent", dest, "synthetic label", previous_manifest)

        assert kept is True

    def test_kept_logs_expected_message(self) -> None:
        dest = Path("/tmp/dest.md")
        previous_manifest: dict[str, AgentManifest] = {
            "test-agent": {"files": [str(dest)]}
        }

        with patch("llm_prompts.install.log") as mock_log:
            _carry_forward("test-agent", dest, "synthetic label", previous_manifest)

        logged_warn = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "warn"
        ]
        assert any(
            "[test-agent] Kept previous synthetic label: size guard violation" in line
            for line in logged_warn
        )

    def test_not_installed_when_not_previously_installed(self, tmp_path: Path) -> None:
        dest = tmp_path / "dest.md"
        previous_manifest: dict[str, AgentManifest] = {"test-agent": {"files": []}}

        kept = _carry_forward("test-agent", dest, "synthetic label", previous_manifest)

        assert kept is False

    def test_not_installed_logs_expected_message(self) -> None:
        dest = Path("/tmp/dest.md")
        previous_manifest: dict[str, AgentManifest] = {"test-agent": {"files": []}}

        with patch("llm_prompts.install.log") as mock_log:
            _carry_forward("test-agent", dest, "synthetic label", previous_manifest)

        logged_warn = [
            call.args[1] for call in mock_log.call_args_list if call.args[0] == "warn"
        ]
        assert any(
            "[test-agent] Not installed synthetic label: size guard violation" in line
            for line in logged_warn
        )

    def test_no_filesystem_mutation(self, tmp_path: Path) -> None:
        dest = tmp_path / "dest.md"
        previous_manifest: dict[str, AgentManifest] = {
            "test-agent": {"files": [str(dest)]}
        }
        before = set(tmp_path.iterdir())

        _carry_forward("test-agent", dest, "synthetic label", previous_manifest)

        assert set(tmp_path.iterdir()) == before
        assert not dest.exists()


class TestInstallContentSkipSet:
    def test_skipped_rule_left_unchanged(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        rule_src = _make_rule(shared, "a.md", "new content")
        dest_dir = tmp_path / "dest" / "rules"
        dest_dir.mkdir(parents=True)
        dest = dest_dir / "a.md"
        dest.write_text("old content", encoding="utf-8")
        agent = _Agent(
            name="claude-code", root_dir=root, dirs={"claude-code": {"rules": dest_dir}}
        )

        agent.install_rules(
            shared,
            [],
            [],
            skip_set=frozenset({rule_src.resolve()}),
            previous_manifest={},
        )

        assert dest.read_text(encoding="utf-8") == "old content"

    def test_skipped_workflow_left_unchanged(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "workflows"
        workflow_src = _make_rule(shared, "a.md", "new content")
        dest_dir = tmp_path / "dest" / "workflows"
        dest_dir.mkdir(parents=True)
        dest = dest_dir / "a.md"
        dest.write_text("old content", encoding="utf-8")
        agent = _Agent(
            name="claude-code",
            root_dir=root,
            dirs={"claude-code": {"workflows": dest_dir}},
        )

        _install_content(
            agent,
            "workflows",
            shared,
            [],
            [],
            skip_set=frozenset({workflow_src.resolve()}),
            previous_manifest={},
        )

        assert dest.read_text(encoding="utf-8") == "old content"

    def test_skipped_agent_specific_source_left_as_is(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        shared.mkdir(parents=True)
        specific_src = _make_rule(
            root / "claude-code" / "rules", "specific.md", "new specific"
        )
        dest_dir = tmp_path / "dest" / "rules"
        dest_dir.mkdir(parents=True)
        dest = dest_dir / "specific.md"
        dest.write_text("old specific", encoding="utf-8")
        agent = _Agent(
            name="claude-code", root_dir=root, dirs={"claude-code": {"rules": dest_dir}}
        )

        _install_content(
            agent,
            "rules",
            shared,
            [],
            [],
            skip_set=frozenset({specific_src.resolve()}),
            previous_manifest={},
        )

        assert dest.read_text(encoding="utf-8") == "old specific"

    def test_kept_prompt_is_carried_into_managed_set_and_survives_cleanup(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        rule_src = _make_rule(shared, "a.md", "new content")
        dest_dir = tmp_path / "dest" / "rules"
        dest_dir.mkdir(parents=True)
        dest = dest_dir / "a.md"
        dest.write_text("old content", encoding="utf-8")
        agent = _Agent(
            name="claude-code", root_dir=root, dirs={"claude-code": {"rules": dest_dir}}
        )
        previous_manifest: dict[str, AgentManifest] = {
            "claude-code": {"files": [str(dest)]}
        }

        managed = agent.install_rules(
            shared,
            [],
            [],
            skip_set=frozenset({rule_src.resolve()}),
            previous_manifest=previous_manifest,
        )

        assert "a.md" in managed

        _cleanup_stale(
            "claude-code",
            [str(dest_dir / name) for name in managed],
            previous_manifest,
        )
        assert dest.exists()

    def test_skipped_prompt_never_installed_stays_uninstalled(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        rule_src = _make_rule(shared, "a.md", "new content")
        dest_dir = tmp_path / "dest" / "rules"
        agent = _Agent(
            name="claude-code", root_dir=root, dirs={"claude-code": {"rules": dest_dir}}
        )

        managed = agent.install_rules(
            shared,
            [],
            [],
            skip_set=frozenset({rule_src.resolve()}),
            previous_manifest={"claude-code": {"files": []}},
        )

        assert "a.md" not in managed
        assert not (dest_dir / "a.md").exists()

    def test_non_skipped_prompt_installs_current_version(self, tmp_path: Path) -> None:
        root = tmp_path / "prompts"
        shared = root / "shared" / "rules"
        _make_rule(shared, "a.md", "current content")
        dest_dir = tmp_path / "dest" / "rules"
        agent = _Agent(
            name="claude-code", root_dir=root, dirs={"claude-code": {"rules": dest_dir}}
        )
        agent.vars_path().parent.mkdir(parents=True)
        agent.vars_path().write_text("{}", encoding="utf-8")

        managed = agent.install_rules(
            shared, [], [], skip_set=frozenset(), previous_manifest={}
        )

        assert "a.md" in managed
        assert "current content" in (dest_dir / "a.md").read_text(encoding="utf-8")


class TestInstallSkillsSkipSet:
    def test_skipped_skill_folder_left_unchanged(self, tmp_path: Path) -> None:
        skills_src = tmp_path / "skills_src"
        skill_dir = skills_src / "my-skill"
        skill_dir.mkdir(parents=True)
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text("# New\n", encoding="utf-8")
        agents_dir = tmp_path / "agents"
        installed_skill_dir = agents_dir / "skills" / "my-skill"
        installed_skill_dir.mkdir(parents=True)
        (installed_skill_dir / "SKILL.md").write_text("# Old\n", encoding="utf-8")
        vars_path = tmp_path / "vars.json"

        managed = _install_skills(
            [skills_src],
            agents_dir,
            "test-agent",
            vars_path,
            skip_set=frozenset({skill_md.resolve()}),
            previous_manifest={"test-agent": {"files": [str(installed_skill_dir)]}},
        )

        assert (installed_skill_dir / "SKILL.md").read_text(
            encoding="utf-8"
        ) == "# Old\n"
        assert "my-skill" in managed

    def test_skill_with_a_skipped_part_left_unchanged(self, tmp_path: Path) -> None:
        skill_dir = tmp_path / "skills_src" / "my-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("# New\n", encoding="utf-8")
        part = skill_dir / "part.md"
        part.write_text("oversized\n", encoding="utf-8")
        agents_dir = tmp_path / "agents"
        installed_skill_dir = agents_dir / "skills" / "my-skill"
        installed_skill_dir.mkdir(parents=True)
        (installed_skill_dir / "SKILL.md").write_text("# Old\n", encoding="utf-8")

        _install_skills(
            [skill_dir.parent],
            agents_dir,
            "test-agent",
            tmp_path / "vars.json",
            skip_set=frozenset({part.resolve()}),
            previous_manifest={"test-agent": {"files": [str(installed_skill_dir)]}},
        )

        assert (installed_skill_dir / "SKILL.md").read_text(
            encoding="utf-8"
        ) == "# Old\n"
        assert not (installed_skill_dir / "part.md").exists()

    def test_skipped_part_shadowed_by_overlay_does_not_block_install(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "base" / "my-skill"
        overlay = tmp_path / "overlay" / "my-skill"
        base.mkdir(parents=True)
        overlay.mkdir(parents=True)
        (base / "SKILL.md").write_text("# New\n", encoding="utf-8")
        shadowed = base / "part.md"
        shadowed.write_text("oversized\n", encoding="utf-8")
        (overlay / "part.md").write_text("small\n", encoding="utf-8")
        agents_dir = tmp_path / "agents"
        installed_skill_dir = agents_dir / "skills" / "my-skill"
        installed_skill_dir.mkdir(parents=True)
        (installed_skill_dir / "SKILL.md").write_text("# Old\n", encoding="utf-8")

        _install_skills(
            [overlay.parent, base.parent],
            agents_dir,
            "test-agent",
            tmp_path / "vars.json",
            skip_set=frozenset({shadowed.resolve()}),
            previous_manifest={"test-agent": {"files": [str(installed_skill_dir)]}},
        )

        assert (installed_skill_dir / "SKILL.md").read_text(
            encoding="utf-8"
        ) == "# New\n"
        assert (installed_skill_dir / "part.md").read_text(
            encoding="utf-8"
        ) == "small\n"


class TestInstallAgentsSkipSet:
    def test_skipped_agent_all_variants_left_unchanged(self, tmp_path: Path) -> None:
        agents_src = tmp_path / "agents_src"
        agents_src.mkdir(parents=True)
        agent_src = agents_src / "reasoner.md"
        agent_src.write_text(
            "---\ngenerate_variants: sonnet-high,sonnet-medium\n---\n\nNew body\n",
            encoding="utf-8",
        )
        agents_dir = tmp_path / "agents"
        agents_dir.mkdir(parents=True)
        variant_high = agents_dir / "reasoner-sonnet-high.md"
        variant_medium = agents_dir / "reasoner-sonnet-medium.md"
        variant_high.write_text("OLD VARIANT high", encoding="utf-8")
        variant_medium.write_text("OLD VARIANT medium", encoding="utf-8")
        previous_manifest: dict[str, AgentManifest] = {
            "claude-code": {"files": [str(variant_high), str(variant_medium)]}
        }

        managed = _install_agents(
            [agents_src],
            agents_dir,
            skip_set=frozenset({agent_src.resolve()}),
            previous_manifest=previous_manifest,
        )

        assert variant_high.read_text(encoding="utf-8") == "OLD VARIANT high"
        assert variant_medium.read_text(encoding="utf-8") == "OLD VARIANT medium"
        assert "reasoner-sonnet-high.md" in managed
        assert "reasoner-sonnet-medium.md" in managed


_NON_GATING_FRONTMATTER = (
    "---\n"
    "description: Automate a new task\n"
    "author: someone\n"
    "version: 1.0.0\n"
    'category: "Cline Core"\n'
    "tags: automation, task\n"
    "globs: **/*.md\n"
    "---\n"
    "\n"
    "# Body\n"
)


class TestSplitFrontmatter:
    def test_returns_none_when_no_frontmatter_block(self) -> None:
        assert split_frontmatter("# Body\n\nsome text\n") is None

    def test_splits_lines_and_body(self) -> None:
        content = "---\nname: foo\ndescription: A thing\n---\n\n# Body\n"
        result = split_frontmatter(content)
        assert result == (["name: foo", "description: A thing"], "\n# Body\n")


class TestStripGatingKeys:
    def test_only_gating_keys_removes_block(self) -> None:
        content = "---\nload_when: env:MY_FLAG\n---\n\n# Body\n"
        assert strip_gating_keys(content, _GATING_FRONTMATTER_KEYS) == "\n# Body\n"

    def test_only_non_gating_keys_unchanged(self) -> None:
        assert (
            strip_gating_keys(_NON_GATING_FRONTMATTER, _GATING_FRONTMATTER_KEYS)
            == _NON_GATING_FRONTMATTER
        )

    def test_mixed_keys_keeps_only_non_gating(self) -> None:
        content = (
            "---\n"
            "load_when: env:MY_FLAG\n"
            "description: A thing\n"
            "roles: lead\n"
            'category: "Cline Core"\n'
            "exclude_targets: codex\n"
            "---\n"
            "\n"
            "# Body\n"
        )
        expected = '---\ndescription: A thing\ncategory: "Cline Core"\n---\n\n# Body\n'
        assert strip_gating_keys(content, _GATING_FRONTMATTER_KEYS) == expected

    def test_no_frontmatter_unchanged(self) -> None:
        content = "# Body\n\nsome text\n"
        assert strip_gating_keys(content, _GATING_FRONTMATTER_KEYS) == content

    def test_idempotent(self) -> None:
        content = "---\nload_when: env:MY_FLAG\ndescription: A thing\n---\n\n# Body\n"
        once = strip_gating_keys(content, _GATING_FRONTMATTER_KEYS)
        twice = strip_gating_keys(once, _GATING_FRONTMATTER_KEYS)
        assert once == twice


class TestInstallLinked:
    def test_only_gating_keys_stripped_from_dest(self, tmp_path: Path) -> None:
        src = _make_rule(
            tmp_path / "src", "rule.md", "---\nload_when: env:MY_FLAG\n---\n\n# Body\n"
        )
        dest = tmp_path / "dest" / "rule.md"
        _install_linked(src, dest, "rule")
        installed = dest.read_text(encoding="utf-8")
        assert not installed.startswith("---")
        assert "# Body" in installed

    def test_non_gating_frontmatter_preserved_verbatim(self, tmp_path: Path) -> None:
        src = _make_rule(tmp_path / "src", "wf.md", _NON_GATING_FRONTMATTER)
        dest = tmp_path / "dest" / "wf.md"
        _install_linked(src, dest, "wf")
        assert dest.read_text(encoding="utf-8") == _NON_GATING_FRONTMATTER

    def test_mixed_frontmatter_keeps_only_non_gating(self, tmp_path: Path) -> None:
        body = (
            "---\n"
            "load_when: env:MY_FLAG\n"
            "description: A thing\n"
            'category: "Cline Core"\n'
            "---\n"
            "\n"
            "# Body\n"
        )
        src = _make_rule(tmp_path / "src", "rule.md", body)
        dest = tmp_path / "dest" / "rule.md"
        _install_linked(src, dest, "rule")
        installed = dest.read_text(encoding="utf-8")
        assert "load_when" not in installed
        assert "description: A thing" in installed
        assert 'category: "Cline Core"' in installed

    def test_no_frontmatter_unchanged(self, tmp_path: Path) -> None:
        body = "# Body\n\nsome text\n"
        src = _make_rule(tmp_path / "src", "rule.md", body)
        dest = tmp_path / "dest" / "rule.md"
        _install_linked(src, dest, "rule")
        assert dest.read_text(encoding="utf-8") == body


class TestInstallLinkedSkipsUnchanged:
    @pytest.fixture
    def written(self) -> Iterator[MagicMock]:
        with patch("llm_prompts.install._write_text") as write:
            yield write

    def test_dest_with_the_same_content_is_not_rewritten(
        self, tmp_path: Path, written: MagicMock
    ) -> None:
        src = _make_rule(tmp_path / "src", "rule.md", "# Body\n")
        dest = _make_rule(tmp_path / "dest", "rule.md", "# Body\n")

        _install_linked(src, dest, "rule")

        written.assert_not_called()

    def test_symlink_to_the_source_is_not_replaced(
        self, tmp_path: Path, written: MagicMock
    ) -> None:
        src = _make_rule(tmp_path / "src", "rule.md", "# Body\n")
        dest = tmp_path / "dest" / "rule.md"
        dest.parent.mkdir()
        dest.symlink_to(src)

        _install_linked(src, dest, "rule")

        written.assert_not_called()
        assert dest.is_symlink()


class TestPiDefinitions:
    def test_a_source_that_fails_to_render_is_reported_not_generated(
        self, tmp_path: Path
    ) -> None:
        agents = tmp_path / "agents"
        good = _make_rule(agents, "good.md", "---\nname: good\n---\n\nBody.\n")
        bad = _make_rule(agents, "bad.md", "---\nname: bad\n---\n\n{% if %}\n")

        definitions, failed = _pi_definitions([agents], MagicMock(), MagicMock(), {})

        assert failed == [bad]
        assert [src for _, src, _ in definitions] == [good]


class TestRenderedAndLinkedContentEquivalence:
    """Guards the render-vs-linked dispatch a measurement tool must replicate exactly.

    Shared sources are rendered (variables substituted); agent-specific sources
    are only stripped of gating keys. `_rendered_content`/`_linked_content` must
    stay byte-identical to what the real install path writes to disk for both.
    """

    def test_rendered_shared_content_matches_install_output(
        self, tmp_path: Path
    ) -> None:
        src = _make_rule(
            tmp_path / "src", "rule.md", "---\ndescription: A rule.\n---\n\nBody.\n"
        )
        vars_path = tmp_path / "vars.json"
        vars_path.write_text("{}", encoding="utf-8")
        dest = tmp_path / "dest" / "rule.md"

        _install_rendered(src, dest, vars_path, "claude-code", "rule")

        assert dest.read_text(encoding="utf-8") == _rendered_content(
            src, vars_path, "claude-code"
        )

    def test_unreplaced_variable_left_to_the_size_guard(self, tmp_path: Path) -> None:
        src = _make_rule(tmp_path / "src", "rule.md", "# Rule\n\n{{MISSING}}.\n")
        vars_path = tmp_path / "vars.json"
        vars_path.write_text("{}", encoding="utf-8")

        with patch("llm_prompts.install.log") as mock_log:
            _install_rendered(
                src, tmp_path / "rule.md", vars_path, "claude-code", "rule"
            )

        assert not any("MISSING" in str(call.args) for call in mock_log.call_args_list)

    def test_failed_write_keeps_old_bytes_mode_and_leaves_no_scratch(
        self, tmp_path: Path
    ) -> None:
        src = _make_rule(
            tmp_path / "src", "rule.md", "---\ndescription: A.\n---\n\nNew.\n"
        )
        vars_path = tmp_path / "vars.json"
        vars_path.write_text("{}", encoding="utf-8")
        dest = tmp_path / "dest" / "rule.md"
        dest.parent.mkdir()
        dest.write_text("old\n", encoding="utf-8")
        dest.chmod(0o640)
        real_write_text = Path.write_text

        def write_partial_then_fail(self: Path, data: str, **kwargs: Any) -> int:
            real_write_text(self, data[:3], **kwargs)
            raise OSError("disk full")

        with patch.object(Path, "write_text", write_partial_then_fail):
            _install_rendered(src, dest, vars_path, "claude-code", "rule")

        assert dest.read_text(encoding="utf-8") == "old\n"
        assert dest.stat().st_mode & 0o777 == 0o640
        assert [p.name for p in dest.parent.iterdir()] == ["rule.md"]

    def test_linked_agent_specific_content_matches_install_output(
        self, tmp_path: Path
    ) -> None:
        src = _make_rule(
            tmp_path / "src",
            "shell.md",
            "---\nload_when: env:MY_FLAG\ndescription: Agent-specific.\n---\n\nBody.\n",
        )
        dest = tmp_path / "dest" / "shell.md"

        _install_linked(src, dest, "shell")

        assert dest.read_text(encoding="utf-8") == _linked_content(src)


class TestRenderForKiro:
    def _render(self, tmp_path: Path, template_body: str) -> str:
        template = tmp_path / "rule.md"
        template.write_text(template_body, encoding="utf-8")
        vars_file = tmp_path / "vars.json"
        vars_file.write_text("{}", encoding="utf-8")
        return render_template(str(template), str(vars_file), "kiro")

    def test_no_frontmatter_body_only(self, tmp_path: Path) -> None:
        output = self._render(tmp_path, "# Rule\n\nbody\n")
        assert "---" not in output
        assert "inclusion:" not in output
        assert output.endswith("\n")

    def test_always_inclusion(self, tmp_path: Path) -> None:
        output = self._render(tmp_path, "---\nkiro_inclusion: always\n---\n\n# Rule\n")
        assert output.startswith("---\ninclusion: always\n---")
        assert output.endswith("\n")

    def test_manual_inclusion_omits_extras(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path,
            "---\nkiro_inclusion: manual\ndescription: some text\n---\n\n# Rule\n",
        )
        assert "inclusion: manual" in output
        assert "name:" not in output
        assert "description:" not in output
        assert "fileMatchPattern:" not in output
        assert output.endswith("\n")

    def test_filematch_single_pattern(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path,
            "---\nkiro_inclusion: fileMatch\n"
            "kiro_file_match_pattern: '**/*.py'\n---\n\n# Rule\n",
        )
        assert "inclusion: fileMatch" in output
        assert "fileMatchPattern: '**/*.py'" in output
        assert "[" not in output
        assert output.endswith("\n")

    def test_filematch_multi_pattern(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path,
            "---\nkiro_inclusion: fileMatch\n"
            "kiro_file_match_pattern: '**/*.py, **/*.pyi'\n---\n\n# Rule\n",
        )
        assert "inclusion: fileMatch" in output
        assert "fileMatchPattern: ['**/*.py', '**/*.pyi']" in output
        assert output.endswith("\n")

    def test_auto_inclusion_with_name_and_description(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path,
            "---\nkiro_inclusion: auto\nname: subagents\n"
            "description: some text\n---\n\n# Rule\n",
        )
        assert "inclusion: auto" in output
        assert "name: subagents" in output
        assert "description: some text" in output
        assert output.endswith("\n")


class TestPathsScoping:
    def _render(self, tmp_path: Path, template_body: str, target: str) -> str:
        template = tmp_path / "rule.md"
        template.write_text(template_body, encoding="utf-8")
        vars_file = tmp_path / "vars.json"
        vars_file.write_text("{}", encoding="utf-8")
        return render_template(str(template), str(vars_file), target)

    def test_claude_code_emits_paths_as_yaml_list(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path, "---\npaths: '**/*.py'\n---\n\n# Rule\n", "claude-code"
        )
        assert output.startswith('---\npaths:\n  - "**/*.py"\n---')
        assert output.endswith("\n")

    def test_claude_code_emits_every_glob_in_source_order(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path, "---\npaths: '**/*.py, **/*.pyi'\n---\n\n# Rule\n", "claude-code"
        )
        assert '  - "**/*.py"' in output
        assert '  - "**/*.pyi"' in output
        assert output.index('  - "**/*.py"') < output.index('  - "**/*.pyi"')

    def test_claude_code_unscoped_rule_emits_no_frontmatter(
        self, tmp_path: Path
    ) -> None:
        output = self._render(
            tmp_path, "---\ndescription: A rule\n---\n\n# Rule\n", "claude-code"
        )
        assert "---" not in output
        assert output.endswith("\n")

    def test_kiro_paths_implies_file_match_inclusion(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path, "---\npaths: '**/*.py'\n---\n\n# Rule\n", "kiro"
        )
        assert "inclusion: fileMatch" in output
        assert "fileMatchPattern: '**/*.py'" in output
        assert output.endswith("\n")

    def test_kiro_explicit_inclusion_overrides_paths(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path,
            "---\nkiro_inclusion: manual\npaths: '**/*.py'\n---\n\n# Rule\n",
            "kiro",
        )
        assert "inclusion: manual" in output
        assert "fileMatchPattern:" not in output

    def test_kiro_multiple_paths_emit_pattern_list(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path, "---\npaths: '**/*.py, **/*.pyi'\n---\n\n# Rule\n", "kiro"
        )
        assert "fileMatchPattern: ['**/*.py', '**/*.pyi']" in output
        assert output.endswith("\n")

    def test_codex_ignores_paths(self, tmp_path: Path) -> None:
        output = self._render(
            tmp_path, "---\npaths: '**/*.py'\n---\n\n# Rule\n", "codex"
        )
        assert "---" not in output
        assert output.endswith("\n")


class TestShippedTestingRule:
    RULE = (
        Path(__file__).parent.parent / "src/llm_prompts/prompts/shared/rules/testing.md"
    )

    def _globs(self) -> list[str]:
        split = split_frontmatter(self.RULE.read_text(encoding="utf-8"))
        assert split is not None
        frontmatter = resolve_frontmatter(split[0])
        assert frontmatter is not None
        return [p.strip() for p in frontmatter["paths"].split(",") if p.strip()]

    def _render(self, tmp_path: Path, target: str) -> str:
        vars_file = tmp_path / "vars.json"
        vars_file.write_text("{}", encoding="utf-8")
        return render_template(str(self.RULE), str(vars_file), target)

    def test_claude_code_scopes_every_glob(self, tmp_path: Path) -> None:
        output = self._render(tmp_path, "claude-code")
        assert output.startswith("---\npaths:\n")
        for glob in self._globs():
            assert f'  - "{glob}"' in output

    def test_kiro_scopes_every_glob(self, tmp_path: Path) -> None:
        output = self._render(tmp_path, "kiro")
        assert "inclusion: fileMatch" in output
        for glob in self._globs():
            assert f"'{glob}'" in output


class TestShippedCodingShellRule:
    RULE = (
        Path(__file__).parent.parent
        / "src/llm_prompts/prompts/shared/rules/coding-shell.md"
    )

    @pytest.mark.parametrize(
        "code_mode", [{}, {"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE": "1"}]
    )
    @pytest.mark.parametrize("target", ["claude-code", "pi", "kiro"])
    def test_the_sleep_bullet_keeps_its_line_breaks(
        self, tmp_path: Path, target: str, code_mode: dict[str, str]
    ) -> None:
        vars_file = tmp_path / "vars.json"
        vars_file.write_text("{}", encoding="utf-8")
        with (
            patch.dict("os.environ", code_mode, clear=True),
            patch.object(Path, "home", return_value=tmp_path),
        ):
            lines = render_template(str(self.RULE), str(vars_file), target).splitlines()

        assert (
            "  Run long commands in the foreground with an explicit `timeout`." in lines
        )


class TestGetSourceForManagedFile:
    def test_resolves_managed_rule_to_its_shared_source(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        root = tmp_path / "root"
        rule_src = root / "shared" / "rules"
        rule_src.mkdir(parents=True)
        (rule_src / "foo.md").write_text("rule body", encoding="utf-8")

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.cli._get_root_dir", return_value=root),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            dest = home / ".claude" / "rules" / "foo.md"
            source = get_source_for_managed_file(str(dest))

        assert source == str(rule_src / "foo.md")

    def test_resolves_pi_rule_file_to_its_shared_source(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("PI_CODING_AGENT_DIR", raising=False)
        home = tmp_path / "home"
        root = tmp_path / "root"
        rule_src = root / "shared" / "rules"
        rule_src.mkdir(parents=True)
        (rule_src / "foo.md").write_text("rule body", encoding="utf-8")

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.cli._get_root_dir", return_value=root),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            dest = home / ".pi" / "agent" / "rules" / "foo.md"
            source = get_source_for_managed_file(str(dest))

        assert source == str(rule_src / "foo.md")

    def test_resolves_managed_skill_file_to_its_shared_source(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        root = tmp_path / "root"
        skill_src_dir = root / "shared" / "skills" / "my-skill"
        skill_src_dir.mkdir(parents=True)
        (skill_src_dir / "SKILL.md").write_text("skill body", encoding="utf-8")

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.cli._get_root_dir", return_value=root),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            dest = home / ".claude" / "skills" / "my-skill" / "SKILL.md"
            source = get_source_for_managed_file(str(dest))

        assert source == str(skill_src_dir / "SKILL.md")

    def test_returns_none_for_a_path_outside_every_managed_directory(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        root = tmp_path / "root"

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.cli._get_root_dir", return_value=root),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            dest = tmp_path / "elsewhere" / "random.md"
            source = get_source_for_managed_file(str(dest))

        assert source is None

    def test_returns_none_when_destination_dir_matches_but_file_is_untracked(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        root = tmp_path / "root"

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch("llm_prompts.cli._get_root_dir", return_value=root),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            dest = home / ".claude" / "rules" / "untracked.md"
            source = get_source_for_managed_file(str(dest))

        assert source is None


class TestSkipFailingPrompt:
    """End-to-end: a real `llm-prompts update` skips only the over-limit prompt."""

    _OVERSIZED_DESCRIPTION = "x" * (FINALS[AGENT_DESCRIPTION_CHARS] + 50)
    _SHORT_DESCRIPTION = "A short synthetic agent description."

    def _write_sources(self, overlay_root: Path, agent_description: str) -> None:
        _make_rule(overlay_root / "shared" / "rules", "synthetic-rule.md", "new rule")
        skill_src = overlay_root / "shared" / "skills" / "synthetic-skill"
        skill_src.mkdir(parents=True, exist_ok=True)
        (skill_src / "SKILL.md").write_text("# Skill\nnew skill\n", encoding="utf-8")
        agent_src = overlay_root / "claude-code" / "agents"
        agent_src.mkdir(parents=True, exist_ok=True)
        (agent_src / "synthetic-agent.md").write_text(
            f"---\ndescription: {agent_description}\n---\nAgent body.\n",
            encoding="utf-8",
        )

    def _seed_previous_install(self, home: Path) -> dict[str, Path]:
        """Write a prior install's dest files and manifest for two agents."""
        from llm_prompts.render.manifest import write_manifest

        dirs = _get_dirs()
        dest = {
            "kiro_rule": dirs["kiro"]["rules"] / "synthetic-rule.md",
            "claude_rule": dirs["claude-code"]["rules"] / "synthetic-rule.md",
            "kiro_skill": home / ".kiro" / "skills" / "synthetic-skill",
            "claude_skill": home / ".claude" / "skills" / "synthetic-skill",
            "claude_agent": dirs["claude-code"]["agents"] / "synthetic-agent.md",
        }
        for key in ("kiro_rule", "claude_rule"):
            dest[key].parent.mkdir(parents=True, exist_ok=True)
            dest[key].write_text("old rule", encoding="utf-8")
        for key in ("kiro_skill", "claude_skill"):
            dest[key].mkdir(parents=True, exist_ok=True)
            (dest[key] / "SKILL.md").write_text(
                "# Skill\nold skill\n", encoding="utf-8"
            )
        dest["claude_agent"].parent.mkdir(parents=True, exist_ok=True)
        dest["claude_agent"].write_text("old agent", encoding="utf-8")

        write_manifest("kiro", [str(dest["kiro_rule"]), str(dest["kiro_skill"])])
        write_manifest(
            "claude-code",
            [
                str(dest["claude_rule"]),
                str(dest["claude_skill"]),
                str(dest["claude_agent"]),
            ],
        )
        return dest

    def _run_update(self) -> int | str | None:
        from llm_prompts.cli import main as cli_main

        with (
            patch("sys.argv", ["llm-prompts", "update"]),
            patch("llm_prompts.cli._pull_local_sources", return_value=set()),
            patch(
                "llm_prompts.tools.setup.detect_stale_local_tools", return_value=set()
            ),
            patch("llm_prompts.tools.setup.run_setup"),
            patch("llm_prompts.cli._get_installed_dist", return_value=None),
            patch("llm_prompts.cli._flush_memory_telemetry"),
            patch("llm_prompts.cli._restart_memory_service"),
            patch("llm_prompts.cli._auto_migrate_memory_db"),
            patch("llm_prompts.tools.plugins.pull_plugin_sources"),
        ):
            return run_capturing_exit(cli_main)

    def _run_first_update(self, tmp_path: Path) -> dict[str, Any]:
        """Seed a previous install, then run `update` with the agent over-limit."""
        home = tmp_path / "home"
        home.mkdir()
        overlay_root = tmp_path / "overlay"

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay_root],
            ),
        ):
            self._write_sources(overlay_root, self._OVERSIZED_DESCRIPTION)
            dest = self._seed_previous_install(home)
            exit_code = self._run_update()

        return {
            "home": home,
            "overlay_root": overlay_root,
            "dest": dest,
            "exit_code": exit_code,
        }

    def test_over_limit_prompt_present_updates_every_other_prompt(
        self, tmp_path: Path
    ) -> None:
        state = self._run_first_update(tmp_path)
        dest = state["dest"]

        assert dest["kiro_rule"].read_text(encoding="utf-8").strip() == "new rule"
        assert (
            dest["claude_rule"].with_name("llm-prompts.md").read_text("utf-8").strip()
            == "new rule"
        )
        assert (dest["kiro_skill"] / "SKILL.md").read_text(
            encoding="utf-8"
        ) == "# Skill\nnew skill\n"
        assert (dest["claude_skill"] / "SKILL.md").read_text(
            encoding="utf-8"
        ) == "# Skill\nnew skill\n"

    def test_over_limit_prompt_stays_at_its_old_version(self, tmp_path: Path) -> None:
        state = self._run_first_update(tmp_path)
        dest = state["dest"]

        assert dest["claude_agent"].read_text(encoding="utf-8") == "old agent"
        assert state["exit_code"] == PARTIAL_UPDATE_EXIT

    def test_bringing_the_prompt_under_the_limit_updates_it_on_the_next_run(
        self, tmp_path: Path
    ) -> None:
        state = self._run_first_update(tmp_path)
        dest = state["dest"]
        overlay_root = state["overlay_root"]

        with (
            patch("llm_prompts.install.Path.home", return_value=state["home"]),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[overlay_root],
            ),
        ):
            self._write_sources(overlay_root, self._SHORT_DESCRIPTION)
            exit_code = self._run_update()

        assert exit_code in (0, None)
        assert dest["claude_agent"].read_text(encoding="utf-8") == (
            f"---\ndescription: {self._SHORT_DESCRIPTION}\n---\nAgent body.\n"
        )


class TestMainOnly:
    """`install.main(only=...)` re-renders just the prompt built from one source."""

    def _env(self, tmp_path: Path) -> dict[str, Path]:
        home = tmp_path / "home"
        home.mkdir()
        overlay = tmp_path / "overlay"
        rules = overlay / "shared" / "rules"
        _make_rule(rules, "edited.md", "new edited")
        _make_rule(rules, "other.md", "new other")
        dest_rules = home / ".kiro" / "steering"
        return {
            "home": home,
            "overlay": overlay,
            "edited_src": rules / "edited.md",
            "edited_dest": dest_rules / "edited.md",
            "other_dest": dest_rules / "other.md",
        }

    def _seed(self, env: dict[str, Path], extra_files: list[str] | None = None) -> None:
        from llm_prompts.render.manifest import write_manifest

        for key in ("edited_dest", "other_dest"):
            env[key].parent.mkdir(parents=True, exist_ok=True)
            env[key].write_text(f"old {key}", encoding="utf-8")
        write_manifest(
            "kiro",
            [str(env["edited_dest"]), str(env["other_dest"]), *(extra_files or [])],
        )

    def _run(self, env: dict[str, Path]) -> str | None:
        with (
            patch("llm_prompts.install.Path.home", return_value=env["home"]),
            patch(
                "llm_prompts.install._discover_overlay_paths",
                return_value=[env["overlay"]],
            ),
            patch(
                "llm_prompts.size.guard._discover_overlay_paths",
                return_value=[env["overlay"]],
            ),
        ):
            return install_main(["kiro"], only=env["edited_src"])

    def test_rewrites_only_the_edited_rule_and_keeps_the_manifest(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.render.manifest import read_manifest

        env = self._env(tmp_path)
        orphan = env["other_dest"].parent / "orphan.md"
        orphan.parent.mkdir(parents=True)
        orphan.write_text("orphan", encoding="utf-8")
        self._seed(env, [str(orphan)])

        assert self._run(env) is None

        assert env["edited_dest"].read_text(encoding="utf-8").strip() == "new edited"
        assert env["other_dest"].read_text(encoding="utf-8") == "old other_dest"
        assert orphan.read_text(encoding="utf-8") == "orphan"
        files = read_manifest()["kiro"]["files"]
        assert set(files) >= {
            str(orphan),
            str(env["edited_dest"]),
            str(env["other_dest"]),
        }

    def test_failing_size_check_returns_true_and_leaves_dest_unchanged(
        self, tmp_path: Path
    ) -> None:
        from llm_prompts.size.guard import CheckResult

        env = self._env(tmp_path)
        self._seed(env)
        failing = CheckResult(
            passed=False,
            artifacts=[],
            violations=[],
            report="Prompt-size guard failed:\n  [rule_bytes] edited.md ...",
        )

        with patch("llm_prompts.size.guard.check_source", return_value=failing):
            result = self._run(env)

        assert result == "size_guard_failed"
        assert env["edited_dest"].read_text(encoding="utf-8") == "old edited_dest"


class TestPartialSource:
    @pytest.fixture
    def root(self, tmp_path: Path) -> Iterator[Path]:
        root = (tmp_path / "root").resolve()
        with (
            patch("llm_prompts.install.Path.home", return_value=tmp_path / "home"),
            patch("llm_prompts.cli._get_root_dir", return_value=root),
            patch("llm_prompts.size.guard._own_root_dir", return_value=root),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
            patch("llm_prompts.size.guard._discover_overlay_paths", return_value=[]),
        ):
            yield root

    def test_maps_a_skill_reference_file_to_that_skills_skill_md(
        self, root: Path
    ) -> None:
        skill_dir = root / "shared" / "skills" / "my-skill"
        skill_dir.mkdir(parents=True)
        (skill_dir / "SKILL.md").write_text("skill body", encoding="utf-8")
        reference = skill_dir / "reference.md"
        reference.write_text("reference", encoding="utf-8")

        assert partial_source(reference) == skill_dir / "SKILL.md"

    def test_maps_a_manifest_destination_file_to_its_source(
        self, root: Path, tmp_path: Path
    ) -> None:
        from llm_prompts.render.manifest import write_manifest

        dest = tmp_path / "home" / ".claude" / "rules" / "foo.md"
        write_manifest("claude-code", [str(dest)])
        rule = _make_rule(root / "shared" / "rules", "foo.md")

        assert partial_source(dest) == rule

    def test_maps_a_pi_extension_file_to_itself(self, root: Path) -> None:
        extension = root / "pi" / "extensions" / "guard.ts"
        extension.parent.mkdir(parents=True)
        extension.write_text("export {}", encoding="utf-8")

        assert partial_source(extension) == extension

    def test_maps_a_file_in_a_directory_extension_to_the_directory(
        self, root: Path
    ) -> None:
        extension = root / "pi" / "extensions" / "guard"
        (extension / "lib").mkdir(parents=True)
        (extension / "index.ts").write_text("export {}", encoding="utf-8")
        helper = extension / "lib" / "helper.ts"
        helper.write_text("export {}", encoding="utf-8")

        assert partial_source(helper) == extension

    def test_returns_none_for_vars_json(self, root: Path) -> None:
        vars_file = root / "claude-code" / "vars.json"
        vars_file.parent.mkdir(parents=True)
        vars_file.write_text("{}", encoding="utf-8")

        assert partial_source(vars_file) is None


class TestPromptsDir:
    @pytest.mark.parametrize(
        ("direct_url", "expected"),
        [
            ({"dir_info": {}}, "checkout/src/pkgdemo/prompts"),
            ({"vcs_info": {"vcs": "git"}}, "site/pkgdemo/prompts"),
        ],
    )
    def test_resolves_a_checkout_install_to_its_source_tree(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        direct_url: dict[str, Any],
        expected: str,
    ) -> None:
        site = tmp_path / "site"
        (site / "pkgdemo" / "prompts").mkdir(parents=True)
        (site / "pkgdemo" / "__init__.py").write_text("", encoding="utf-8")
        (tmp_path / "checkout" / "src" / "pkgdemo" / "prompts").mkdir(parents=True)
        dist_info = site / "pkgdemo-1.0.dist-info"
        dist_info.mkdir()
        (dist_info / "METADATA").write_text(
            "Metadata-Version: 2.1\nName: pkgdemo\nVersion: 1.0\n", encoding="utf-8"
        )
        (dist_info / "top_level.txt").write_text("pkgdemo\n", encoding="utf-8")
        (dist_info / "direct_url.json").write_text(
            json.dumps({"url": (tmp_path / "checkout").as_uri(), **direct_url}),
            encoding="utf-8",
        )
        monkeypatch.syspath_prepend(str(site))
        prompts_dir.cache_clear()

        assert prompts_dir("pkgdemo") == tmp_path / expected


class TestInstallRoot:
    @pytest.fixture(autouse=True)
    def reset_root(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_prompts.home._HOME.root", None)
        monkeypatch.setattr("llm_prompts.home.config_dir", config_dir)

    @pytest.mark.parametrize("agent", list(AGENT_CLASSES))
    def test_main_writes_everything_under_the_root(
        self, agent: str, tmp_path: Path, isolated_config_dir: Path
    ) -> None:
        real_home = tmp_path / "real"
        with (
            patch("llm_prompts.install.Path.home", return_value=real_home),
            patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
        ):
            install_main([agent], root=tmp_path / "root")

        assert (tmp_path / "root/.config/llm-prompts/installed.json").exists()
        assert not real_home.exists() and not any(isolated_config_dir.iterdir())

    def test_pi_runs_against_the_root(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "elsewhere"))
        with (
            patch("llm_prompts.install.shutil.which", return_value="pi"),
            patch("llm_prompts.install.subprocess.run") as run,
        ):
            set_root(tmp_path)
            _install_pi_packages(["npm:demo@1.0.0"], set())

        env = run.call_args.kwargs["env"]
        assert env["PI_CODING_AGENT_DIR"] == str(tmp_path / ".pi" / "agent")

    def test_pi_itself_is_never_installed(self, tmp_path: Path) -> None:
        with (
            patch("llm_prompts.install.shutil.which", return_value="pi"),
            patch("llm_prompts.install.subprocess.run") as run,
        ):
            set_root(tmp_path)
            failed, installed = _install_pi_packages(
                ["npm:@earendil-works/pi-coding-agent@1.2.0"],
                {"@earendil-works/pi-coding-agent"},
            )

        run.assert_not_called()
        assert not failed and not installed

    @pytest.mark.parametrize(
        ("returncode", "level", "result"),
        [(0, "debug", "success"), (1, "warn", "error")],
    )
    def test_npm_output_is_shown_only_with_verbose_or_on_failure(
        self,
        returncode: int,
        level: str,
        result: str | None,
        tmp_path: Path,
        fake_subprocess: FakeSubprocess,
    ) -> None:
        fake_subprocess.on(
            "pi",
            "install",
            stdout="added 1 package\n",
            stderr="npm notice New minor version\n",
            returncode=returncode,
        )
        with (
            patch("llm_prompts.install.shutil.which", return_value="pi"),
            patch("llm_prompts.install.log") as mock_log,
        ):
            set_root(tmp_path)
            _install_pi_packages(["npm:demo@1.0.0"], set())

        logged = [(call.args[0], call.args[1]) for call in mock_log.call_args_list]
        assert logged[:2] == [
            (level, "added 1 package"),
            (level, "npm notice New minor version"),
        ]
        assert logged[2][0] == result and "npm:demo@1.0.0" in logged[2][1]


class TestPiVersionDrift:
    @pytest.fixture(autouse=True)
    def reset_root(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("llm_prompts.home._HOME.root", None)
        monkeypatch.setattr("llm_prompts.install._run_tool", lambda *_a, **_k: 1)

    @pytest.mark.parametrize(
        ("installed", "expected"),
        [
            (
                "1.1.9",
                "[llm-prompts] pi 1.1.9 is behind the tested 1.2.0 and the update failed, run pi update",
            ),
            (
                "1.10.0",
                (
                    "[llm-prompts] pi 1.10.0 is newer than tested 1.2.0 - if extensions break, "
                    "report it with the llm-prompts skill (report-issue.md)"
                ),
            ),
            ("1.2.0\n", None),
            (None, None),
        ],
    )
    def test_reports_drift_from_the_pinned_version(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        installed: str | None,
        expected: str | None,
    ) -> None:
        set_root(tmp_path)
        launcher = tmp_path / ".pi" / "agent" / "bin" / "pi"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("", encoding="utf-8")
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(launcher) if command == "pi" else None,
        )
        if installed is not None:
            version_file = tmp_path / ".pi" / "agent" / "install" / "current-version"
            version_file.parent.mkdir(parents=True)
            version_file.write_text(installed, encoding="utf-8")

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])

        err = capsys.readouterr().err
        assert (expected in err) if expected else (err == "")

    def test_reads_the_pi_package_that_pi_on_path_runs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        set_root(tmp_path)
        version_file = tmp_path / ".pi" / "agent" / "install" / "current-version"
        version_file.parent.mkdir(parents=True)
        version_file.write_text("1.0.0\n", encoding="utf-8")
        package = tmp_path / "node_modules" / "@earendil-works" / "pi-coding-agent"
        (package / "dist").mkdir(parents=True)
        (package / "dist" / "cli.js").write_text("", encoding="utf-8")
        (package / "package.json").write_text(
            json.dumps({"name": "@earendil-works/pi-coding-agent", "version": "1.2.0"}),
            encoding="utf-8",
        )
        bin_dir = tmp_path / "node_modules" / ".bin"
        bin_dir.mkdir()
        (bin_dir / "pi").symlink_to(package / "dist" / "cli.js")
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(bin_dir / command) if command == "pi" else None,
        )

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])

        assert capsys.readouterr().err == ""

    def _write_npm_install(self, tmp_path: Path, version: str) -> Path:
        package = tmp_path / ".pi" / "agent" / "npm" / "node_modules"
        package /= "@earendil-works/pi-coding-agent"
        (package / "dist").mkdir(parents=True)
        (package / "dist" / "cli.js").write_text("", encoding="utf-8")
        (package / "package.json").write_text(
            json.dumps({"name": "@earendil-works/pi-coding-agent", "version": version}),
            encoding="utf-8",
        )
        return package

    def test_warns_instead_of_reporting_a_version_when_a_launcher_shadows_the_npm_install(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        set_root(tmp_path)
        version_file = tmp_path / ".pi" / "agent" / "install" / "current-version"
        version_file.parent.mkdir(parents=True)
        version_file.write_text("1.0.0\n", encoding="utf-8")
        launcher = tmp_path / ".pi" / "agent" / "bin" / "pi"
        launcher.parent.mkdir()
        launcher.write_text("", encoding="utf-8")
        self._write_npm_install(tmp_path, "1.2.0")
        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(launcher) if command == "pi" else None,
        )

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.1"])

        err = capsys.readouterr().err
        assert err == (
            "[-] [pi] ~/.pi/agent/bin/pi (1.0.0) runs instead of the managed pi "
            "(1.2.0, wants 1.2.1). Put ~/.pi/agent/npm/node_modules/.bin first "
            "on PATH, then rerun llm-prompts update.\n"
        )
        assert not re.search(r"#\d", err)

    def test_reports_no_version_when_no_pi_is_on_path(
        self,
        tmp_path: Path,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        set_root(tmp_path)
        self._write_npm_install(tmp_path, "1.1.9")
        version_file = tmp_path / ".pi" / "agent" / "install" / "current-version"
        version_file.parent.mkdir(parents=True)
        version_file.write_text("1.1.8\n", encoding="utf-8")

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])

        assert capsys.readouterr().err == ""

    def test_reports_no_version_for_a_pi_elsewhere_than_the_pi_agent_directory(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        set_root(tmp_path)
        version_file = tmp_path / ".pi" / "agent" / "install" / "current-version"
        version_file.parent.mkdir(parents=True)
        version_file.write_text("1.1.8\n", encoding="utf-8")
        other = tmp_path / "opt" / "pi"
        other.parent.mkdir()
        other.write_text("", encoding="utf-8")
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(other) if command == "pi" else None,
        )

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])

        assert capsys.readouterr().err == ""

    def test_reads_the_npm_install_that_pi_on_path_runs(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        set_root(tmp_path)
        package = self._write_npm_install(tmp_path, "1.1.9")
        bin_dir = tmp_path / ".pi" / "agent" / "npm" / "node_modules" / ".bin"
        bin_dir.mkdir()
        (bin_dir / "pi").symlink_to(package / "dist" / "cli.js")
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(bin_dir / command) if command == "pi" else None,
        )

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])

        assert "pi 1.1.9 is behind the tested 1.2.0" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("returncode", "moved_to", "expected"),
        [
            (0, "1.2.0", "Updated pi from 1.1.9 to 1.2.0"),
            (0, "1.1.9", "pi 1.1.9 is still behind the tested 1.2.0"),
            (1, "1.1.9", "pi 1.1.9 is behind the tested 1.2.0 and the update failed"),
            (0, "1.3.0", "pi 1.3.0 is newer than tested 1.2.0"),
        ],
    )
    def test_self_updates_a_managed_pi_behind_the_pinned_version(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        returncode: int,
        moved_to: str,
        expected: str,
    ) -> None:
        set_root(tmp_path)
        launcher = tmp_path / ".pi" / "agent" / "bin" / "pi"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("", encoding="utf-8")
        version_file = tmp_path / ".pi" / "agent" / "install" / "current-version"
        version_file.parent.mkdir(parents=True)
        version_file.write_text("1.1.9\n", encoding="utf-8")
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(launcher) if command == "pi" else None,
        )
        calls: list[list[str]] = []

        def run_tool(args: list[str], *_args: object, **_kwargs: object) -> int:
            calls.append(args)
            version_file.write_text(f"{moved_to}\n", encoding="utf-8")
            return returncode

        monkeypatch.setattr("llm_prompts.install._run_tool", run_tool)

        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])

        assert calls == [[str(launcher), "update", "--self"]]
        captured = capsys.readouterr()
        assert expected in captured.err + captured.out

    def _npm_pi_behind(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        npm: str | None = "/bin/npm",
        returncode: int = 0,
        moved_to: str = "1.2.0",
        settings: dict[str, object] | None = None,
    ) -> list[list[str]]:
        set_root(tmp_path)
        package = self._write_npm_install(tmp_path, "1.1.9")
        bin_dir = tmp_path / ".pi" / "agent" / "npm" / "node_modules" / ".bin"
        bin_dir.mkdir()
        (bin_dir / "pi").symlink_to(package / "dist" / "cli.js")
        if settings is not None:
            (tmp_path / ".pi" / "agent" / "settings.json").write_text(
                json.dumps(settings), encoding="utf-8"
            )
        monkeypatch.setattr(
            "llm_prompts.install.shutil.which",
            lambda command: str(bin_dir / command) if command == "pi" else npm,
        )
        calls: list[list[str]] = []

        def run_tool(args: list[str], *_args: object, **_kwargs: object) -> int:
            calls.append(args)
            (package / "package.json").write_text(
                json.dumps(
                    {"name": "@earendil-works/pi-coding-agent", "version": moved_to}
                ),
                encoding="utf-8",
            )
            return returncode

        monkeypatch.setattr("llm_prompts.install._run_tool", run_tool)
        _sync_pi_version(["npm:@earendil-works/pi-coding-agent@1.2.0"])
        return calls

    def _pinned_install(self, npm: str, tmp_path: Path) -> list[str]:
        return [
            npm,
            "install",
            "--prefix",
            str((tmp_path / ".pi" / "agent" / "npm").resolve()),
            "@earendil-works/pi-coding-agent@1.2.0",
            "--legacy-peer-deps",
            "--no-audit",
            "--no-fund",
        ]

    def test_installs_the_pinned_version_of_an_npm_pi_behind_it(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        calls = self._npm_pi_behind(tmp_path, monkeypatch)

        assert calls == [self._pinned_install("/bin/npm", tmp_path)]
        captured = capsys.readouterr()
        assert "Updated pi from 1.1.9 to 1.2.0" in captured.err + captured.out

    @pytest.mark.parametrize(
        ("returncode", "expected"),
        [
            (1, "is behind the tested 1.2.0 and the update failed, run "),
            (0, "is still behind the tested 1.2.0, run "),
        ],
    )
    def test_names_the_pinned_npm_command_when_the_npm_pi_stays_behind(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        returncode: int,
        expected: str,
    ) -> None:
        self._npm_pi_behind(
            tmp_path, monkeypatch, returncode=returncode, moved_to="1.1.9"
        )

        command = shlex.join(self._pinned_install("/bin/npm", tmp_path))
        assert expected + command in capsys.readouterr().err

    def test_self_updates_an_npm_pi_when_npm_is_not_on_path(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._npm_pi_behind(tmp_path, monkeypatch, npm=None)

        assert [call[1:] for call in calls] == [["update", "--self"]]

    def test_uses_the_npm_command_from_the_pi_settings(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._npm_pi_behind(
            tmp_path, monkeypatch, settings={"npmCommand": ["/opt/bin/npm", "--quiet"]}
        )

        assert calls == [
            [
                "/opt/bin/npm",
                "--quiet",
                *self._pinned_install("npm", tmp_path)[1:],
            ]
        ]

    def test_self_updates_when_the_pi_settings_name_another_package_manager(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = self._npm_pi_behind(
            tmp_path, monkeypatch, settings={"npmCommand": ["pnpm"]}
        )

        assert [call[1:] for call in calls] == [["update", "--self"]]


@pytest.mark.real_io
class TestMigrateCurlPi:
    @pytest.fixture(autouse=True)
    def home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
        monkeypatch.setattr("llm_prompts.home._HOME.root", None)
        monkeypatch.delenv("XDG_DATA_HOME", raising=False)
        set_root(tmp_path)
        npm_bin = tmp_path / ".pi" / "agent" / "npm" / "node_modules" / ".bin"
        monkeypatch.setenv(
            "PATH", os.pathsep.join([str(tmp_path / ".local" / "bin"), str(npm_bin)])
        )
        return tmp_path

    @staticmethod
    def _install_curl_pi(home: Path, link_dir: Path | None = None) -> list[Path]:
        agent = home / ".pi" / "agent"
        (agent / "bin").mkdir(parents=True)
        launcher_script = agent / "bin" / "pi"
        launcher_script.write_text("cat install/current-version\n", encoding="utf-8")
        launcher_script.chmod(0o755)
        link = (link_dir or home / ".local" / "bin") / "pi"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(launcher_script)
        (agent / "install" / "releases").mkdir(parents=True)
        (agent / "install" / "current-version").write_text("1.0.0", encoding="utf-8")
        (agent / "install" / "managed-install.json").write_text(
            json.dumps(
                {
                    "kind": "pi-managed-install",
                    "schemaVersion": 1,
                    "entrypoint": {"type": "symlink", "path": str(link)},
                }
            ),
            encoding="utf-8",
        )
        return [
            link,
            launcher_script,
            agent / "install" / "current-version",
            agent / "bin",
        ]

    @staticmethod
    def _install_npm_pi(home: Path, exit_code: int = 0) -> None:
        npm_pi = home / ".pi" / "agent" / "npm" / "node_modules" / ".bin" / "pi"
        npm_pi.parent.mkdir(parents=True)
        npm_pi.write_text(f"#!/bin/sh\nexit {exit_code}\n", encoding="utf-8")
        npm_pi.chmod(0o755)

    def test_removes_the_curl_install_once_the_npm_pi_runs(
        self, home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)

        _migrate_curl_pi()

        err = capsys.readouterr().err
        for path in curl_paths:
            assert not path.is_symlink()
            assert not path.exists()
            assert str(path) in err

    @pytest.mark.parametrize("npm_exit_code", [None, 1])
    def test_keeps_the_curl_install_while_the_npm_pi_does_not_run(
        self, home: Path, npm_exit_code: int | None
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        if npm_exit_code is not None:
            self._install_npm_pi(home, npm_exit_code)

        _migrate_curl_pi()

        assert all(path.exists() for path in curl_paths)

    def test_keeps_other_files_in_the_agent_bin_directory(self, home: Path) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        tool = curl_paths[1].parent / "rg"
        tool.write_text("", encoding="utf-8")

        _migrate_curl_pi()

        assert tool.exists()
        assert not curl_paths[1].exists()

    @pytest.mark.parametrize("missing", ["install/managed-install.json", "bin/pi"])
    def test_keeps_directories_the_curl_installer_does_not_clearly_own(
        self, home: Path, missing: str
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        (home / ".pi" / "agent" / missing).unlink()

        _migrate_curl_pi()

        assert curl_paths[2].exists()

    def test_keeps_a_bin_pi_that_is_not_the_managed_launcher(self, home: Path) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        curl_paths[1].write_text("#!/bin/sh\necho my own pi\n", encoding="utf-8")

        _migrate_curl_pi()

        assert curl_paths[1].exists()
        assert curl_paths[2].exists()

    def test_keeps_the_curl_install_when_pi_would_not_resolve_to_the_npm_pi(
        self,
        home: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        monkeypatch.setenv("PATH", str(home / ".local" / "bin"))

        _migrate_curl_pi()

        assert all(path.exists() for path in curl_paths)
        assert capsys.readouterr().err == ""

    def test_reports_pi_node_without_removing_it(
        self, home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._install_curl_pi(home)
        self._install_npm_pi(home)
        pi_node = home / ".local" / "share" / "pi-node"
        (pi_node / "current" / "bin").mkdir(parents=True)

        _migrate_curl_pi()

        assert pi_node.exists()
        assert str(pi_node) in capsys.readouterr().err

    def test_removes_the_launcher_the_marker_records_outside_local_bin(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        link_dir = home / "elsewhere"
        curl_paths = self._install_curl_pi(home, link_dir)
        self._install_npm_pi(home)
        npm_bin = home / ".pi" / "agent" / "npm" / "node_modules" / ".bin"
        monkeypatch.setenv("PATH", os.pathsep.join([str(link_dir), str(npm_bin)]))

        _migrate_curl_pi()

        assert not curl_paths[0].is_symlink()

    def test_keeps_a_recorded_launcher_that_does_not_link_to_the_curl_pi(
        self, home: Path
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        other = home / "other-pi"
        other.write_text("#!/bin/sh\n", encoding="utf-8")
        curl_paths[0].unlink()
        curl_paths[0].symlink_to(other)

        _migrate_curl_pi()

        assert curl_paths[0].is_symlink()
        assert not curl_paths[2].exists()

    def test_probes_the_npm_pi_without_the_curl_launchers_node_on_path(
        self, home: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        npm_pi = home / ".pi" / "agent" / "npm" / "node_modules" / ".bin" / "pi"
        npm_pi.write_text(
            '#!/bin/sh\ncase "$PATH" in *pi-node*) exit 1 ;; esac\n', encoding="utf-8"
        )
        pi_node_bin = home / ".local" / "share" / "pi-node" / "current" / "bin"
        monkeypatch.setenv("PATH", f"{os.environ['PATH']}{os.pathsep}{pi_node_bin}")

        _migrate_curl_pi()

        assert not curl_paths[2].exists()

    def test_leaves_release_and_staging_folders_and_reports_them(
        self, home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        install_dir = curl_paths[2].parent
        kept = [
            install_dir / "releases" / "1.0.0" / "pi",
            install_dir / "releases" / "1.0.0-backup" / "keep.txt",
            install_dir / "staging" / "keep.txt",
            install_dir / "notes.txt",
        ]
        for path in kept:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("mine", encoding="utf-8")

        _migrate_curl_pi()

        err = capsys.readouterr().err
        assert all(path.exists() for path in kept)
        assert not (install_dir / "current-version").exists()
        assert not (install_dir / "managed-install.json").exists()
        assert not curl_paths[1].exists()
        assert str(install_dir / "releases") in err
        assert str(install_dir / "staging") in err

    def test_keeps_a_current_version_directory_and_reports_it(
        self, home: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        curl_paths = self._install_curl_pi(home)
        self._install_npm_pi(home)
        curl_paths[2].unlink()
        (curl_paths[2] / "keep").mkdir(parents=True)

        _migrate_curl_pi()

        assert (curl_paths[2] / "keep").is_dir()
        assert not curl_paths[1].exists()
        assert str(curl_paths[2]) in capsys.readouterr().err


class TestLogBrokenPipe:
    def test_closed_stderr_pipe_is_silenced_and_the_run_continues(self) -> None:
        stderr = MagicMock()
        stderr.isatty.return_value = False
        stderr.fileno.return_value = 99

        with (
            patch("llm_prompts.common.console.sys.stderr", stderr),
            patch("llm_prompts.common.console.print", side_effect=BrokenPipeError),
            patch("llm_prompts.common.console.os.dup2") as dup2,
        ):
            log("info", "first")
            log("info", "second")

        assert [call.args[1] for call in dup2.call_args_list] == [99, 99]


class TestEnableTaskToolsClaudeCode:
    def _settings_path(self, home: Path) -> Path:
        return home / ".claude" / "settings.json"

    def test_creates_env_entry_in_missing_settings(self, isolated_home: Path) -> None:
        try_enable_task_tools_claude_code()

        data = json.loads(self._settings_path(isolated_home).read_text("utf-8"))
        assert data == {"env": {"CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"}}

    def test_keeps_other_settings(self, isolated_home: Path) -> None:
        path = self._settings_path(isolated_home)
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"env": {"A": "b"}, "permissions": {"allow": ["x"]}}), "utf-8"
        )

        try_enable_task_tools_claude_code()

        data = json.loads(path.read_text("utf-8"))
        assert data["env"] == {"A": "b", "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"}
        assert data["permissions"] == {"allow": ["x"]}

    def test_updates_the_target_of_a_symlinked_settings_file(
        self, isolated_home: Path
    ) -> None:
        target = isolated_home / "dotfiles" / "claude-settings.json"
        target.parent.mkdir()
        target.write_text(json.dumps({"model": "m"}), "utf-8")
        path = self._settings_path(isolated_home)
        path.parent.mkdir(parents=True)
        path.symlink_to(target)

        try_enable_task_tools_claude_code()

        assert path.is_symlink()
        assert json.loads(target.read_text("utf-8")) == {
            "model": "m",
            "env": {"CLAUDE_CODE_ENABLE_TODO_TOOLS": "1"},
        }

    def test_warns_and_carries_on_when_the_settings_cannot_be_written(
        self, isolated_home: Path
    ) -> None:
        target = isolated_home / "dotfiles" / "claude-settings.json"
        target.parent.mkdir()
        target.write_text("{}", "utf-8")
        path = self._settings_path(isolated_home)
        path.parent.mkdir(parents=True)
        path.symlink_to(target)

        with (
            patch(
                "llm_prompts.install.write_text_atomic",
                side_effect=PermissionError("read-only"),
            ),
            patch("llm_prompts.install.log") as mock_log,
        ):
            try_enable_task_tools_claude_code()

        assert path.is_symlink()
        assert target.read_text("utf-8") == "{}"
        level, message = mock_log.call_args.args
        assert level == "warn"
        assert str(path) in message

    def test_keeps_a_value_the_user_set(self, isolated_home: Path) -> None:
        path = self._settings_path(isolated_home)
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps({"env": {"CLAUDE_CODE_ENABLE_TODO_TOOLS": "0"}}), "utf-8"
        )

        try_enable_task_tools_claude_code()

        assert json.loads(path.read_text("utf-8"))["env"] == {
            "CLAUDE_CODE_ENABLE_TODO_TOOLS": "0"
        }


@pytest.mark.real_io
def test_user_binary_survives_cline_hooks_without_user_install() -> None:
    startup = (
        "import sys; sys.modules['cline_hooks.core.user_install'] = None; "
        "from llm_prompts.cli import main; from llm_prompts.install import user_binary; "
        "print(user_binary('sh'))"
    )

    completed = subprocess.run(
        [sys.executable, "-c", startup], capture_output=True, text=True, check=False
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip().endswith("sh")
