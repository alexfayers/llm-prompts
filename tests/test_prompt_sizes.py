"""Tests for the prompt-size guard: thresholds/schedules and measurement."""

from __future__ import annotations

import json
from importlib.resources import files
from pathlib import Path
from unittest.mock import patch

import pytest

from llm_prompts.render.template import resolve_frontmatter, split_frontmatter
from llm_prompts.size.collection import _agent_bytes
from llm_prompts.size.guard import (
    ALLOWANCES_FILENAME,
    CHECKED_TARGETS,
    Artifact,
    CheckResult,
    Violation,
    _declared_allowances,
    check,
    check_source,
    evaluate,
    format_report,
    iter_artifacts,
    parked_state_lines,
)
from llm_prompts.size.limits import (
    AGENT_BASE_DESCRIPTION_MAX_CHARS,
    AGENT_DESCRIPTION_CHARS,
    ALWAYS_AGENT_FRONTMATTER_BYTES,
    ALWAYS_LOADED_METRICS,
    ALWAYS_RULE_BYTES,
    ALWAYS_SKILL_FRONTMATTER_BYTES,
    COLLECTION_BYTES,
    COLLECTION_SCHEDULE,
    COLLECTION_SHARE_BYTES,
    FINALS,
    FRONTMATTER_VALID,
    MAX_LINE_CHARS,
    NO_LAZY_CONTINUATIONS,
    NO_LONG_LINES,
    NO_UNSUBSTITUTED_PLACEHOLDERS,
    ON_DEMAND_AGENT_BODY_BYTES,
    ON_DEMAND_ROLE_RULE_BYTES,
    ON_DEMAND_SKILL_BODY_BYTES,
    ON_DEMAND_WORKFLOW_BYTES,
    PI_ROLE_PROMPT_BYTES,
    PROMPT_LINT,
    RULE_BYTES,
    RULE_LINES,
    SCHEDULES,
    SKILL_BODY_BYTES,
    SKILL_DESCRIPTION_CHARS,
    START_BYTES,
    TEMPLATE_RENDERS,
    UNITS,
    WORKFLOW_BYTES,
    WORKFLOW_LINES,
    WORST_CASE_ON_DEMAND_METRICS,
    CollectionSchedule,
    CollectionStep,
    Schedule,
    ScheduleStep,
)
from llm_prompts.size.prompt_lint import MAX_SENTENCE_WORDS


class TestFinalsAndUnits:
    def test_every_numeric_metric_has_a_final(self) -> None:
        for metric in (
            RULE_LINES,
            RULE_BYTES,
            SKILL_BODY_BYTES,
            WORKFLOW_BYTES,
            WORKFLOW_LINES,
            SKILL_DESCRIPTION_CHARS,
            AGENT_DESCRIPTION_CHARS,
        ):
            assert metric in FINALS
            assert metric in UNITS

    def test_agent_base_description_budget_derived_from_suffix(self) -> None:
        # 200 - len(" [sonnet, medium effort]") == 176, the longest real
        # model/effort combination `_apply_variant_frontmatter` can append.
        assert AGENT_BASE_DESCRIPTION_MAX_CHARS == 176


class TestResolveFrontmatter:
    def test_plain_single_line_values_pass_through(self) -> None:
        split = split_frontmatter("---\nname: worker\ndescription: A thing\n---\n")
        assert split is not None
        lines, _ = split
        assert resolve_frontmatter(lines) == {
            "name": "worker",
            "description": "A thing",
        }

    def test_folds_block_scalar_with_spaces(self) -> None:
        content = "---\ndescription: >-\n  First line.\n  Second line.\n---\n"
        split = split_frontmatter(content)
        assert split is not None
        lines, _ = split
        assert resolve_frontmatter(lines) == {"description": "First line. Second line."}

    def test_literal_block_scalar_keeps_newlines(self) -> None:
        content = "---\nnotes: |\n  First line.\n  Second line.\n---\n"
        split = split_frontmatter(content)
        assert split is not None
        lines, _ = split
        assert resolve_frontmatter(lines) == {"notes": "First line.\nSecond line."}

    def test_block_scalar_followed_by_another_key(self) -> None:
        content = "---\ndescription: >-\n  Folded text.\ndisallowedTools: Agent\n---\n"
        split = split_frontmatter(content)
        assert split is not None
        lines, _ = split
        assert resolve_frontmatter(lines) == {
            "description": "Folded text.",
            "disallowedTools": "Agent",
        }

    def test_folded_description_matches_real_yaml_parsing(self) -> None:
        import yaml

        content = (
            "---\n"
            "name: architect\n"
            "description: >-\n"
            "  Opus sub-lead for the pipeline described in agent-teams.md.\n"
            "  Reach for this subagent type when a task needs research, then\n"
            "  design, then several independent edits.\n"
            "disallowedTools: Agent\n"
            "---\n"
        )
        split = split_frontmatter(content)
        assert split is not None
        lines, _ = split
        resolved = resolve_frontmatter(lines)
        assert resolved is not None
        assert (
            resolved["description"] == yaml.safe_load("\n".join(lines))["description"]
        )

    def test_corrupted_indicator_with_trailing_suffix_is_malformed(self) -> None:
        lines = [
            "description: >- [opus, medium effort]",
            "  Body line.",
        ]
        assert resolve_frontmatter(lines) is None


class TestScheduleStepLookup:
    def test_returns_none_when_schedule_not_engaged(self) -> None:
        schedule = Schedule(
            steps=(ScheduleStep("W2", 100, frozenset({"a.md"})),),
        )
        assert schedule.active_threshold_for("a.md") is None

    def test_returns_threshold_for_gated_name(self) -> None:
        schedule = Schedule(
            steps=(ScheduleStep("W2", 100, frozenset({"a.md"})),),
            active_step="W2",
        )
        assert schedule.active_threshold_for("a.md") == 100

    def test_returns_none_for_ungated_name(self) -> None:
        schedule = Schedule(
            steps=(ScheduleStep("W2", 100, frozenset({"a.md"})),),
            active_step="W2",
        )
        assert schedule.active_threshold_for("b.md") is None

    def test_returns_none_when_active_step_gates_a_different_name_only(
        self,
    ) -> None:
        schedule = Schedule(
            steps=(
                ScheduleStep("W2", 100, frozenset({"a.md"})),
                ScheduleStep("W3", 50, frozenset({"b.md"})),
            ),
            active_step="W2",
        )
        assert schedule.active_threshold_for("b.md") is None


class TestScheduleAllowsMultiStepMembership:
    def test_a_name_can_appear_in_more_than_one_step(self) -> None:
        schedule = SCHEDULES[RULE_BYTES]
        names_by_step = {step.name: step.files for step in schedule.steps}
        multi_step_names = {
            name
            for name in frozenset.union(*names_by_step.values())
            if sum(name in files for files in names_by_step.values()) > 1
        }
        assert multi_step_names, "expected at least one multi-step artifact"

    def test_coding_and_memory_each_need_more_than_one_pass(self) -> None:
        schedule = SCHEDULES[RULE_BYTES]
        for name in ("coding.md", "memory.md"):
            step_count = sum(name in step.files for step in schedule.steps)
            assert step_count > 1, f"{name} should appear in more than one step"


class TestCollectionSchedule:
    def test_active_threshold_returns_active_step_value(self) -> None:
        schedule = CollectionSchedule(
            steps=(CollectionStep("open", 200), CollectionStep("W1", 100)),
            active_step="open",
        )
        assert schedule.active_threshold() == 200

    def test_unknown_active_step_raises(self) -> None:
        schedule = CollectionSchedule(
            steps=(CollectionStep("open", 200),), active_step="missing"
        )
        with pytest.raises(KeyError):
            schedule.active_threshold()

    def test_module_collection_schedule_active_step_is_a_known_step(self) -> None:
        assert COLLECTION_SCHEDULE.active_threshold() == 425_000


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _make_prompts_tree(
    root: Path, *, targets: tuple[str, ...] = ("claude-code",)
) -> None:
    """Build a minimal synthetic prompts tree exercising every artifact kind."""
    for target in targets:
        _write(root / target / "vars.json", json.dumps({"AGENT": target}))

    _write(
        root / "shared" / "rules" / "shared-rule.md",
        "# Shared rule\n\nUses {{AGENT}} here.\n",
    )
    _write(
        root / "claude-code" / "rules" / "agent-only.md",
        "# Agent-only rule\n\nCarried through verbatim.\n",
    )
    _write(
        root / "shared" / "workflows" / "flow.md",
        "# Flow\n\nDoes a thing.\n",
    )
    _write(
        root / "shared" / "skills" / "demo" / "SKILL.md",
        "---\nname: demo\ndescription: A demo skill.\n---\n\nFor {{AGENT}}.\n",
    )
    _write(
        root / "claude-code" / "agents" / "worker.md",
        "---\nname: worker\ndescription: Does mechanical things.\n"
        "generate_variants: sonnet-low\n---\n\nBody.\n",
    )
    _write(
        root / "claude-code" / "agents" / "plain.md",
        "---\nname: plain\ndescription: A plain agent.\n---\n\nBody.\n",
    )


