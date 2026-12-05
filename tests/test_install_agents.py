"""Tests for the claude-code agents artifact type."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

from llm_prompts import claude_models
from llm_prompts.install import (
    _Agent,
    _apply_frontmatter_overrides,
    _apply_variant_frontmatter,
    _expand_agent_variants,
    _install_agents,
    _resolve_variant_model,
    _RuleSources,
    get_managed_dirs,
)
from llm_prompts.install import main as install_main
from llm_prompts.render.manifest import AgentManifest
from llm_prompts.render.template import parse_frontmatter, split_frontmatter

pytestmark = pytest.mark.usefixtures("bare_tree")


def _make_agent(directory: Path, name: str, body: str = "body") -> Path:
    """Create a markdown agent file under directory and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(f"---\nname: {name}\n---\n\n{body}\n", encoding="utf-8")
    return path


def _make_variant_template(
    directory: Path,
    name: str,
    stem: str,
    variants: str,
    *,
    description: str = "A generic agent.",
    body: str = "You are an agent.",
) -> Path:
    """Create a template source with a ``generate_variants`` frontmatter key."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        f"---\nname: {stem}\ndescription: {description}\n"
        f"disallowedTools: Agent\ngenerate_variants: {variants}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return path


@pytest.fixture(autouse=True)
def _isolated_model_catalogue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Resolve models against an empty home so tests never read the real settings."""
    monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
    with patch("llm_prompts.install.Path.home", return_value=tmp_path / "empty-home"):
        yield


def _write_settings(home: Path, settings: dict[str, object]) -> None:
    """Write a Claude Code settings.json into a fake home directory."""
    claude_dir = home / ".claude"
    claude_dir.mkdir(parents=True, exist_ok=True)
    (claude_dir / "settings.json").write_text(json.dumps(settings), encoding="utf-8")


_BEDROCK_SETTINGS: dict[str, object] = {
    "modelOverrides": {
        "claude-haiku-4-5": "bedrock/claude-haiku-4-5-dated",
        "claude-opus-4-8[1m]": "bedrock/claude-opus-4-8[1m]",
        "claude-opus-5": "bedrock/claude-opus-5",
        "claude-opus-5[1m]": "bedrock/claude-opus-5[1m]",
        "claude-sonnet-4-6[1m]": "bedrock/claude-sonnet-4-6[1m]",
        "claude-sonnet-5": "bedrock/claude-sonnet-5",
    },
    "availableModels": ["claude-haiku-4-5", "claude-opus-5[1m]"],
}

_NON_BEDROCK_SETTINGS: dict[str, object] = {
    "availableModels": ["claude-haiku-4-5", "claude-opus-5[1m]"],
}