class TestIterArtifactsDispatch:
    def test_shared_rule_is_rendered_agent_specific_rule_is_linked(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        by_name = {a.dest_name: a for a in artifacts if a.metric == RULE_BYTES}
        shared_content = "# Shared rule\n\nUses claude-code here.\n"
        agent_content = "# Agent-only rule\n\nCarried through verbatim.\n"
        assert by_name["shared-rule.md"].value == len(shared_content.encode())
        assert by_name["agent-only.md"].value == len(agent_content.encode())

    def test_skill_description_and_body_measured_after_substitution(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        desc = next(
            a
            for a in artifacts
            if a.metric == SKILL_DESCRIPTION_CHARS and a.dest_name == "demo"
        )
        assert desc.value == len("A demo skill.")
        body = next(
            a
            for a in artifacts
            if a.metric == SKILL_BODY_BYTES and a.dest_name == "demo"
        )
        assert body.value == len(b"For claude-code.\n")

    def test_generated_variant_and_plain_agent_both_measured(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        agent_names = {
            a.dest_name for a in artifacts if a.metric == AGENT_DESCRIPTION_CHARS
        }
        assert "worker-sonnet-low.md" in agent_names
        assert "plain.md" in agent_names
        assert "worker.md" not in agent_names

    def test_workflows_measured_only_for_targets_that_install_them(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=("claude-code", "pi"))
        workflow_metrics = {WORKFLOW_BYTES, WORKFLOW_LINES}

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code", "pi")))

        assert {a.target for a in artifacts if a.metric in workflow_metrics} == {"pi"}

    def test_frontmatter_and_placeholder_checks_pass_for_clean_content(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        assert all(
            a.value is True
            for a in artifacts
            if a.metric in (FRONTMATTER_VALID, NO_UNSUBSTITUTED_PLACEHOLDERS)
        )

    def test_agent_specific_placeholder_leak_fails_no_unsubstituted_placeholders(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / "claude-code" / "rules" / "agent-only.md",
            "# Agent-only rule\n\nNever substituted: {{AGENT}}.\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        leaked = [
            a
            for a in artifacts
            if a.metric == NO_UNSUBSTITUTED_PLACEHOLDERS
            and a.dest_name == "agent-only.md"
        ]
        assert leaked == [
            Artifact(
                NO_UNSUBSTITUTED_PLACEHOLDERS,
                "claude-code",
                "agent-only.md",
                False,
                leaked[0].source,
                names=("AGENT",),
            )
        ]

    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            ("x" * MAX_LINE_CHARS, True),
            ("x" * (MAX_LINE_CHARS + 1), False),
            ("```\n" + "x" * (MAX_LINE_CHARS + 1) + "\n```", True),
            ("~~~\n" + "x" * (MAX_LINE_CHARS + 1) + "\n~~~", True),
            ("````\n```\n" + "x" * (MAX_LINE_CHARS + 1) + "\n````", True),
            ("    ~~~\n" + "x" * (MAX_LINE_CHARS + 1), False),
            ("\t~~~\n" + "x" * (MAX_LINE_CHARS + 1), False),
            (
                "  - Item\n\n      ~~~\n      "
                + "x" * (MAX_LINE_CHARS + 1)
                + "\n      ~~~",
                True,
            ),
            ("- Item\n\n  ~~~\ncode\n\n" + "x" * (MAX_LINE_CHARS + 1), False),
            ("| " + "x" * MAX_LINE_CHARS + " |", True),
        ],
    )
    def test_no_long_lines_skips_fenced_and_table_lines(
        self, tmp_path: Path, line: str, expected: bool
    ) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / "claude-code" / "rules" / "agent-only.md",
            f"# Agent-only rule\n\n{line}\n",
        )
        _write(tmp_path / "shared" / "skills" / "demo" / "part.md", f"{line}\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        failed = {v.dest_name for v in evaluate(artifacts) if v.metric == NO_LONG_LINES}
        assert ("agent-only.md" not in failed) is expected
        assert ("demo/part.md" not in failed) is expected

    @pytest.mark.parametrize("kind", ["pi", "shared", "claude-code"])
    def test_pi_agent_source_lines_measured(self, tmp_path: Path, kind: str) -> None:
        _make_prompts_tree(tmp_path, targets=("pi",))
        source = tmp_path / kind / "agents" / "PiOnly.md"
        content = "---\nname: PiOnly\n---\n\n- Item\nLazy continuation.\n"
        _write(source, content)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("pi",)))
            result = check_source(source, content, targets=("pi",))

        for violations in (evaluate(artifacts), result.violations):
            assert [
                (v.metric, v.dest_name, v.lines)
                for v in violations
                if v.metric in (NO_LONG_LINES, NO_LAZY_CONTINUATIONS)
            ] == [(NO_LAZY_CONTINUATIONS, "PiOnly.md", (6,))]

    def test_no_long_lines_skips_frontmatter(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / "shared" / "skills" / "demo" / "SKILL.md",
            f"---\nname: demo\ndescription: {'x' * MAX_LINE_CHARS}\n---\n\nBody.\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        assert not [v for v in evaluate(artifacts) if v.metric == NO_LONG_LINES]

    def test_no_long_lines_skips_other_packages_roots(self, tmp_path: Path) -> None:
        own = tmp_path / "own"
        overlay = tmp_path / "overlay"
        _make_prompts_tree(own)
        _write(
            overlay / "shared" / "rules" / "long.md",
            "x" * (MAX_LINE_CHARS + 1) + "\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=own):
            artifacts = list(iter_artifacts([own, overlay], targets=("claude-code",)))

        dest_names = {a.dest_name for a in artifacts}
        assert "long.md" in dest_names
        assert not any(
            a.metric == NO_LONG_LINES and a.dest_name == "long.md" for a in artifacts
        )

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            (
                "x" * (MAX_LINE_CHARS + 1) + "\n",
                [(NO_LONG_LINES, MAX_LINE_CHARS + 1, (3,))],
            ),
            (
                "```\n"
                + "x" * (MAX_LINE_CHARS + 1)
                + "\n```\n\n"
                + "x" * (MAX_LINE_CHARS + 1)
                + "\n",
                [(NO_LONG_LINES, MAX_LINE_CHARS + 1, (7,))],
            ),
            ("{{AGENT}}" * (MAX_LINE_CHARS // len("{{AGENT}}")) + "\n", []),
            ("- Item\nLazy continuation.\n", [(NO_LAZY_CONTINUATIONS, 1, (4,))]),
            (
                "1. Item\n   - Nested\nLazy continuation.\n",
                [(NO_LAZY_CONTINUATIONS, 1, (5,))],
            ),
            ("- A\nLazy.\n- B\nLazy too.\n", [(NO_LAZY_CONTINUATIONS, 2, (4, 6))]),
            ("- Item\n  Indented continuation.\n", []),
            ("- Item\n\nParagraph.\n", []),
            ("- Item\n# Heading\n", []),
            ("- Item\n---\nParagraph.\n", []),
            ("- Item\n```\ncode\n```\n", []),
        ],
    )
    def test_check_source_measures_source_lines(
        self,
        tmp_path: Path,
        body: str,
        expected: list[tuple[str, int, tuple[int, ...]]],
    ) -> None:
        _make_prompts_tree(tmp_path)
        source = tmp_path / "shared" / "rules" / "shared-rule.md"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(
                source, "# Shared rule\n\n" + body, targets=("claude-code",)
            )

        assert [(v.metric, v.actual, v.lines) for v in result.violations] == expected

    @pytest.mark.parametrize(
        ("body", "expected"),
        [
            ("Do this; then that.\n", [(("semicolon",), (3,))]),
            ("Find the seam.\n", [(("banned-word",), (3,))]),
            ("Use an emdash \u2014 here.\n", [(("non-ascii",), (3,))]),
            ("It is probably fine.\n", [(("hedge",), (3,))]),
            ("We delve into it.\n", [(("ai-word",), (3,))]),
            ("Here's the thing: do it.\n", [(("staged-opener",), (3,))]),
            (
                " ".join(["word"] * (MAX_SENTENCE_WORDS + 1)) + ".\n",
                [(("long-sentence",), (3,))],
            ),
            (
                "Do this; then that.\n\nIt is probably fine.\n",
                [(("hedge", "semicolon"), (3, 5))],
            ),
            (" ".join(["word"] * MAX_SENTENCE_WORDS) + ".\n", []),
            (
                " ".join(["word"] * MAX_SENTENCE_WORDS)
                + '{% if "a" %}word{% endif %}.\n',
                [(("long-sentence",), (3,))],
            ),
            (
                " ".join(["word"] * MAX_SENTENCE_WORDS)
                + "\nand one more.\nNext sentence.\n",
                [(("long-sentence",), (3,))],
            ),
            ("Short one.\n" + " ".join(["word"] * MAX_SENTENCE_WORDS) + ".\n", []),
            ("- " + " ".join(["word"] * MAX_SENTENCE_WORDS) + "\n- more\n", []),
            (" ".join(["word"] * MAX_SENTENCE_WORDS) + "\n\nmore.\n", []),
            (" ".join(["word"] * MAX_SENTENCE_WORDS) + "\n# Heading\n", []),
            (
                " ".join(["word"] * (MAX_SENTENCE_WORDS // 2 + 1))
                + ' "Stop. Now"\n'
                + " ".join(["word"] * (MAX_SENTENCE_WORDS // 2 + 1))
                + ".\n",
                [(("long-sentence",), (3,))],
            ),
            *(
                (
                    " ".join(["word"] * (MAX_SENTENCE_WORDS // 2 + 1))
                    + gap
                    + " ".join(["word"] * (MAX_SENTENCE_WORDS // 2 + 1))
                    + ".\n",
                    [(("long-sentence",), (3,))],
                )
                for gap in (' {% if "a. b" %}x{% endif %} ', " e.g.\n", " E.g. ")
            ),
            *(
                (
                    opener
                    + " ".join(["word"] * (MAX_SENTENCE_WORDS // 2 + 1))
                    + closer
                    + " ".join(["word"] * (MAX_SENTENCE_WORDS // 2 + 1))
                    + ".\n",
                    [],
                )
                for opener, closer in (("**", ".** "), ("[", ".](https://x.test) "))
            ),
            ("Use the `a; b` form.\n", []),
            ('Never say "maybe" here.\n', []),
            ("```\na; b\n```\n", []),
            ("Run {{ 'a; b' }} now.\n", []),
            ("See [the page](https://x.test/a;b).\n", []),
        ],
    )
    def test_check_source_lints_prose(
        self,
        tmp_path: Path,
        body: str,
        expected: list[tuple[tuple[str, ...], tuple[int, ...]]],
    ) -> None:
        _make_prompts_tree(tmp_path)
        source = tmp_path / "shared" / "rules" / "shared-rule.md"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(
                source, "# Shared rule\n\n" + body, targets=("claude-code",)
            )

        assert [
            (v.names, v.lines) for v in result.violations if v.metric == PROMPT_LINT
        ] == expected

    def test_sentence_repeated_in_another_file_is_flagged(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        sentence = "Run the full suite before every commit and push it."
        _write(
            tmp_path / "shared" / "rules" / "other.md",
            f"# Other\n\n{sentence}\n",
        )
        source = tmp_path / "shared" / "rules" / "shared-rule.md"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(
                source,
                f"# Shared rule\n\nFirst.\n{sentence.replace(' push', chr(10) + 'push')}\n",
                targets=("claude-code",),
            )

        assert [
            (v.names, v.lines) for v in result.violations if v.metric == PROMPT_LINT
        ] == [(("repeated-sentence",), (4,))]

    @pytest.mark.parametrize(
        ("other", "text"),
        [
            ("other.md", "Run the suite."),
            ("other.md", "Run the `just` suite before every `git` commit."),
        ],
    )
    def test_short_or_per_agent_repeat_is_allowed(
        self, tmp_path: Path, other: str, text: str
    ) -> None:
        _make_prompts_tree(tmp_path)
        rules = tmp_path / "shared" / "rules"
        _write(rules / other, f"# Other\n\n{text}\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(
                rules / "shared-rule.md",
                f"# Shared rule\n\n{text}\n",
                targets=("claude-code",),
            )

        assert [v for v in result.violations if v.metric == PROMPT_LINT] == []

    def test_full_walk_flags_repeats_outside_copy_groups(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        sentence = "Run the full suite before every commit and push it.\n"
        _write(tmp_path / "shared" / "rules" / "a.md", "# A\n\n" + sentence)
        _write(tmp_path / "shared" / "workflows" / "b.md", "# B\n\n" + sentence)
        for agent in ("one", "two"):
            _write(
                tmp_path / "shared" / "agents" / f"{agent}.md",
                "Report the change to the lead and stop there now.\n",
            )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            violations = evaluate(iter_artifacts([tmp_path], targets=("claude-code",)))

        assert sorted(
            (v.dest_name, v.lines) for v in violations if v.metric == PROMPT_LINT
        ) == [("shared/rules/a.md", (3,)), ("shared/workflows/b.md", (3,))]

    def test_prompt_lint_report_names_the_checks(self) -> None:
        report = format_report(
            [
                Violation(
                    PROMPT_LINT,
                    "claude-code",
                    "shared-rule.md",
                    False,
                    True,
                    Path("shared-rule.md"),
                    (3,),
                    names=("semicolon",),
                )
            ]
        )

        assert "found semicolon at line 3" in report
        assert "reword the line" in report

    def test_workflow_bytes_and_lines_measured(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path, targets=("pi",))

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("pi",)))

        flow_bytes = next(
            a
            for a in artifacts
            if a.metric == WORKFLOW_BYTES and a.dest_name == "flow.md"
        )
        flow_lines = next(
            a
            for a in artifacts
            if a.metric == WORKFLOW_LINES and a.dest_name == "flow.md"
        )
        content = "# Flow\n\nDoes a thing.\n"
        assert flow_bytes.value == len(content.encode())
        assert flow_lines.value == len(content.splitlines())

    def test_scanning_multiple_roots_combines_their_artifacts(
        self, tmp_path: Path
    ) -> None:
        own_root = tmp_path / "own"
        first = tmp_path / "first"
        second = tmp_path / "second"
        _write(own_root / "claude-code" / "vars.json", json.dumps({"AGENT": "x"}))
        _write(first / "shared" / "rules" / "one.md", "# One\n")
        _write(second / "shared" / "rules" / "two.md", "# Two\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=own_root):
            names = {
                a.dest_name
                for a in iter_artifacts([first, second], targets=("claude-code",))
                if a.metric == RULE_BYTES
            }

        assert names == {"one.md", "two.md"}


class TestEvaluate:
    def test_artifact_within_final_passes(self) -> None:
        artifact = Artifact(RULE_BYTES, "claude-code", "ok.md", 5_000, Path("ok.md"))
        assert evaluate([artifact]) == []

    def test_artifact_exceeding_final_fails(self) -> None:
        artifact = Artifact(RULE_BYTES, "claude-code", "big.md", 5_001, Path("big.md"))
        violations = evaluate([artifact])
        assert violations == [
            Violation(RULE_BYTES, "claude-code", "big.md", 5_001, 5_000, Path("big.md"))
        ]

    def test_active_schedule_step_tightens_the_final(self) -> None:
        artifact = Artifact(RULE_BYTES, "claude-code", "a.md", 4_500, Path("a.md"))
        schedule = Schedule(
            steps=(ScheduleStep("W2", 4_000, frozenset({"a.md"})),),
            active_step="W2",
        )
        with patch.dict(SCHEDULES, {RULE_BYTES: schedule}):
            violations = evaluate([artifact])
        assert violations == [
            Violation(RULE_BYTES, "claude-code", "a.md", 4_500, 4_000, Path("a.md"))
        ]

    def test_bool_metric_false_is_a_violation(self) -> None:
        artifact = Artifact(
            FRONTMATTER_VALID, "claude-code", "bad.md", False, Path("bad.md")
        )
        violations = evaluate([artifact])
        assert violations == [
            Violation(
                FRONTMATTER_VALID, "claude-code", "bad.md", False, True, Path("bad.md")
            )
        ]

    def test_bool_metric_true_passes(self) -> None:
        artifact = Artifact(
            FRONTMATTER_VALID, "claude-code", "ok.md", True, Path("ok.md")
        )
        assert evaluate([artifact]) == []


class TestEvaluateWithAllowance:
    def test_allowance_above_final_lets_an_oversized_artifact_pass(self) -> None:
        artifact = Artifact(
            RULE_BYTES,
            "claude-code",
            "big.md",
            FINALS[RULE_BYTES] + 1,
            Path("big.md"),
            allowance=FINALS[RULE_BYTES] + 1_000,
        )
        assert evaluate([artifact]) == []

    def test_value_above_allowance_still_violates_with_allowance_as_threshold(
        self,
    ) -> None:
        artifact = Artifact(
            RULE_BYTES,
            "claude-code",
            "big.md",
            FINALS[RULE_BYTES] + 2_000,
            Path("big.md"),
            allowance=FINALS[RULE_BYTES] + 1_000,
        )
        violations = evaluate([artifact])
        assert violations == [
            Violation(
                RULE_BYTES,
                "claude-code",
                "big.md",
                FINALS[RULE_BYTES] + 2_000,
                FINALS[RULE_BYTES] + 1_000,
                Path("big.md"),
            )
        ]

    def test_allowance_replaces_active_schedule_step_ceiling(self) -> None:
        artifact = Artifact(
            RULE_BYTES,
            "claude-code",
            "a.md",
            4_500,
            Path("a.md"),
            allowance=5_000,
        )
        schedule = Schedule(
            steps=(ScheduleStep("W2", 4_000, frozenset({"a.md"})),),
            active_step="W2",
        )
        with patch.dict(SCHEDULES, {RULE_BYTES: schedule}):
            violations = evaluate([artifact])
        assert violations == []

    def test_allowance_below_final_tightens(self) -> None:
        artifact = Artifact(
            RULE_BYTES,
            "claude-code",
            "a.md",
            3_000,
            Path("a.md"),
            allowance=2_000,
        )
        violations = evaluate([artifact])
        assert violations == [
            Violation(RULE_BYTES, "claude-code", "a.md", 3_000, 2_000, Path("a.md"))
        ]


class TestFormatReport:
    def test_no_violations_reports_pass(self) -> None:
        assert format_report([]) == "All prompt-size checks passed."

    def test_violation_names_file_metric_actual_and_threshold(self) -> None:
        violation = Violation(
            RULE_BYTES, "claude-code", "big.md", 6_000, 5_000, Path("big.md")
        )
        report = format_report([violation])
        assert "big.md" in report
        assert "claude-code" in report
        assert "6000" in report
        assert "5000" in report
        assert UNITS[RULE_BYTES] in report


class TestCheck:
    def test_reports_no_violations_for_clean_synthetic_tree(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.passed is True
        assert result.violations == []
        assert result.report == "All prompt-size checks passed."

    @pytest.mark.parametrize(
        ("path", "dest_name"),
        [
            (("shared", "rules", "shared-rule.md"), "shared-rule.md"),
            (("shared", "skills", "demo", "SKILL.md"), "demo"),
        ],
    )
    def test_template_syntax_error_is_a_violation_not_a_crash(
        self, tmp_path: Path, path: tuple[str, ...], dest_name: str
    ) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path.joinpath(*path),
            "---\nname: demo\ndescription: Broken.\n---\n\n{% if AGENT %}\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.passed is False
        assert any(
            v.metric == TEMPLATE_RENDERS and v.dest_name == dest_name
            for v in result.violations
        )

    def test_oversized_artifact_fails_with_a_readable_report(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / "shared" / "rules" / "shared-rule.md",
            "# Shared rule\n\n" + ("x " * FINALS[RULE_BYTES]),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.passed is False
        assert any(
            v.metric == RULE_BYTES and v.dest_name == "shared-rule.md"
            for v in result.violations
        )
        assert "shared-rule.md" in result.report
        assert "compress, don't split" in result.report

    def test_long_line_report_names_its_length_line_and_wrap_fix(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / "shared" / "rules" / "shared-rule.md",
            "---\nroles: lead\n---\n\n# Shared rule\n\n"
            + "x" * (MAX_LINE_CHARS + 5)
            + "\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        expected = (
            f"[{NO_LONG_LINES}] shared-rule.md (claude-code): "
            f"actual {MAX_LINE_CHARS + 5} > threshold {MAX_LINE_CHARS} "
            f"{UNITS[NO_LONG_LINES]} at line 7 ("
        )
        assert expected in result.report
        assert UNITS[NO_LONG_LINES] == "chars"
        assert "wrap the line" in result.report
        assert "compress" not in result.report

    def test_scoping_roots_to_one_overlay_measures_only_its_files(
        self, tmp_path: Path
    ) -> None:
        own_root = tmp_path / "own"
        overlay_root = tmp_path / "overlay"
        _write(own_root / "claude-code" / "vars.json", json.dumps({"AGENT": "x"}))
        _write(own_root / "shared" / "rules" / "own.md", "# Own\n")
        _write(overlay_root / "shared" / "rules" / "overlay.md", "# Overlay\n")

        with patch("llm_prompts.size.guard._own_root_dir", return_value=own_root):
            names = {
                a.dest_name
                for a in iter_artifacts([overlay_root], targets=("claude-code",))
                if a.metric == RULE_BYTES
            }

        assert names == {"overlay.md"}


class TestCheckWiresCollectionMetric:
    def test_includes_a_collection_bytes_artifact_per_target(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=("claude-code", "kiro"))

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code", "kiro"))

        collection = {
            a.target: a.value for a in result.artifacts if a.metric == COLLECTION_BYTES
        }
        assert set(collection) == {"claude-code", "kiro"}
        assert all(isinstance(v, int) and v > 0 for v in collection.values())

    def test_small_synthetic_tree_passes_the_open_step_ceiling(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.passed is True
        assert not any(v.metric == COLLECTION_BYTES for v in result.violations)


class TestCollectionSplitsAlwaysLoadedFromOnDemand:
    @staticmethod
    def _measure(tmp_path: Path) -> dict[tuple[str, str], int]:
        targets = ("claude-code", "kiro")
        _make_prompts_tree(tmp_path, targets=targets)
        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=targets)
        return {(a.metric, a.target): int(a.value) for a in result.artifacts}

    def test_start_is_the_always_loaded_parts(self, tmp_path: Path) -> None:
        measured = self._measure(tmp_path)

        for target in ("claude-code", "kiro"):
            assert measured[(START_BYTES, target)] == sum(
                measured[(metric, target)] for metric in ALWAYS_LOADED_METRICS
            )

    def test_collection_is_start_plus_skill_bodies_and_workflows_never_agent_bodies(
        self, tmp_path: Path
    ) -> None:
        measured = self._measure(tmp_path)

        for target in ("claude-code", "kiro"):
            assert measured[(COLLECTION_BYTES, target)] == measured[
                (START_BYTES, target)
            ] + sum(
                measured[(metric, target)] for metric in WORST_CASE_ON_DEMAND_METRICS
            )
        assert measured[(ON_DEMAND_AGENT_BODY_BYTES, "claude-code")] > 0

    def test_a_skill_loads_its_frontmatter_always_and_its_body_on_demand(
        self, tmp_path: Path
    ) -> None:
        measured = self._measure(tmp_path)

        frontmatter = "---\nname: demo\ndescription: A demo skill.\n---\n"
        assert measured[(ALWAYS_SKILL_FRONTMATTER_BYTES, "kiro")] == len(frontmatter)
        assert measured[(ON_DEMAND_SKILL_BODY_BYTES, "kiro")] == len("\nFor kiro.\n")

    def test_a_skill_part_loads_on_demand_with_its_skill_body(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=("kiro",))
        _write(tmp_path / "shared" / "skills" / "demo" / "part.md", "Part text.\n")
        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("kiro",))

        measured = {a.metric: int(a.value) for a in result.artifacts}
        assert measured[ON_DEMAND_SKILL_BODY_BYTES] == len("\nFor kiro.\n") + len(
            "Part text.\n"
        )

    def test_an_overlay_skill_still_loads_the_parts_of_the_skill_it_overrides(
        self, tmp_path: Path
    ) -> None:
        overlay = tmp_path / "overlay"
        _make_prompts_tree(tmp_path, targets=("kiro",))
        _write(tmp_path / "shared" / "skills" / "demo" / "base.md", "Base part.\n")
        _write(
            overlay / "shared" / "skills" / "demo" / "SKILL.md",
            "---\nname: demo\ndescription: A demo skill.\n---\n\nOverlay.\n",
        )
        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path, overlay], targets=("kiro",))

        measured = {a.metric: int(a.value) for a in result.artifacts}
        assert measured[ON_DEMAND_SKILL_BODY_BYTES] == len("\nOverlay.\n") + len(
            "Base part.\n"
        )

    def test_an_overlay_part_without_a_skill_md_loads_with_the_skill_it_extends(
        self, tmp_path: Path
    ) -> None:
        overlay = tmp_path / "overlay"
        _make_prompts_tree(tmp_path, targets=("kiro",))
        _write(overlay / "shared" / "skills" / "demo" / "extra.md", "Extra part.\n")
        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path, overlay], targets=("kiro",))

        measured = {a.metric: int(a.value) for a in result.artifacts}
        assert measured[ON_DEMAND_SKILL_BODY_BYTES] == len("\nFor kiro.\n") + len(
            "Extra part.\n"
        )

    def test_an_agent_loads_its_frontmatter_always_and_its_body_on_demand(
        self, tmp_path: Path
    ) -> None:
        measured = self._measure(tmp_path)

        assert measured[(ALWAYS_AGENT_FRONTMATTER_BYTES, "claude-code")] > 0
        assert measured[(ON_DEMAND_AGENT_BODY_BYTES, "claude-code")] > 0
        assert measured[(ALWAYS_AGENT_FRONTMATTER_BYTES, "kiro")] == 0
        assert measured[(ON_DEMAND_AGENT_BODY_BYTES, "kiro")] == 0

    def test_rules_load_always_and_workflows_on_demand(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        with (
            patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path),
            patch(
                "llm_prompts.size.collection.content_subdirs",
                return_value=["rules", "workflows"],
            ),
        ):
            result = check([tmp_path], targets=("claude-code",))

        measured = {a.metric: int(a.value) for a in result.artifacts}
        assert measured[ALWAYS_RULE_BYTES] > 0
        assert measured[ON_DEMAND_WORKFLOW_BYTES] == len("# Flow\n\nDoes a thing.\n")


class TestDeclaredAllowances:
    def test_absent_file_leaves_allowance_none(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        assert all(a.allowance is None for a in artifacts)

    def test_declaration_attaches_to_named_artifact_only(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({SKILL_BODY_BYTES: {"demo": 9_000}}),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        by_metric_name = {(a.metric, a.dest_name): a for a in artifacts}
        assert by_metric_name[(SKILL_BODY_BYTES, "demo")].allowance == 9_000
        assert by_metric_name[(SKILL_DESCRIPTION_CHARS, "demo")].allowance is None
        other_skill_bodies = [
            a
            for a in artifacts
            if a.metric == SKILL_BODY_BYTES and a.dest_name != "demo"
        ]
        assert all(a.allowance is None for a in other_skill_bodies)

    def test_declaration_applies_across_every_checked_target(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=CHECKED_TARGETS)
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"shared-rule.md": 4_000}}),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=CHECKED_TARGETS))

        rule_bytes = [
            a
            for a in artifacts
            if a.metric == RULE_BYTES and a.dest_name == "shared-rule.md"
        ]
        assert {a.target for a in rule_bytes} == set(CHECKED_TARGETS)
        assert all(a.allowance == 4_000 for a in rule_bytes)

    def test_bool_metric_key_is_rejected_and_carries_no_allowance(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({FRONTMATTER_VALID: {"demo": 1}}),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            allowances, errors = _declared_allowances(tmp_path)
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        assert FRONTMATTER_VALID not in allowances
        assert errors
        assert all(
            a.allowance is None for a in artifacts if a.metric == FRONTMATTER_VALID
        )


class TestAllowanceScoping:
    def test_one_overlay_cannot_raise_another_overlays_limit(
        self, tmp_path: Path
    ) -> None:
        own_root = tmp_path / "own"
        overlay_a = tmp_path / "a"
        overlay_b = tmp_path / "b"
        _write(own_root / "claude-code" / "vars.json", json.dumps({}))
        _write(
            overlay_a / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"shared-rule.md": 50_000}}),
        )
        _write(overlay_a / "shared" / "rules" / "unrelated.md", "# Unrelated\n")
        _write(
            overlay_b / "shared" / "rules" / "shared-rule.md",
            "# Shared\n\n" + ("x " * FINALS[RULE_BYTES]),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=own_root):
            artifacts = list(
                iter_artifacts([overlay_a, overlay_b], targets=("claude-code",))
            )
            violations = evaluate(artifacts)

        b_artifact = next(
            a
            for a in artifacts
            if a.metric == RULE_BYTES and a.dest_name == "shared-rule.md"
        )
        assert b_artifact.allowance is None
        assert any(
            v.metric == RULE_BYTES and v.dest_name == "shared-rule.md"
            for v in violations
        )

    def test_one_overlay_cannot_raise_a_core_artifacts_limit(
        self, tmp_path: Path
    ) -> None:
        own_root = tmp_path / "own"
        overlay_root = tmp_path / "overlay"
        _write(own_root / "claude-code" / "vars.json", json.dumps({}))
        _write(
            own_root / "shared" / "rules" / "core.md",
            "# Core\n\n" + ("x " * FINALS[RULE_BYTES]),
        )
        _write(
            overlay_root / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"core.md": 50_000}}),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=own_root):
            artifacts = list(
                iter_artifacts([own_root, overlay_root], targets=("claude-code",))
            )
            violations = evaluate(artifacts)

        core_artifact = next(
            a for a in artifacts if a.metric == RULE_BYTES and a.dest_name == "core.md"
        )
        assert core_artifact.allowance is None
        assert any(
            v.metric == RULE_BYTES and v.dest_name == "core.md" for v in violations
        )

    def test_shipped_package_declares_no_allowances(self) -> None:
        from importlib.resources import files

        own_root = Path(str(files("llm_prompts") / "prompts"))
        assert not (own_root / ALLOWANCES_FILENAME).exists()


class TestDeclarationErrors:
    @pytest.mark.parametrize(
        "metric", ["not_a_metric", NO_LONG_LINES, NO_LAZY_CONTINUATIONS]
    )
    def test_undeclarable_metric_key_is_reported(
        self, tmp_path: Path, metric: str
    ) -> None:
        path = _write(tmp_path / ALLOWANCES_FILENAME, json.dumps({metric: {"a": 1}}))

        allowances, errors = _declared_allowances(tmp_path)

        assert allowances == {}
        assert any(metric in e and str(path) in e for e in errors)

    def test_collection_share_metric_is_accepted(self, tmp_path: Path) -> None:
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({COLLECTION_SHARE_BYTES: {"external-skill": 1_000}}),
        )

        allowances, errors = _declared_allowances(tmp_path)

        assert allowances == {COLLECTION_SHARE_BYTES: {"external-skill": 1_000}}
        assert errors == []

    @pytest.mark.parametrize("bad_value", ["x", -1, 0, True])
    def test_non_positive_or_non_integer_value_is_rejected(
        self, tmp_path: Path, bad_value: object
    ) -> None:
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"a.md": bad_value}}),
        )

        allowances, errors = _declared_allowances(tmp_path)

        assert allowances == {}
        assert errors

    def test_unparseable_json_is_reported_not_raised(self, tmp_path: Path) -> None:
        path = _write(tmp_path / ALLOWANCES_FILENAME, "{not json")

        allowances, errors = _declared_allowances(tmp_path)

        assert allowances == {}
        assert any(str(path) in e for e in errors)

    def test_declaration_error_fails_the_check_naming_metric_and_file(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        path = _write(
            tmp_path / ALLOWANCES_FILENAME, json.dumps({"not_a_metric": {"a": 1}})
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.passed is False
        assert result.declaration_errors
        assert any(
            "not_a_metric" in e and str(path) in e for e in result.declaration_errors
        )


class TestStaleAllowances:
    def test_allowance_for_unmeasured_name_is_reported_but_check_passes(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        path = _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"nonexistent.md": 1_000}}),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.passed is True
        assert any(
            "nonexistent.md" in line and str(path) in line for line in result.stale
        )

    def test_allowance_for_measured_name_is_not_stale(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"shared-rule.md": 1_000}}),
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("claude-code",))

        assert result.stale == []


class TestCollectionShareCredit:
    @staticmethod
    def _check(own: Path, *overlays: Path) -> CheckResult:
        with patch("llm_prompts.size.guard._own_root_dir", return_value=own):
            return check([own, *overlays], targets=("pi",))

    def _cap_own_collection(self, own: Path, room: int = 0) -> int:
        _make_prompts_tree(own, targets=("pi",))
        (current,) = (
            a.value for a in self._check(own).artifacts if a.metric == COLLECTION_BYTES
        )
        _write(
            own / ALLOWANCES_FILENAME,
            json.dumps({COLLECTION_BYTES: {"pi": current + room}}),
        )
        return int(current) + room

    def test_declared_workflow_bytes_raise_the_collection_ceiling(
        self, tmp_path: Path
    ) -> None:
        own, overlay = tmp_path / "own", tmp_path / "overlay"
        cap = self._cap_own_collection(own)
        workflow = "# External\n\n" + "x" * 1_000 + "\n"
        _write(overlay / "shared" / "workflows" / "external-workflow.md", workflow)
        _write(
            overlay / ALLOWANCES_FILENAME,
            json.dumps(
                {
                    COLLECTION_SHARE_BYTES: {
                        "workflows/external-workflow.md": len(workflow)
                    }
                }
            ),
        )

        result = self._check(own, overlay)

        (collection,) = (a for a in result.artifacts if a.metric == COLLECTION_BYTES)
        assert collection.allowance == cap + len(workflow)
        assert result.violations == []
        assert result.stale == []

    def test_an_owned_skill_is_credited_only_with_its_roots_own_files(
        self, tmp_path: Path
    ) -> None:
        own, overlay = tmp_path / "own", tmp_path / "overlay"
        _make_prompts_tree(own, targets=("pi",))
        _write(own / "shared" / "skills" / "external-skill" / "base.md", "Base.\n")
        skill_md = "---\nname: external-skill\ndescription: External.\n---\n\nBody.\n"
        _write(overlay / "shared" / "skills" / "external-skill" / "SKILL.md", skill_md)
        _write(overlay / "shared" / "skills" / "external-skill" / "own.md", "Own.\n")
        _write(
            overlay / ALLOWANCES_FILENAME,
            json.dumps({COLLECTION_SHARE_BYTES: {"skills/external-skill": 10_000}}),
        )

        (credit,) = (
            a
            for a in self._check(own, overlay).artifacts
            if a.metric == COLLECTION_SHARE_BYTES
        )

        assert credit.value == len(skill_md) + len("Own.\n")

    def test_the_base_package_gets_no_credit_for_its_own_files(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=("pi",))
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({COLLECTION_SHARE_BYTES: {"workflows/flow.md": 1_000}}),
        )

        result = self._check(tmp_path)

        assert not any(a.metric == COLLECTION_SHARE_BYTES for a in result.artifacts)
        assert any("flow.md" in line for line in result.stale)

    def test_a_skill_is_credited_apart_from_a_same_named_workflow(
        self, tmp_path: Path
    ) -> None:
        own, overlay = tmp_path / "own", tmp_path / "overlay"
        _make_prompts_tree(own, targets=("pi",))
        _write(overlay / "shared" / "workflows" / "foo.md", "# Foo\n")
        skill_md = "---\nname: foo.md\ndescription: Foo.\n---\n\nBody.\n"
        _write(overlay / "shared" / "skills" / "foo.md" / "SKILL.md", skill_md)
        _write(
            overlay / ALLOWANCES_FILENAME,
            json.dumps({COLLECTION_SHARE_BYTES: {"skills/foo.md": 10_000}}),
        )

        (credit,) = (
            a
            for a in self._check(own, overlay).artifacts
            if a.metric == COLLECTION_SHARE_BYTES
        )

        assert credit.value == len(skill_md)

    @pytest.mark.parametrize(
        ("growth", "violations"), [(50, []), (150, [COLLECTION_BYTES])]
    )
    def test_growth_past_the_declared_bytes_uses_the_remaining_room(
        self, tmp_path: Path, growth: int, violations: list[str]
    ) -> None:
        own, overlay = tmp_path / "own", tmp_path / "overlay"
        self._cap_own_collection(own, room=100)
        workflow = "# External\n\n" + "x" * 1_000 + "\n"
        _write(
            overlay / "shared" / "workflows" / "external-workflow.md",
            workflow + "y" * growth,
        )
        _write(
            overlay / ALLOWANCES_FILENAME,
            json.dumps(
                {
                    COLLECTION_SHARE_BYTES: {
                        "workflows/external-workflow.md": len(workflow)
                    }
                }
            ),
        )

        result = self._check(own, overlay)

        assert [v.metric for v in result.violations] == violations

    def test_without_declarations_the_collection_has_no_allowance_or_credit(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=("pi",))

        artifacts = self._check(tmp_path).artifacts

        (collection,) = (a for a in artifacts if a.metric == COLLECTION_BYTES)
        assert collection.allowance is None
        assert not any(a.metric == COLLECTION_SHARE_BYTES for a in artifacts)

    def test_a_rule_gets_no_credit(self, tmp_path: Path) -> None:
        own, overlay = tmp_path / "own", tmp_path / "overlay"
        self._cap_own_collection(own)
        rule = "# External\n\n" + "x" * 1_000 + "\n"
        _write(overlay / "shared" / "rules" / "external-rule.md", rule)
        _write(
            overlay / ALLOWANCES_FILENAME,
            json.dumps({COLLECTION_SHARE_BYTES: {"rules/external-rule.md": len(rule)}}),
        )

        result = self._check(own, overlay)

        assert [v.metric for v in result.violations] == [COLLECTION_BYTES]
        assert not any(a.metric == COLLECTION_SHARE_BYTES for a in result.artifacts)

    def test_a_shadowed_declaration_gets_no_credit_and_is_stale(
        self, tmp_path: Path
    ) -> None:
        own, winner, shadowed = (tmp_path / n for n in ("own", "winner", "shadowed"))
        _make_prompts_tree(own, targets=("pi",))
        for overlay in (winner, shadowed):
            _write(overlay / "shared" / "workflows" / "external-workflow.md", "# Ext\n")
        path = _write(
            shadowed / ALLOWANCES_FILENAME,
            json.dumps(
                {COLLECTION_SHARE_BYTES: {"workflows/external-workflow.md": 1_000}}
            ),
        )

        result = self._check(own, winner, shadowed)

        assert not any(a.metric == COLLECTION_SHARE_BYTES for a in result.artifacts)
        assert any(
            "external-workflow.md" in line and str(path) in line
            for line in result.stale
        )