class TestResolveVariantModel:
    def test_bedrock_alias_becomes_mapped_id(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        _write_settings(tmp_path, _BEDROCK_SETTINGS)

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("haiku", catalogue) == (
            "bedrock/claude-haiku-4-5-dated"
        )

    def test_long_context_entry_preferred_for_same_version(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        _write_settings(tmp_path, _BEDROCK_SETTINGS)

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("opus", catalogue) == "bedrock/claude-opus-5[1m]"

    def test_newest_version_wins_over_older_long_context_entry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        _write_settings(tmp_path, _BEDROCK_SETTINGS)

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("sonnet", catalogue) == "bedrock/claude-sonnet-5"

    def test_non_bedrock_uses_available_models_verbatim(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
        _write_settings(tmp_path, _NON_BEDROCK_SETTINGS)

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("opus", catalogue) == "claude-opus-5[1m]"
        assert _resolve_variant_model("haiku", catalogue) == "claude-haiku-4-5"

    def test_unmatched_family_keeps_alias(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        _write_settings(tmp_path, _BEDROCK_SETTINGS)

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("fable", catalogue) == "fable"

    def test_missing_settings_file_keeps_alias(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert catalogue == {}
        assert _resolve_variant_model("haiku", catalogue) == "haiku"

    def test_unreadable_settings_keeps_alias(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text(
            "{not json", encoding="utf-8"
        )

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert catalogue == {}
        assert _resolve_variant_model("sonnet", catalogue) == "sonnet"

    def test_bedrock_without_model_overrides_keeps_alias(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        _write_settings(tmp_path, {"availableModels": ["claude-haiku-4-5"]})

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("haiku", catalogue) == "haiku"

    def test_model_overrides_signal_bedrock_without_env_var(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
        _write_settings(tmp_path, _BEDROCK_SETTINGS)

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert _resolve_variant_model("haiku", catalogue) == (
            "bedrock/claude-haiku-4-5-dated"
        )
        assert _resolve_variant_model("opus", catalogue) == "bedrock/claude-opus-5[1m]"

    def test_credential_export_alone_signals_bedrock(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
        _write_settings(
            tmp_path,
            {
                "awsCredentialExport": "some-credential-command",
                "availableModels": ["claude-haiku-4-5"],
            },
        )

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert catalogue == {}
        assert _resolve_variant_model("haiku", catalogue) == "haiku"

    def test_empty_model_overrides_is_not_a_bedrock_signal(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
        _write_settings(
            tmp_path,
            {"modelOverrides": {}, "availableModels": ["claude-haiku-4-5"]},
        )

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert catalogue == {"claude-haiku-4-5": "claude-haiku-4-5"}

    def test_unreadable_settings_without_env_var_returns_empty(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CLAUDE_CODE_USE_BEDROCK", raising=False)
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text(
            "{not json", encoding="utf-8"
        )

        with patch("llm_prompts.install.Path.home", return_value=tmp_path):
            catalogue = claude_models.catalogue()

        assert catalogue == {}


class TestApplyFrontmatterOverrides:
    def test_replaces_existing_key(self) -> None:
        content = "---\ndisable-model-invocation: true\n---\n\nBody.\n"
        result = _apply_frontmatter_overrides(
            content, {"disable-model-invocation": "false"}
        )
        _, frontmatter = parse_frontmatter(result)
        assert frontmatter["disable-model-invocation"] == "false"

    def test_appends_absent_key(self) -> None:
        content = "---\nname: foo\n---\n\nBody.\n"
        result = _apply_frontmatter_overrides(content, {"priority": "1"})
        _, frontmatter = parse_frontmatter(result)
        assert frontmatter["name"] == "foo"
        assert frontmatter["priority"] == "1"

    def test_other_frontmatter_lines_byte_identical(self) -> None:
        content = '---\nname: foo\ndescription: "A thing"\n---\n\nBody.\n'
        result = _apply_frontmatter_overrides(content, {"name": "bar"})
        split = result.split("---\n")
        assert 'description: "A thing"' in split[1]

    def test_body_byte_identical(self) -> None:
        content = "---\nname: foo\n---\n\nLine one.\nLine two.\n"
        result = _apply_frontmatter_overrides(content, {"name": "bar"})
        body, _ = parse_frontmatter(result)
        assert body == "Line one.\nLine two.\n"

    def test_synthesizes_block_when_none_exists(self) -> None:
        content = "Body only, no frontmatter.\n"
        result = _apply_frontmatter_overrides(content, {"name": "foo"})
        body, frontmatter = parse_frontmatter(result)
        assert frontmatter["name"] == "foo"
        assert body == content


class TestApplyVariantFrontmatterBlockScalarDescription:
    def test_folded_scalar_description_parses_with_suffix_appended(self) -> None:
        content = (
            "---\n"
            "name: architect\n"
            "description: >-\n"
            "  Opus sub-lead for the pipeline.\n"
            "  Second line of the folded description.\n"
            "disallowedTools: Agent\n"
            "---\n\nBody.\n"
        )

        result = _apply_variant_frontmatter(
            content, "architect", "opus", "medium", "claude-opus-5"
        )

        split = split_frontmatter(result)
        assert split is not None
        frontmatter_lines, _ = split
        parsed = yaml.safe_load("\n".join(frontmatter_lines))
        assert parsed["description"] == (
            "Opus sub-lead for the pipeline. Second line of the folded description. "
            "[opus, medium effort]"
        )
        assert parsed["name"] == "architect-opus-medium"
        assert parsed["disallowedTools"] == "Agent"

    def test_single_line_description_still_appended_inline(self) -> None:
        content = "---\nname: worker\ndescription: Does things.\n---\n\nBody.\n"

        result = _apply_variant_frontmatter(
            content, "worker", "sonnet", "low", "claude-sonnet-5"
        )

        _, frontmatter = parse_frontmatter(result)
        assert frontmatter["description"] == "Does things. [sonnet, low effort]"

    def test_block_scalar_description_as_last_frontmatter_key(self) -> None:
        content = "---\nname: worker\ndescription: >-\n  Only line here.\n---\n\nB.\n"

        result = _apply_variant_frontmatter(
            content, "worker", "sonnet", "low", "claude-sonnet-5"
        )

        split = split_frontmatter(result)
        assert split is not None
        frontmatter_lines, _ = split
        parsed = yaml.safe_load("\n".join(frontmatter_lines))
        assert parsed["description"] == "Only line here. [sonnet, low effort]"
        assert parsed["model"] == "claude-sonnet-5"
        assert parsed["effort"] == "low"


class TestExpandAgentVariants:
    def test_generates_one_file_per_token_with_model_and_effort(
        self, tmp_path: Path
    ) -> None:
        src = _make_variant_template(
            tmp_path, "worker.md", "worker", "sonnet-low,sonnet-high"
        )

        generated = _expand_agent_variants(src)

        names = {name for name, _ in generated}
        assert names == {"worker-sonnet-low.md", "worker-sonnet-high.md"}
        by_name = dict(generated)
        _, frontmatter = parse_frontmatter(by_name["worker-sonnet-low.md"])
        assert frontmatter["name"] == "worker-sonnet-low"
        assert frontmatter["model"] == "sonnet"
        assert frontmatter["effort"] == "low"

    def test_description_gets_model_effort_suffix(self, tmp_path: Path) -> None:
        src = _make_variant_template(
            tmp_path,
            "worker.md",
            "worker",
            "haiku-medium",
            description="Does mechanical things.",
        )

        generated = dict(_expand_agent_variants(src))

        _, frontmatter = parse_frontmatter(generated["worker-haiku-medium.md"])
        assert frontmatter["description"] == (
            "Does mechanical things. [haiku, medium effort]"
        )

    def test_later_variants_point_at_the_first_for_their_description(
        self, tmp_path: Path
    ) -> None:
        src = _make_variant_template(
            tmp_path,
            "worker.md",
            "worker",
            "sonnet-low,haiku-high",
            description="Does mechanical things.",
        )

        generated = dict(_expand_agent_variants(src))

        _, first = parse_frontmatter(generated["worker-sonnet-low.md"])
        _, later = parse_frontmatter(generated["worker-haiku-high.md"])
        assert first["description"] == "Does mechanical things. [sonnet, low effort]"
        assert later["description"] == (
            "Same role as worker-sonnet-low. [haiku, high effort]"
        )

    def test_later_variant_drops_a_block_scalar_description(
        self, tmp_path: Path
    ) -> None:
        src = _make_variant_template(
            tmp_path,
            "worker.md",
            "worker",
            "sonnet-low,haiku-high",
            description=">-\n  Does mechanical\n  things.",
        )

        generated = dict(_expand_agent_variants(src))

        _, later = parse_frontmatter(generated["worker-haiku-high.md"])
        assert later["description"] == (
            "Same role as worker-sonnet-low. [haiku, high effort]"
        )
        assert "mechanical" not in generated["worker-haiku-high.md"]

    def test_body_and_other_frontmatter_carried_verbatim(self, tmp_path: Path) -> None:
        src = _make_variant_template(
            tmp_path, "worker.md", "worker", "sonnet-low", body="Line one.\nLine two."
        )

        generated = dict(_expand_agent_variants(src))

        body, frontmatter = parse_frontmatter(generated["worker-sonnet-low.md"])
        assert body.strip() == "Line one.\nLine two."
        assert frontmatter["disallowedTools"] == "Agent"

    def test_generate_variants_key_absent_from_output(self, tmp_path: Path) -> None:
        src = _make_variant_template(tmp_path, "worker.md", "worker", "sonnet-low")

        generated = dict(_expand_agent_variants(src))

        _, frontmatter = parse_frontmatter(generated["worker-sonnet-low.md"])
        assert "generate_variants" not in frontmatter

    def test_resolved_model_emitted_while_name_keeps_alias(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("CLAUDE_CODE_USE_BEDROCK", "1")
        home = tmp_path / "home"
        _write_settings(home, _BEDROCK_SETTINGS)
        src = _make_variant_template(tmp_path, "worker.md", "worker", "haiku-low")

        with patch("llm_prompts.install.Path.home", return_value=home):
            generated = dict(_expand_agent_variants(src))

        _, frontmatter = parse_frontmatter(generated["worker-haiku-low.md"])
        assert frontmatter["model"] == "bedrock/claude-haiku-4-5-dated"
        assert frontmatter["name"] == "worker-haiku-low"
        assert frontmatter["description"].endswith("[haiku, low effort]")

    def test_malformed_token_is_skipped(self, tmp_path: Path) -> None:
        src = _make_variant_template(
            tmp_path, "worker.md", "worker", "sonnet-low,bogus,haiku-high"
        )

        generated = dict(_expand_agent_variants(src))

        assert set(generated) == {"worker-sonnet-low.md", "worker-haiku-high.md"}


class TestExtraVariants:
    def _template(self, tmp_path: Path) -> Path:
        src = _make_variant_template(tmp_path, "scout.md", "scout", "sonnet-low")
        text = src.read_text(encoding="utf-8").replace(
            "generate_variants: sonnet-low",
            "generate_variants: sonnet-low\npi_extra_variants: zed-low,zed-high",
        )
        src.write_text(text, encoding="utf-8")
        return src

    def test_target_extra_variants_added_when_alias_resolves(
        self, tmp_path: Path
    ) -> None:
        src = self._template(tmp_path)

        generated = dict(
            _expand_agent_variants(
                src, lambda t: {"zed": "acme/zed"}.get(t, t), None, "pi"
            )
        )

        assert set(generated) == {
            "scout-sonnet-low.md",
            "scout-zed-low.md",
            "scout-zed-high.md",
        }
        _, frontmatter = parse_frontmatter(generated["scout-zed-high.md"])
        assert frontmatter["model"] == "acme/zed"
        assert "pi_extra_variants" not in frontmatter

    def test_extra_variants_skipped_when_alias_unresolved(self, tmp_path: Path) -> None:
        src = self._template(tmp_path)

        generated = dict(_expand_agent_variants(src, lambda t: t, None, "pi"))

        assert set(generated) == {"scout-sonnet-low.md"}

    def test_haiku_variants_have_thinking_off_for_pi_only(self, tmp_path: Path) -> None:
        src = tmp_path / "scout.md"
        src.write_text(
            "---\nname: scout\ndescription: D\ngenerate_variants: haiku-high\n---\n\nB.\n"
        )

        pi = dict(_expand_agent_variants(src, lambda t: t, None, "pi"))
        other = dict(_expand_agent_variants(src, lambda t: t, None, "codex"))

        _, pi_frontmatter = parse_frontmatter(pi["scout-haiku-high.md"])
        _, other_frontmatter = parse_frontmatter(other["scout-haiku-high.md"])
        assert pi_frontmatter["effort"] == "off"
        assert pi_frontmatter["name"] == "scout-haiku-high"
        assert pi_frontmatter["description"] == "D [haiku, thinking off]"
        assert other_frontmatter["description"] == "D [haiku, high effort]"
        assert other_frontmatter["effort"] == "high"

    def test_pi_emits_one_model_free_definition_for_a_switched_role(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "worker.md"
        src.write_text(
            "---\nname: worker\ndescription: D\n"
            "generate_variants: haiku-low,haiku-high,sonnet-low,sonnet-high\n---\n\nB.\n"
        )

        pi = dict(_expand_agent_variants(src, lambda t: t, None, "pi"))

        assert set(pi) == {"worker.md"}
        _, frontmatter = parse_frontmatter(pi["worker.md"])
        assert frontmatter["name"] == "worker"
        assert not {"model", "effort"} & frontmatter.keys()
        assert frontmatter["description"] == (
            "D [spawn as worker@<model>:<effort> - haiku low (thinking off), sonnet low/high]"
        )

    def test_extra_variants_ignored_for_other_targets(self, tmp_path: Path) -> None:
        src = self._template(tmp_path)

        generated = dict(_expand_agent_variants(src, lambda t: "m", None, "codex"))
        no_target = dict(_expand_agent_variants(src))

        assert set(generated) == {"scout-sonnet-low.md"}
        assert set(no_target) == {"scout-sonnet-low.md"}
        _, frontmatter = parse_frontmatter(no_target["scout-sonnet-low.md"])
        assert "pi_extra_variants" not in frontmatter


class TestInstallAgents:
    def test_writes_source_files_into_dest(self, tmp_path: Path) -> None:
        src = tmp_path / "agents"
        dest = tmp_path / "dest"
        a = _make_agent(src, "architect.md", "arch")
        b = _make_agent(src, "reviewer.md", "review")

        managed = _install_agents([src], dest)

        for name, source in (("architect.md", a), ("reviewer.md", b)):
            assert not (dest / name).is_symlink()
            assert (dest / name).read_text(encoding="utf-8") == source.read_text(
                encoding="utf-8"
            )
        assert managed == {"architect.md", "reviewer.md"}

    def test_plugin_agent_installs_without_overriding_builtin(
        self, tmp_path: Path
    ) -> None:
        builtin = tmp_path / "builtin"
        plugin = tmp_path / "plugin"
        _make_agent(builtin, "architect.md", "builtin body")
        _make_agent(plugin, "architect.md", "plugin body")
        _make_agent(plugin, "extra.md", "extra body")
        dest = tmp_path / "dest"

        managed = _install_agents(
            [builtin],
            dest,
            plugin_agents=[plugin / "architect.md", plugin / "extra.md"],
        )

        assert managed == {"architect.md", "extra.md"}
        assert "builtin body" in (dest / "architect.md").read_text(encoding="utf-8")
        assert "plugin body" not in (dest / "architect.md").read_text(encoding="utf-8")
        assert "extra body" in (dest / "extra.md").read_text(encoding="utf-8")

    def test_plugin_agent_skipped_when_runtime_name_taken(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        builtin = tmp_path / "builtin"
        plugin = tmp_path / "plugin"
        _make_agent(builtin, "architect.md", "builtin body")
        (plugin).mkdir()
        (plugin / "other.md").write_text(
            "---\nname: architect.md\n---\n\nplugin body\n", encoding="utf-8"
        )
        dest = tmp_path / "dest"

        managed = _install_agents([builtin], dest, plugin_agents=[plugin / "other.md"])

        assert managed == {"architect.md"}
        assert not (dest / "other.md").exists()
        assert "skipped" in capsys.readouterr().err

    def test_plugin_agent_skipped_when_it_would_overwrite_variant(
        self, tmp_path: Path
    ) -> None:
        builtin = tmp_path / "builtin"
        plugin = tmp_path / "plugin"
        _make_variant_template(builtin, "worker.md", "worker", "sonnet-low")
        _make_agent(plugin, "worker-sonnet-low.md", "plugin body")
        dest = tmp_path / "dest"

        managed = _install_agents(
            [builtin], dest, plugin_agents=[plugin / "worker-sonnet-low.md"]
        )

        assert managed == {"worker-sonnet-low.md"}
        assert "plugin body" not in (dest / "worker-sonnet-low.md").read_text(
            encoding="utf-8"
        )

    def test_plugin_agent_does_not_overwrite_unmanaged_file(
        self, tmp_path: Path
    ) -> None:
        plugin = tmp_path / "plugin"
        _make_agent(plugin, "mine.md", "plugin body")
        dest = tmp_path / "dest"
        dest.mkdir()
        (dest / "mine.md").write_text("hand-placed", encoding="utf-8")

        managed = _install_agents([], dest, plugin_agents=[plugin / "mine.md"])

        assert managed == set()
        assert (dest / "mine.md").read_text(encoding="utf-8") == "hand-placed"

    def test_plugin_agent_updates_file_it_installed_before(
        self, tmp_path: Path
    ) -> None:
        plugin = tmp_path / "plugin"
        _make_agent(plugin, "mine.md", "new body")
        dest = tmp_path / "dest"
        dest.mkdir()
        (dest / "mine.md").write_text("old", encoding="utf-8")
        manifest: dict[str, AgentManifest] = {
            "claude-code": {"files": [str(dest / "mine.md")]}
        }

        managed = _install_agents(
            [], dest, previous_manifest=manifest, plugin_agents=[plugin / "mine.md"]
        )

        assert managed == {"mine.md"}
        assert "new body" in (dest / "mine.md").read_text(encoding="utf-8")

    def test_plugin_agent_skipped_when_name_matches_carried_forward_agent(
        self, tmp_path: Path
    ) -> None:
        builtin = tmp_path / "builtin"
        source = _make_agent(builtin, "architect.md", "builtin body")
        plugin = tmp_path / "plugin"
        (plugin).mkdir()
        (plugin / "other.md").write_text(
            "---\nname: architect.md\n---\n\nplugin body\n", encoding="utf-8"
        )
        dest = tmp_path / "dest"
        dest.mkdir()
        (dest / "architect.md").write_text(
            "---\nname: architect.md\n---\n\nold\n", encoding="utf-8"
        )
        manifest: dict[str, AgentManifest] = {
            "claude-code": {"files": [str(dest / "architect.md")]}
        }

        managed = _install_agents(
            [builtin],
            dest,
            frozenset({source.resolve()}),
            manifest,
            plugin_agents=[plugin / "other.md"],
        )

        assert managed == {"architect.md"}
        assert not (dest / "other.md").exists()

    def test_idempotent_second_run_does_not_rewrite(self, tmp_path: Path) -> None:
        src = tmp_path / "agents"
        dest = tmp_path / "dest"
        _make_agent(src, "architect.md", "arch")

        _install_agents([src], dest)
        before = (dest / "architect.md").stat().st_mtime_ns
        second = _install_agents([src], dest)

        assert (dest / "architect.md").stat().st_mtime_ns == before
        assert second == {"architect.md"}

    def test_replaces_preexisting_regular_file(self, tmp_path: Path) -> None:
        src = tmp_path / "agents"
        dest = tmp_path / "dest"
        a = _make_agent(src, "architect.md", "source content")
        dest.mkdir()
        (dest / "architect.md").write_text("hand-placed", encoding="utf-8")

        managed = _install_agents([src], dest)

        assert (dest / "architect.md").read_text(encoding="utf-8") == a.read_text(
            encoding="utf-8"
        )
        assert managed == {"architect.md"}

    def test_preexisting_symlink_dest_becomes_regular_file(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "agents"
        source = _make_agent(src, "architect.md", "arch")
        original = source.read_bytes()
        dest = tmp_path / "dest"
        dest.mkdir()
        (dest / "architect.md").symlink_to(source)

        _install_agents([src], dest, variables={"AGENT": "claude-code"})

        assert not (dest / "architect.md").is_symlink()
        assert (dest / "architect.md").read_bytes() == original
        assert source.read_bytes() == original

    @pytest.mark.parametrize(
        ("target", "kept", "dropped"),
        [
            ("pi", "pi body", "claude body"),
            ("claude-code", "claude body", "pi body"),
        ],
    )
    def test_if_blocks_render_per_target_including_frontmatter(
        self, tmp_path: Path, target: str, kept: str, dropped: str
    ) -> None:
        src = tmp_path / "agents"
        src.mkdir()
        (src / "lead.md").write_text(
            "---\nname: lead\n"
            '{% if AGENT == "pi" %}\nallowed_subagents: Explore\n{% endif %}\n'
            "---\n\n"
            '{% if AGENT == "pi" %}\npi body\n{% else %}\nclaude body\n{% endif %}\n',
            encoding="utf-8",
        )
        dest = tmp_path / "dest"

        _install_agents([src], dest, variables={"AGENT": target})

        installed = (dest / "lead.md").read_text(encoding="utf-8")
        _, frontmatter = parse_frontmatter(installed)
        assert frontmatter["name"] == "lead"
        assert ("allowed_subagents" in frontmatter) == (target == "pi")
        assert kept in installed
        assert dropped not in installed

    def test_missing_source_dir_is_noop(self, tmp_path: Path) -> None:
        managed = _install_agents([tmp_path / "nope"], tmp_path / "dest")

        assert managed == set()
        assert not (tmp_path / "dest").exists()

    def test_overlay_agent_overrides_base_on_name_collision(
        self, tmp_path: Path
    ) -> None:
        base_dir = tmp_path / "base"
        _make_agent(base_dir, "base-only.md", "BASE")
        _make_agent(base_dir, "collide.md", "BASE-C")
        overlay_dir = tmp_path / "overlay"
        _make_agent(overlay_dir, "collide.md", "OVL-C")
        _make_agent(overlay_dir, "overlay-only.md", "OVL")
        dest = tmp_path / "dest"

        managed = _install_agents([overlay_dir, base_dir], dest)

        collide = dest / "collide.md"
        assert "OVL-C" in collide.read_text(encoding="utf-8")
        assert managed == {"base-only.md", "collide.md", "overlay-only.md"}

    def test_overlay_agent_merges_frontmatter_and_replaces_body(
        self, tmp_path: Path
    ) -> None:
        base_dir, overlay_dir = tmp_path / "base", tmp_path / "overlay"
        base_dir.mkdir()
        overlay_dir.mkdir()
        (base_dir / "w.md").write_text(
            "---\nname: w\ncolor: green\ntools: Read\n---\n\nBASE\n", encoding="utf-8"
        )
        (overlay_dir / "w.md").write_text(
            "---\ntools: Bash\n---\n\nOVL\n", encoding="utf-8"
        )
        dest = tmp_path / "dest"

        _install_agents([overlay_dir, base_dir], dest)

        body, frontmatter = parse_frontmatter((dest / "w.md").read_text("utf-8"))
        assert frontmatter == {"name": "w", "color": "green", "tools": "Read, Bash"}
        assert body.strip() == "OVL"

    def test_variant_template_writes_generated_files_alongside_plain_agents(
        self, tmp_path: Path
    ) -> None:
        src = tmp_path / "agents"
        _make_agent(src, "architect.md", "arch")
        _make_variant_template(src, "worker.md", "worker", "sonnet-low,haiku-high")
        dest = tmp_path / "dest"

        managed = _install_agents([src], dest)

        assert managed == {
            "architect.md",
            "worker-sonnet-low.md",
            "worker-haiku-high.md",
        }
        assert (dest / "architect.md").is_file()
        assert not (dest / "worker-sonnet-low.md").is_symlink()
        assert (dest / "worker-sonnet-low.md").is_file()
        assert not (dest / "worker.md").exists()

    def test_variant_template_second_run_does_not_rewrite(self, tmp_path: Path) -> None:
        src = tmp_path / "agents"
        _make_variant_template(src, "worker.md", "worker", "sonnet-low")
        dest = tmp_path / "dest"

        _install_agents([src], dest)
        generated = dest / "worker-sonnet-low.md"
        before = generated.stat().st_mtime_ns

        second = _install_agents([src], dest)

        assert second == {"worker-sonnet-low.md"}
        assert generated.stat().st_mtime_ns == before

    def test_overlay_variant_template_overrides_base(self, tmp_path: Path) -> None:
        base_dir = tmp_path / "base"
        _make_variant_template(
            base_dir, "worker.md", "worker", "sonnet-low", description="BASE"
        )
        overlay_dir = tmp_path / "overlay"
        _make_variant_template(
            overlay_dir, "worker.md", "worker", "haiku-high", description="OVL"
        )
        dest = tmp_path / "dest"

        managed = _install_agents([overlay_dir, base_dir], dest)

        assert managed == {"worker-haiku-high.md"}
        assert not (dest / "worker-sonnet-low.md").exists()
        content = (dest / "worker-haiku-high.md").read_text(encoding="utf-8")
        assert "OVL" in content


@pytest.fixture
def claude_home(tmp_path: Path) -> Iterator[Path]:
    """Run `install claude-code` into a fake home with overlays/manifest redirected."""
    home = tmp_path / "home"
    home.mkdir()
    with (
        patch("llm_prompts.install.Path.home", return_value=home),
        patch("llm_prompts.install._discover_overlay_paths", return_value=[]),
    ):
        install_main(["claude-code"])
        yield home


class TestClaudeCodeAgentsInstallLayout:
    @pytest.mark.usefixtures("core_tree")
    def test_worker_reasoner_coordinator_and_surveyor_variants_installed_as_generated_files(
        self, claude_home: Path
    ) -> None:
        agents_dir = claude_home / ".claude" / "agents"

        expected = {
            "worker-sonnet-low.md",
            "worker-sonnet-medium.md",
            "worker-sonnet-high.md",
            "worker-haiku-low.md",
            "worker-haiku-medium.md",
            "worker-haiku-high.md",
            "reasoner-opus-medium.md",
            "reasoner-opus-high.md",
            "reasoner-opus-xhigh.md",
            "coordinator-sonnet-low.md",
            "surveyor-sonnet-low.md",
            "surveyor-sonnet-medium.md",
            "surveyor-sonnet-high.md",
            "eagle-vision-runner-haiku-low.md",
            "eagle-vision-checker-haiku-low.md",
        }
        for name in expected:
            path = agents_dir / name
            assert path.is_file()
            assert not path.is_symlink()

        assert not (agents_dir / "worker.md").exists()
        assert not (agents_dir / "reasoner.md").exists()
        assert not (agents_dir / "coordinator.md").exists()
        assert not (agents_dir / "surveyor.md").exists()
        assert not (agents_dir / "eagle-vision-runner.md").exists()
        assert not (agents_dir / "eagle-vision-checker.md").exists()

        _, frontmatter = parse_frontmatter(
            (agents_dir / "worker-sonnet-low.md").read_text(encoding="utf-8")
        )
        assert frontmatter["model"] == "sonnet"
        assert frontmatter["effort"] == "low"
        assert "generate_variants" not in frontmatter

    @pytest.mark.usefixtures("core_tree")
    def test_read_only_variants_keep_write_edit_withheld(
        self, claude_home: Path
    ) -> None:
        agents_dir = claude_home / ".claude" / "agents"

        _, frontmatter = parse_frontmatter(
            (agents_dir / "surveyor-sonnet-medium.md").read_text(encoding="utf-8")
        )
        disallowed = frontmatter["disallowedTools"]
        assert "Write" in disallowed
        assert "Edit" in disallowed
        assert "NotebookEdit" in disallowed

    @pytest.mark.usefixtures("core_tree")
    def test_checker_variant_omits_claude_md_and_limits_tools(
        self, claude_home: Path
    ) -> None:
        _, frontmatter = parse_frontmatter(
            (
                claude_home / ".claude" / "agents" / "eagle-vision-checker-haiku-low.md"
            ).read_text(encoding="utf-8")
        )
        assert frontmatter["omitClaudeMd"] == "true"
        assert frontmatter["tools"] == "StructuredOutput, Read"

    @pytest.mark.usefixtures("core_tree")
    def test_reasoner_variants_have_valid_yaml_frontmatter(
        self, claude_home: Path
    ) -> None:
        agents_dir = claude_home / ".claude" / "agents"

        for name in (
            "reasoner-opus-medium.md",
            "reasoner-opus-high.md",
            "reasoner-opus-xhigh.md",
        ):
            split = split_frontmatter((agents_dir / name).read_text(encoding="utf-8"))
            assert split is not None
            frontmatter_lines, _ = split
            parsed = yaml.safe_load("\n".join(frontmatter_lines))
            assert isinstance(parsed, dict)
            assert parsed["description"].endswith("effort]")


class TestClaudeCodeAgentsManifestTracking:
    @pytest.mark.usefixtures("core_tree")
    def test_generated_variants_tracked_and_removed_on_uninstall(
        self, claude_home: Path
    ) -> None:
        from llm_prompts.install import uninstall
        from llm_prompts.render.manifest import read_manifest

        agents_dir = claude_home / ".claude" / "agents"
        manifest_files = set(read_manifest()["claude-code"]["files"])
        assert str(agents_dir / "worker-sonnet-low.md") in manifest_files
        assert str(agents_dir / "reasoner-opus-high.md") in manifest_files

        uninstall(["claude-code"])

        assert not (agents_dir / "worker-sonnet-low.md").exists()
        assert not (agents_dir / "reasoner-opus-high.md").exists()
        assert "claude-code" not in read_manifest()


class TestClaudeCodeManagedDirs:
    def test_includes_agents_dir(self, tmp_path: Path) -> None:
        home = tmp_path / "home"
        with patch("llm_prompts.install.Path.home", return_value=home):
            managed = set(get_managed_dirs())

        assert home / ".claude" / "agents" in managed


class TestCollectSources:
    def test_claude_code_includes_coordinator_agent(self) -> None:
        from llm_prompts.cli import _collect_sources

        sources = _collect_sources("claude-code")

        assert "agents/coordinator.md" in sources

    def test_non_claude_code_agent_has_no_agents_key(self) -> None:
        from llm_prompts.cli import _collect_sources

        sources = _collect_sources("kiro")

        assert not any(key.startswith("agents/") for key in sources)


def _make_include_agent(
    directory: Path, name: str, include: str, body: str = "Agent body."
) -> Path:
    """Create an agent source with a ``rules`` frontmatter key."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(
        f"---\nname: {Path(name).stem}\ndescription: An agent.\n"
        f"rules: {include}\n---\n\n{body}\n",
        encoding="utf-8",
    )
    return path


def _write_rule(
    prompts_root: Path, name: str, content: str, *, shared: bool = True
) -> Path:
    """Write a rule source under a prompts root and return its path."""
    rules_dir = prompts_root / ("shared" if shared else "claude-code") / "rules"
    rules_dir.mkdir(parents=True, exist_ok=True)
    path = rules_dir / name
    path.write_text(content, encoding="utf-8")
    return path


def _rule_sources(
    prompts_root: Path,
    overlays: list[Path] | None = None,
    skip_set: frozenset[Path] = frozenset(),
) -> _RuleSources:
    """Collect claude-code rule sources from a prompts root."""
    vars_path = prompts_root / "claude-code" / "vars.json"
    vars_path.parent.mkdir(parents=True, exist_ok=True)
    vars_path.write_text("{}", encoding="utf-8")
    agent = _Agent(name="claude-code", root_dir=prompts_root, dirs={})
    return _RuleSources.collect(agent, overlays or [], skip_set)


class TestIncludeRules:
    def test_include_only_agent_installs_as_regular_file_with_rule_body(
        self, tmp_path: Path
    ) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        _make_include_agent(src, "writer.md", "style")
        dest = tmp_path / "dest"

        managed = _install_agents([src], dest, rules=_rule_sources(prompts))

        installed = dest / "writer.md"
        assert managed == {"writer.md"}
        assert not installed.is_symlink()
        content = installed.read_text(encoding="utf-8")
        assert content.index("Agent body.") < content.index("# Style")
        assert "Be terse." in content
        assert "rules:" not in content

    def test_variant_agent_appends_rule_body_to_every_variant(
        self, tmp_path: Path
    ) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        path = _make_variant_template(
            src, "worker.md", "worker", "sonnet-low,haiku-high"
        )
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "generate_variants:", "rules: style\ngenerate_variants:"
            ),
            encoding="utf-8",
        )
        dest = tmp_path / "dest"

        managed = _install_agents([src], dest, rules=_rule_sources(prompts))

        assert managed == {"worker-sonnet-low.md", "worker-haiku-high.md"}
        for name in managed:
            content = (dest / name).read_text(encoding="utf-8")
            assert content.rstrip().endswith("Be terse.")
            assert "rules:" not in content

    def test_agent_with_rules_omits_claude_md(self, tmp_path: Path) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        _make_include_agent(src, "writer.md", "style")
        dest = tmp_path / "dest"

        _install_agents([src], dest, rules=_rule_sources(prompts))

        content = (dest / "writer.md").read_text(encoding="utf-8")
        assert content.count("omitClaudeMd: true") == 1

    def test_variant_agent_with_rules_omits_claude_md(self, tmp_path: Path) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        path = _make_variant_template(
            src, "worker.md", "worker", "sonnet-low,haiku-high"
        )
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "generate_variants:", "rules: style\ngenerate_variants:"
            ),
            encoding="utf-8",
        )
        dest = tmp_path / "dest"

        managed = _install_agents([src], dest, rules=_rule_sources(prompts))

        for name in managed:
            content = (dest / name).read_text(encoding="utf-8")
            assert content.count("omitClaudeMd: true") == 1

    def test_existing_omit_claude_md_is_not_duplicated(self, tmp_path: Path) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        path = _make_include_agent(src, "writer.md", "style")
        path.write_text(
            path.read_text(encoding="utf-8").replace(
                "rules: style", "rules: style\nomitClaudeMd: false"
            ),
            encoding="utf-8",
        )
        dest = tmp_path / "dest"

        _install_agents([src], dest, rules=_rule_sources(prompts))

        content = (dest / "writer.md").read_text(encoding="utf-8")
        assert content.count("omitClaudeMd") == 1
        assert "omitClaudeMd: false" in content

    def test_empty_rules_omits_claude_md_without_appending(
        self, tmp_path: Path
    ) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        _make_include_agent(src, "writer.md", "")
        dest = tmp_path / "dest"

        _install_agents([src], dest, rules=_rule_sources(prompts))

        content = (dest / "writer.md").read_text(encoding="utf-8")
        assert content.count("omitClaudeMd: true") == 1
        assert "Be terse." not in content

    def test_unknown_rule_warns_and_agent_is_written_without_it(
        self, tmp_path: Path
    ) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        _make_include_agent(src, "writer.md", "missing,style")
        dest = tmp_path / "dest"

        with patch("llm_prompts.install.log") as log:
            _install_agents([src], dest, rules=_rule_sources(prompts))

        log.assert_any_call(
            "warn", "Skipping unknown included rule 'missing' in writer.md"
        )
        content = (dest / "writer.md").read_text(encoding="utf-8")
        assert "Be terse." in content

    def test_rule_frontmatter_is_not_copied(self, tmp_path: Path) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(
            prompts,
            "style.md",
            "---\npaths:\n  - 'src/**'\n---\n# Style\n\nBe terse.\n",
        )
        src = tmp_path / "agents"
        _make_include_agent(src, "writer.md", "style")
        dest = tmp_path / "dest"

        _install_agents([src], dest, rules=_rule_sources(prompts))

        content = (dest / "writer.md").read_text(encoding="utf-8")
        assert "paths:" not in content
        assert "src/**" not in content
        assert "Be terse." in content

    def test_symlinked_dest_becomes_regular_file_without_touching_source(
        self, tmp_path: Path
    ) -> None:
        prompts = tmp_path / "prompts"
        _write_rule(prompts, "style.md", "# Style\n\nBe terse.\n")
        src = tmp_path / "agents"
        source = _make_include_agent(src, "writer.md", "style")
        original = source.read_bytes()
        dest = tmp_path / "dest"
        dest.mkdir()
        (dest / "writer.md").symlink_to(source)

        _install_agents([src], dest, rules=_rule_sources(prompts))

        assert not (dest / "writer.md").is_symlink()
        assert "Be terse." in (dest / "writer.md").read_text(encoding="utf-8")
        assert source.read_bytes() == original

    def test_collect_prefers_overlay_shared_rule_over_base(
        self, tmp_path: Path
    ) -> None:
        base = tmp_path / "base"
        overlay = tmp_path / "overlay"
        _write_rule(base, "style.md", "BASE\n")
        overlay_rule = _write_rule(overlay, "style.md", "OVERLAY\n")

        rules = _rule_sources(base, [overlay])

        assert rules.sources["style"] == (overlay_rule, False)
        assert rules.body("style") == "OVERLAY"

    def test_collect_excludes_skip_set_sources(self, tmp_path: Path) -> None:
        prompts = tmp_path / "prompts"
        skipped = _write_rule(prompts, "skipped.md", "SKIPPED\n")
        _write_rule(prompts, "kept.md", "KEPT\n")
        rules = _rule_sources(prompts, skip_set=frozenset({skipped.resolve()}))

        assert set(rules.sources) == {"kept"}

    def test_install_main_appends_overlay_rule_to_overlay_agent(
        self, tmp_path: Path
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        overlay = tmp_path / "overlay"
        _write_rule(overlay, "overlay-style.md", "# Overlay\n\nOverlay rule body.\n")
        _make_include_agent(
            overlay / "claude-code" / "agents", "overlay-writer.md", "overlay-style"
        )

        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths", return_value=[overlay]
            ),
        ):
            install_main(["claude-code"])

        installed = home / ".claude" / "agents" / "overlay-writer.md"
        assert not installed.is_symlink()
        assert "Overlay rule body." in installed.read_text(encoding="utf-8")


class TestMainOnlyAgent:
    @pytest.fixture
    def overlay(self, tmp_path: Path) -> Iterator[Path]:
        home = tmp_path / "home"
        home.mkdir()
        overlay = tmp_path / "overlay"
        with (
            patch("llm_prompts.install.Path.home", return_value=home),
            patch(
                "llm_prompts.install._discover_overlay_paths", return_value=[overlay]
            ),
            patch(
                "llm_prompts.size.guard._discover_overlay_paths",
                return_value=[overlay],
            ),
        ):
            yield overlay

    def test_edited_agent_with_rules_still_embeds_its_rule_bodies(
        self, overlay: Path, tmp_path: Path
    ) -> None:
        _write_rule(overlay, "style.md", "# Style\n\nBe terse.\n")
        agent = _make_include_agent(
            overlay / "claude-code" / "agents", "writer.md", "style"
        )

        install_main(["claude-code"], only=agent)

        content = (tmp_path / "home" / ".claude" / "agents" / "writer.md").read_text(
            encoding="utf-8"
        )
        assert "Be terse." in content