class TestParkedStateLines:
    def test_no_artifacts_over_final_reports_nothing(self) -> None:
        artifact = Artifact(RULE_BYTES, "claude-code", "a.md", 10, Path("a.md"))
        assert parked_state_lines([artifact]) == []

    def test_over_final_artifacts_grouped_by_metric(self) -> None:
        final = FINALS[RULE_BYTES]
        artifacts = [
            Artifact(RULE_BYTES, "claude-code", "a.md", final + 100, Path("a.md")),
            Artifact(RULE_BYTES, "claude-code", "b.md", final + 5_000, Path("b.md")),
        ]
        lines = parked_state_lines(artifacts)
        assert len(lines) == 1
        assert f"current {final + 5_000:,}" in lines[0]
        assert f"final {final:,}" in lines[0]
        assert "2 files awaiting compression" in lines[0]

    def test_artifact_with_a_covering_allowance_is_not_parked(self) -> None:
        final = FINALS[RULE_BYTES]
        artifact = Artifact(
            RULE_BYTES,
            "claude-code",
            "a.md",
            final + 100,
            Path("a.md"),
            allowance=final + 1_000,
        )
        assert parked_state_lines([artifact]) == []


class TestParkedStateReportsTheCollectionTotal:
    def _artifact(
        self, target: str, value: int, allowance: int | None = None
    ) -> Artifact:
        return Artifact(
            COLLECTION_BYTES, target, target, value, Path("prompts"), allowance
        )

    def test_collection_total_reports_against_the_active_step(self) -> None:
        active = COLLECTION_SCHEDULE.active_threshold()
        lines = parked_state_lines([self._artifact("claude-code", active - 1)])
        assert lines == [
            (
                f"collection_bytes claude-code current {active - 1:,} "
                f"ceiling {active:,} ({COLLECTION_SCHEDULE.active_step})"
            )
        ]

    def test_every_target_gets_its_own_line(self) -> None:
        lines = parked_state_lines(
            [self._artifact("claude-code", 10), self._artifact("kiro", 20)]
        )
        assert len(lines) == 2

    def test_a_declared_allowance_becomes_the_reported_ceiling(self) -> None:
        active = COLLECTION_SCHEDULE.active_threshold()
        lines = parked_state_lines([self._artifact("kiro", 10, active + 1_000)])
        assert f"ceiling {active + 1_000:,}" in lines[0]

    def test_collection_total_is_never_reported_as_files_to_compress(self) -> None:
        lines = parked_state_lines([self._artifact("claude-code", FINALS[RULE_BYTES])])
        assert "awaiting compression" not in lines[0]
        assert f"final {FINALS[COLLECTION_BYTES]:,}" not in lines[0]


class TestCheckSource:
    def test_oversized_shared_rule_yields_rule_bytes_violation(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path / "claude-code" / "vars.json", json.dumps({}))
        source = tmp_path / "shared" / "rules" / "big.md"
        content = "# Big\n\n" + ("x " * FINALS[RULE_BYTES])

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert result.passed is False
        assert any(v.metric == RULE_BYTES for v in result.violations)

    def test_small_shared_rule_passes_with_bytes_and_lines_artifacts(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path / "claude-code" / "vars.json", json.dumps({}))
        source = tmp_path / "shared" / "rules" / "small.md"
        content = "# Small\n\nJust a little text.\n"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert result.passed is True
        metrics = {a.metric for a in result.artifacts}
        assert {RULE_BYTES, RULE_LINES} <= metrics

    def test_unsubstituted_placeholder_is_a_violation(self, tmp_path: Path) -> None:
        _write(tmp_path / "claude-code" / "vars.json", json.dumps({}))
        source = tmp_path / "shared" / "rules" / "leaky.md"
        content = "# Leaky\n\nUses {{UNDEFINED_VAR}} here.\n"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert any(v.metric == NO_UNSUBSTITUTED_PLACEHOLDERS for v in result.violations)

    def test_placeholder_report_names_variable_once_per_source(
        self, tmp_path: Path
    ) -> None:
        targets = ("claude-code", "kiro")
        for target in targets:
            _write(tmp_path / target / "vars.json", json.dumps({}))
        source = tmp_path / "shared" / "rules" / "leaky.md"
        content = "# Leaky\n\nUses {{UNDEFINED_VAR}} here.\n"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=targets)

        [line] = [
            line
            for line in result.report.splitlines()
            if NO_UNSUBSTITUTED_PLACEHOLDERS in line
        ]
        assert "unreplaced {{UNDEFINED_VAR}}" in line
        assert "claude-code, kiro" in line
        assert "replace or escape the variable" in line
        assert "threshold" not in line

    def test_malformed_frontmatter_is_a_violation(self, tmp_path: Path) -> None:
        # Agent-specific rules are linked, not rendered, so their frontmatter
        # reaches the frontmatter-validity check unchanged.
        source = tmp_path / "claude-code" / "rules" / "malformed.md"
        content = (
            "---\ndescription: >- [opus, medium effort]\n  Body line.\n---\n\nBody.\n"
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert any(v.metric == FRONTMATTER_VALID for v in result.violations)

    def test_skill_description_too_long_is_a_violation(self, tmp_path: Path) -> None:
        source = tmp_path / "shared" / "skills" / "demo-skill" / "SKILL.md"
        long_description = "x" * (FINALS[SKILL_DESCRIPTION_CHARS] + 1)
        content = (
            f"---\nname: demo-skill\ndescription: {long_description}\n---\n\nBody.\n"
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert any(v.metric == SKILL_DESCRIPTION_CHARS for v in result.violations)

    def test_vars_json_is_not_gated(self, tmp_path: Path) -> None:
        source = tmp_path / "shared" / "vars.json"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, "{}", targets=("claude-code",))

        assert result.passed is True
        assert result.artifacts == []
        assert result.violations == []
        assert result.report == format_report([])

    def test_root_level_file_is_not_gated(self, tmp_path: Path) -> None:
        source = tmp_path / ALLOWANCES_FILENAME

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, "{}", targets=("claude-code",))

        assert result.passed is True
        assert result.artifacts == []

    def test_declared_allowance_raises_ceiling_so_content_passes(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path / "claude-code" / "vars.json", json.dumps({}))
        content = "# Big\n\n" + ("x" * 99 + ".\n") * (FINALS[RULE_BYTES] // 50)
        expected_bytes = len(content.encode())
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({RULE_BYTES: {"big.md": expected_bytes}}),
        )
        source = tmp_path / "shared" / "rules" / "big.md"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert result.passed is True

    def test_check_source_report_cites_the_real_source_path(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path / "claude-code" / "vars.json", json.dumps({}))
        source = tmp_path / "shared" / "rules" / "big.md"
        content = "# Big\n\n" + ("x " * FINALS[RULE_BYTES])

        with (
            patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path),
            patch("tempfile.TemporaryDirectory") as mock_tmp,
        ):
            mirror = tmp_path / "mirror_dir"
            mirror.mkdir(parents=True, exist_ok=True)
            mock_tmp.return_value.__enter__.return_value = str(mirror)
            mock_tmp.return_value.__exit__.return_value = None
            result = check_source(source, content, targets=("claude-code",))

        assert str(source) in result.report
        assert "mirror_dir" not in result.report
        assert all(v.source == source for v in result.violations)

    def test_check_source_artifacts_carry_the_real_source_path(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path / "claude-code" / "vars.json", json.dumps({}))
        source = tmp_path / "shared" / "rules" / "small.md"
        content = "# Small\n\nJust a little text.\n"

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("claude-code",))

        assert result.artifacts
        assert all(a.source == source for a in result.artifacts)

    def test_check_source_emits_nothing_to_stderr(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        source = Path(str(files("llm_prompts") / "prompts")) / "shared" / "rules"
        source = source / next(source.glob("*.md")).name

        check_source(
            source, "# Small\n\nJust a little text.\n", targets=("claude-code",)
        )

        assert capsys.readouterr().err == ""


class TestNoOwnedTemplateUsesRepoRoot:
    """REPO_ROOT resolves to an absolute, machine-specific path. If any owned
    template used it, rendered content - and the measurements checked against
    it - would differ by machine."""

    def test_no_md_file_references_repo_root(self) -> None:
        from importlib.resources import files

        root = Path(str(files("llm_prompts") / "prompts"))
        offenders = [
            path
            for path in root.rglob("*.md")
            if "REPO_ROOT" in path.read_text(encoding="utf-8")
        ]
        assert offenders == []


class TestAgentBytesCountsIncludedRules:
    def test_included_rule_bytes_are_counted(self, tmp_path: Path) -> None:
        _make_prompts_tree(tmp_path)
        before = _agent_bytes(tmp_path, [], "claude-code").total
        _write(tmp_path / "shared" / "rules" / "big.md", "x" * 1000 + "\n")
        _write(
            tmp_path / "claude-code" / "agents" / "includer.md",
            "---\nname: includer\ndescription: Includes a rule.\n"
            "rules: big\n---\n\nBody.\n",
        )

        after = _agent_bytes(tmp_path, [], "claude-code").total

        assert after - before >= 1000


class TestSharedAgentsAreMeasured:
    def test_description_and_collection_bytes_cover_shared_agents(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path)
        before = _agent_bytes(tmp_path, [], "claude-code").total
        _write(
            tmp_path / "shared" / "agents" / "helper.md",
            "---\nname: helper\ndescription: Helps.\n---\n\n" + "x" * 1000 + "\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            artifacts = list(iter_artifacts([tmp_path], targets=("claude-code",)))

        description = next(
            a
            for a in artifacts
            if a.metric == AGENT_DESCRIPTION_CHARS and a.dest_name == "helper.md"
        )
        assert description.value == len("Helps.")
        assert _agent_bytes(tmp_path, [], "claude-code").total - before >= 1000


def _make_pi_tree(root: Path, lead_text: str = "BBB") -> None:
    """Build a synthetic prompts tree with a core rule, a lead rule and one agent."""
    _write(root / "pi" / "vars.json", json.dumps({"AGENT": "pi"}))
    _write(root / "shared" / "rules" / "a.md", "# A\n\nAAA\n")
    _write(
        root / "shared" / "rules" / "b.md",
        f"---\nroles: lead\n---\n\n# B\n\n{lead_text}\n",
    )
    _write(
        root / "shared" / "agents" / "helper.md",
        "---\nname: helper\ndescription: Does things.\n---\n\nBody.\n",
    )


def _pi_check(root: Path) -> dict[str, int]:
    """Return the pi role-prompt bytes of a synthetic tree by artifact name."""
    with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
        result = check([root], targets=("pi",))
    return {
        a.dest_name: int(a.value)
        for a in result.artifacts
        if a.metric == PI_ROLE_PROMPT_BYTES
    }


class TestPiRolePromptBytes:
    def test_lead_is_agents_md_and_custom_role_agent_expands_every_rule(
        self, tmp_path: Path
    ) -> None:
        _make_pi_tree(tmp_path)

        measured = _pi_check(tmp_path)

        assert measured["lead"] == len("# A\n\nAAA\n\n# B\n\nBBB\n")
        assert measured["helper.md"] == len("# A\n\nAAA\n\n# B\n\nBBB\n\n\nBody.")

    def test_unresolvable_selector_fails_the_check(self, tmp_path: Path) -> None:
        _make_pi_tree(tmp_path)
        _write(
            tmp_path / "shared" / "rules" / "b.md",
            "---\nroles: wizard\n---\n\n# B\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("pi",))

        assert [(v.metric, v.dest_name) for v in result.violations] == [
            (TEMPLATE_RENDERS, "b.md")
        ]


class TestPiCollectionCountsFilesNotExpansions:
    def test_a_rule_in_agents_md_counts_once(self, tmp_path: Path) -> None:
        def pi_total(root: Path) -> int:
            with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
                result = check([root], targets=("pi",))
            return next(
                int(a.value) for a in result.artifacts if a.metric == COLLECTION_BYTES
            )

        small, large = tmp_path / "small", tmp_path / "large"
        _make_pi_tree(small, "B" * 10)
        _make_pi_tree(large, "B" * 1010)

        assert pi_total(large) - pi_total(small) == 1000


class TestPiAgentDefinitionsSplitFrontmatterFromBody:
    @staticmethod
    def _measure(root: Path, body: str, agent: bool = True) -> dict[str, int]:
        _make_pi_tree(root)
        _write(
            root / "shared" / "agents" / "helper.md",
            f"---\nname: helper\ndescription: Does things.\n---\n\n{body}\n",
        )
        if not agent:
            (root / "shared" / "agents" / "helper.md").unlink()
        with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
            result = check([root], targets=("pi",))
        return {a.metric: int(a.value) for a in result.artifacts if a.target == "pi"}

    def test_a_definition_lists_its_frontmatter_and_loads_its_body_on_demand(
        self, tmp_path: Path
    ) -> None:
        small = self._measure(tmp_path / "small", "Body.")
        large = self._measure(tmp_path / "large", "Body." + "x" * 1000)

        assert small[ALWAYS_AGENT_FRONTMATTER_BYTES] > 0
        assert (
            large[ALWAYS_AGENT_FRONTMATTER_BYTES]
            == small[ALWAYS_AGENT_FRONTMATTER_BYTES]
        )
        assert (
            large[ON_DEMAND_AGENT_BODY_BYTES] - small[ON_DEMAND_AGENT_BODY_BYTES]
            == 1000
        )

    def test_bodies_stay_out_of_the_collection_total(self, tmp_path: Path) -> None:
        small = self._measure(tmp_path / "small", "Body.")
        large = self._measure(tmp_path / "large", "Body." + "x" * 1000)

        assert large[COLLECTION_BYTES] == small[COLLECTION_BYTES]

    def test_frontmatter_counts_in_the_collection_total(self, tmp_path: Path) -> None:
        without = self._measure(tmp_path / "without", "Body.", agent=False)
        with_agent = self._measure(tmp_path / "with", "Body.")

        added = with_agent[ALWAYS_AGENT_FRONTMATTER_BYTES]
        assert added > 0
        assert with_agent[COLLECTION_BYTES] - without[COLLECTION_BYTES] == added


class TestPiRulesSplitByLoad:
    def test_agents_md_loads_always_and_role_only_rules_on_demand(
        self, tmp_path: Path
    ) -> None:
        _make_pi_tree(tmp_path)
        _write(
            tmp_path / "shared" / "rules" / "w.md",
            "---\nroles: worker\n---\n\n# W\n\n" + "W" * 100 + "\n",
        )
        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("pi",))

        measured = {a.metric: int(a.value) for a in result.artifacts}
        assert measured[ON_DEMAND_ROLE_RULE_BYTES] == len("# W\n\n" + "W" * 100 + "\n")
        assert measured[ALWAYS_RULE_BYTES] == len("# A\n\nAAA\n\n# B\n\nBBB\n")

    def test_role_only_rules_stay_out_of_the_lead_sessions_totals(
        self, tmp_path: Path
    ) -> None:
        def measure(root: Path, with_worker_rule: bool) -> dict[str, int]:
            _make_pi_tree(root)
            if with_worker_rule:
                _write(
                    root / "shared" / "rules" / "w.md",
                    "---\nroles: worker\n---\n\n# W\n\n" + "W" * 100 + "\n",
                )
            with patch("llm_prompts.size.guard._own_root_dir", return_value=root):
                result = check([root], targets=("pi",))
            return {a.metric: int(a.value) for a in result.artifacts}

        without = measure(tmp_path / "without", False)
        with_rule = measure(tmp_path / "with", True)

        assert with_rule[COLLECTION_BYTES] == without[COLLECTION_BYTES]
        assert with_rule[START_BYTES] == without[START_BYTES]


class TestCheckSourceMeasuresDependentPiRoles:
    def test_rule_edit_is_measured_in_every_definition_that_expands_it(
        self, tmp_path: Path
    ) -> None:
        _make_pi_tree(tmp_path)
        _write(
            tmp_path / ALLOWANCES_FILENAME,
            json.dumps({PI_ROLE_PROMPT_BYTES: {"helper.md": 100}}),
        )
        source = tmp_path / "shared" / "rules" / "b.md"
        content = "---\nroles: lead\n---\n\n# B\n\n" + ("B" * 100 + "\n") * 5

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check_source(source, content, targets=("pi",))

        assert [(v.metric, v.dest_name) for v in result.violations] == [
            (PI_ROLE_PROMPT_BYTES, "helper.md")
        ]
        assert ("B" * 100 + "\n") * 5 not in source.read_text(encoding="utf-8")


class TestHerdrGatedRulesMeasuredOnPi:
    def test_check_measures_herdr_gated_rule_without_herdr_on_path(
        self, tmp_path: Path
    ) -> None:
        _make_prompts_tree(tmp_path, targets=("pi",))
        _write(
            tmp_path / "shared" / "rules" / "gated.md",
            "---\nload_when: tool:herdr\n---\n\n# Gated\n",
        )

        with patch("llm_prompts.size.guard._own_root_dir", return_value=tmp_path):
            result = check([tmp_path], targets=("pi",))

        measured = {a.dest_name for a in result.artifacts if a.metric == RULE_BYTES}
        assert "gated.md" in measured
