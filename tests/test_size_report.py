"""Tests for the prompt size report."""

from __future__ import annotations

from pathlib import Path

import pytest

from llm_prompts.size import report as size_report
from llm_prompts.size.guard import CHECKED_TARGETS, Artifact, CheckResult
from llm_prompts.size.limits import (
    ALWAYS_AGENT_FRONTMATTER_BYTES,
    ALWAYS_RULE_BYTES,
    ALWAYS_SKILL_FRONTMATTER_BYTES,
    BYTES_PER_TOKEN,
    COLLECTION_BYTES,
    COLLECTION_SHARE_BYTES,
    FINALS,
    FRONTMATTER_VALID,
    NO_LAZY_CONTINUATIONS,
    NO_LONG_LINES,
    ON_DEMAND_AGENT_BODY_BYTES,
    ON_DEMAND_ROLE_RULE_BYTES,
    ON_DEMAND_SKILL_BODY_BYTES,
    ON_DEMAND_WORKFLOW_BYTES,
    PI_ROLE_PROMPT_BYTES,
    RULE_BYTES,
    RULE_LINES,
    START_BYTES,
)
from llm_prompts.size.report import Row, build_report, compare, render_markdown

BASE_ROOT = Path("/base/prompts")
HEAD_ROOT = Path("/head/prompts")


def _artifact(
    root: Path,
    value: int | bool,
    *,
    metric: str = RULE_BYTES,
    target: str = "claude-code",
    name: str = "a.md",
    allowance: int | None = None,
) -> Artifact:
    return Artifact(
        metric, target, name, value, root / "shared" / "rules" / name, allowance
    )


class TestCompare:
    def test_joins_base_and_head_on_metric_target_and_name(self) -> None:
        rows = compare(
            [_artifact(BASE_ROOT, 100)],
            [_artifact(HEAD_ROOT, 120)],
            [BASE_ROOT],
            [HEAD_ROOT],
        )
        assert rows == [
            Row(
                RULE_BYTES,
                ("claude-code",),
                "",
                "shared/rules/a.md",
                100,
                120,
                FINALS[RULE_BYTES],
            )
        ]

    def test_installed_names_matching_the_source_collapse_into_one_row(
        self,
    ) -> None:
        source = HEAD_ROOT / "shared" / "rules" / "a.md"
        head = [
            Artifact(RULE_BYTES, "copilot", "a.instructions.md", 120, source),
            Artifact(RULE_BYTES, "kiro", "a.md", 120, source),
        ]
        (row,) = compare([], head, [BASE_ROOT], [HEAD_ROOT])
        assert (row.targets, row.name) == (("copilot", "kiro"), "")

    def test_installed_name_differing_from_the_source_is_kept(self) -> None:
        source = HEAD_ROOT / "shared" / "agents" / "worker.md"
        head = [Artifact(RULE_BYTES, "kiro", "worker-sonnet-low.md", 120, source)]
        (row,) = compare([], head, [BASE_ROOT], [HEAD_ROOT])
        assert row.name == "worker-sonnet-low.md"

    def test_artifact_only_on_head_is_new(self) -> None:
        (row,) = compare([], [_artifact(HEAD_ROOT, 120)], [BASE_ROOT], [HEAD_ROOT])
        assert (row.base, row.head) == (None, 120)

    def test_artifact_only_on_base_is_removed(self) -> None:
        (row,) = compare([_artifact(BASE_ROOT, 100)], [], [BASE_ROOT], [HEAD_ROOT])
        assert (row.base, row.head, row.file) == (100, None, "shared/rules/a.md")
        assert row.ceiling == FINALS[RULE_BYTES]

    def test_bool_metrics_are_dropped(self) -> None:
        artifact = _artifact(HEAD_ROOT, True, metric=FRONTMATTER_VALID)
        assert compare([], [artifact], [BASE_ROOT], [HEAD_ROOT]) == []

    @pytest.mark.parametrize("metric", [NO_LONG_LINES, NO_LAZY_CONTINUATIONS])
    def test_line_metrics_are_dropped(self, metric: str) -> None:
        artifact = _artifact(HEAD_ROOT, 1, metric=metric)
        assert compare([], [artifact], [BASE_ROOT], [HEAD_ROOT]) == []

    def test_targets_with_identical_values_collapse_into_one_row(self) -> None:
        head = [
            _artifact(HEAD_ROOT, 120, target="claude-code"),
            _artifact(HEAD_ROOT, 120, target="kiro"),
            _artifact(HEAD_ROOT, 130, target="copilot"),
        ]
        rows = compare([], head, [BASE_ROOT], [HEAD_ROOT])
        assert [row.targets for row in rows] == [
            ("claude-code", "kiro"),
            ("copilot",),
        ]

    def test_overlay_sources_are_prefixed_with_their_directory(self) -> None:
        overlay = Path("/work/team-overlay/prompts")
        rows = compare(
            [],
            [_artifact(overlay, 10)],
            [BASE_ROOT, overlay],
            [HEAD_ROOT, overlay],
        )
        assert rows[0].file == "team-overlay:shared/rules/a.md"


def _row(base: int | None, head: int | None, ceiling: int | None = 5_000) -> Row:
    return Row(
        RULE_BYTES, ("claude-code",), "", "shared/rules/a.md", base, head, ceiling
    )


class TestRow:
    def test_delta_is_head_minus_base(self) -> None:
        assert _row(100, 120).delta == 20

    def test_delta_of_new_and_removed_rows_counts_the_missing_side_as_zero(
        self,
    ) -> None:
        assert (_row(None, 120).delta, _row(100, None).delta) == (120, -100)

    def test_pct_is_delta_over_base(self) -> None:
        assert _row(200, 210).pct == 5.0

    def test_pct_is_none_without_both_sides(self) -> None:
        assert (_row(None, 120).pct, _row(100, None).pct, _row(0, 5).pct) == (
            None,
            None,
            None,
        )

    def test_over_when_head_exceeds_ceiling(self) -> None:
        assert (_row(1, 5_001).over, _row(1, 5_000).over) == (True, False)

    def test_not_over_without_head_or_ceiling(self) -> None:
        assert (_row(1, None).over, _row(1, 9_999, None).over) == (False, False)


def _collection(base: int, head: int, *targets: str) -> Row:
    return Row(COLLECTION_BYTES, targets, targets[0], "-", base, head, 50_000)


class TestRenderMarkdown:
    def test_tiny_change_badge_is_url_encoded(self) -> None:
        report = render_markdown([_collection(100_000, 99_996, "kiro")])
        assert "https://img.shields.io/badge/kiro-%3C0.1%25-brightgreen" in report

    def test_without_changes_shows_only_badges_headline_and_notice(self) -> None:
        report = render_markdown([_collection(100, 100, "claude-code")])
        assert report == (
            "![claude-code](https://img.shields.io/badge/claude--code-0%25-lightgrey)"
            "\n\n**Prompt size** &#x26AA; 0 files changed size in this PR, "
            "0 over the limit\n\nThis PR changes no prompt sizes.\n"
        )

    def test_headline_counts_changed_and_over_files_and_colours_by_summed_delta(
        self,
    ) -> None:
        collection = _collection(100, 110, "claude-code", "kiro")
        a_lines = Row(
            RULE_LINES, ("claude-code",), "", "shared/rules/a.md", 10, 12, 200
        )
        b_bytes = Row(
            RULE_BYTES, ("claude-code",), "", "shared/rules/b.md", 1, 5_001, 5_000
        )
        larger = render_markdown([collection, _row(100, 110), a_lines, b_bytes])
        smaller = render_markdown([collection, _row(110, 100), a_lines])
        assert (
            "**Prompt size** &#x1F534; 2 files changed size in this PR, "
            "1 over the limit"
        ) in larger
        assert (
            "**Prompt size** &#x1F7E2; 1 file changed size in this PR, 0 over the limit"
        ) in smaller

    def test_file_shows_the_source_path_without_shared_or_installed_name(
        self,
    ) -> None:
        def row(name: str, file: str) -> Row:
            return Row(RULE_BYTES, ("kiro",), name, file, 1, 2, 5_000)

        report = render_markdown(
            [
                row("", "kiro/rules/only.md"),
                row("", "team-overlay:shared/rules/a.md"),
                row("worker-sonnet-low.md", "shared/agents/worker.md"),
            ]
        )
        assert "| kiro/rules/only.md |" in report
        assert "| team-overlay:rules/a.md |" in report
        assert "| agents/worker.md (worker-sonnet-low.md) |" in report

    def test_badges_show_each_targets_change_coloured_by_direction(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "claude-code", "kiro"),
                _collection(100, 90, "copilot"),
                _collection(100, 100, "cline"),
                _row(1, 2),
            ]
        )
        badges = report.split("\n\n")[0]
        assert badges == (
            "![claude-code](https://img.shields.io/badge/claude--code-%2B10.0%25-red)"
            " ![kiro](https://img.shields.io/badge/kiro-%2B10.0%25-red)"
            " ![copilot](https://img.shields.io/badge/copilot---10.0%25-brightgreen)"
            " ![cline](https://img.shields.io/badge/cline-0%25-lightgrey)"
        )

    def test_changed_files_are_sorted_by_absolute_delta(
        self,
    ) -> None:
        rows = [
            _row(100, 110),
            Row(RULE_BYTES, ("kiro",), "", "shared/rules/big.md", 900, 500, 5_000),
            Row(RULE_BYTES, ("kiro",), "", "shared/rules/same.md", 7, 7, 5_000),
        ]
        changed = render_markdown(rows).split("<details>")[2]
        assert (
            "| | file | metric | targets | before | after | change | % | limit |"
            in changed
        )
        assert "| :-: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |" in changed
        assert changed.index("big.md") < changed.index("rules/a.md")
        assert "same.md" not in changed
        assert (
            "| &#x1F7E2; | rules/big.md | rule_bytes | kiro | 900 | 500 | -400 | -44.4% | 5,000 |"
            in changed
        )

    def test_pi_role_prompts_are_grouped_and_labelled_as_inlined_rules(self) -> None:
        role = Row(
            PI_ROLE_PROMPT_BYTES, ("pi",), "", "shared/agents/worker.md", 10, 12, 50_000
        )
        changed = render_markdown([_row(1, 2), role]).split("<details>")[2]
        assert (
            changed.index("rules/a.md")
            < changed.index("pi role prompts grew because their inlined rules changed:")
            < changed.index("| worker (pi, rules inlined) |")
        )
        assert "agents/worker.md" not in changed

    def test_all_checked_targets_render_as_all(self) -> None:
        row = Row(RULE_BYTES, CHECKED_TARGETS, "", "shared/rules/a.md", 1, 2, 5_000)
        assert "| rule_bytes | all |" in render_markdown([row])

    def test_new_and_removed_rows_show_a_dash_and_blank_change(self) -> None:
        report = render_markdown([_row(None, 50), _row(40, None)])
        assert (
            "| &#x1F195; | rules/a.md | rule_bytes | claude-code | - | 50 | | | 5,000 |"
            in report
        )
        assert (
            "| &#x1F5D1;&#xFE0F; | rules/a.md | rule_bytes | claude-code | 40 | - | | | 5,000 |"
            in report
        )

    def test_row_over_its_limit_gets_the_over_limit_emoji(self) -> None:
        assert (
            "| &#x1F534; | rules/a.md | rule_bytes | claude-code | 1 | 5,001 | +5,000 | +500000.0% | 5,000 |"
            in render_markdown([_row(1, 5_001)])
        )


def _part(metric: str, base: int | None, head: int | None, *targets: str) -> Row:
    return Row(metric, targets, targets[0], "-", base, head, None)


def _tok(size: int) -> str:
    return f"~{size / BYTES_PER_TOKEN / 1000:.1f}k tok"


class TestRenderSummary:
    @staticmethod
    def _blocks(report: str) -> list[str]:
        return report.split("\n\n")

    def test_one_row_per_changed_target_shows_only_the_change_per_column(
        self,
    ) -> None:
        report = render_markdown(
            [
                _collection(160, 180, "claude-code"),
                _part(START_BYTES, 115, 126, "claude-code"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "claude-code"),
                _part(ALWAYS_SKILL_FRONTMATTER_BYTES, 10, 10, "claude-code"),
                _part(ALWAYS_AGENT_FRONTMATTER_BYTES, 5, 8, "claude-code"),
                _part(ON_DEMAND_SKILL_BODY_BYTES, 44, 53, "claude-code"),
                _part(ON_DEMAND_WORKFLOW_BYTES, 1, 2, "claude-code"),
                _part(ON_DEMAND_AGENT_BODY_BYTES, 20, 20, "claude-code"),
                _row(1, 2),
            ]
        )

        assert self._blocks(report)[2] == (
            "| | target | rules | frontmatter | bodies | agent bodies | start | worst case |\n"
            "| :-: | --- | ---: | ---: | ---: | ---: | ---: | ---: |\n"
            f"| &#x1F7E1; | claude-code | +10 | +3 | +10 | - | 126 (+9.6%)<br>{_tok(126)} "
            f"| 180 (+12.5%)<br>{_tok(180)} |"
        )

    def test_an_unchanged_column_shows_a_dash_and_a_decrease_its_sign(self) -> None:
        report = render_markdown(
            [
                _collection(100, 90, "kiro"),
                _part(START_BYTES, 100, 90, "kiro"),
                _part(ALWAYS_RULE_BYTES, 100, 90, "kiro"),
                _part(ON_DEMAND_SKILL_BODY_BYTES, 50, 50, "kiro"),
                _row(1, 2),
            ]
        )

        assert (
            f"| &#x1F7E2; | kiro | -10 | - | - | - | 90 (-10.0%)<br>{_tok(90)} "
            f"| 90 (-10.0%)<br>{_tok(90)} |" in report
        )

    def test_targets_without_a_change_are_left_out(self) -> None:
        report = render_markdown(
            [
                _collection(100, 100, "claude-code"),
                _part(START_BYTES, 100, 100, "claude-code"),
                _part(ALWAYS_RULE_BYTES, 100, 100, "claude-code"),
                _collection(100, 90, "kiro"),
                _part(START_BYTES, 100, 90, "kiro"),
                _part(ALWAYS_RULE_BYTES, 100, 90, "kiro"),
                _row(1, 2),
            ]
        )

        assert "claude-code" not in self._blocks(report)[2]
        assert "| kiro |" in self._blocks(report)[2]

    def test_a_part_new_on_head_counts_as_zero_before(self) -> None:
        report = render_markdown(
            [
                _collection(0, 40, "kiro"),
                _part(START_BYTES, 0, 40, "kiro"),
                _part(ALWAYS_AGENT_FRONTMATTER_BYTES, None, 40, "kiro"),
                _row(1, 2),
            ]
        )

        assert (
            f"| kiro | - | +40 | - | - | 40<br>{_tok(40)} | 40<br>{_tok(40)} |"
            in report
        )

    def test_targets_with_identical_changes_share_a_row(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro", "copilot"),
                _part(START_BYTES, 100, 110, "kiro", "copilot"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "kiro", "copilot"),
                _row(1, 2),
            ]
        )

        assert (
            f"| &#x1F7E1; | kiro, copilot | +10 | - | - | - | 110 (+10.0%)<br>{_tok(110)} "
            f"| 110 (+10.0%)<br>{_tok(110)} |" in self._blocks(report)[2]
        )

    def test_merged_targets_with_different_sizes_show_the_change_only(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro"),
                _collection(200, 210, "copilot"),
                _part(START_BYTES, 100, 110, "kiro"),
                _part(START_BYTES, 100, 110, "copilot"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "kiro"),
                _part(ALWAYS_RULE_BYTES, 200, 210, "copilot"),
                _row(1, 2),
            ]
        )

        assert (
            f"| &#x1F7E1; | kiro, copilot | +10 | - | - | - | 110 (+10.0%)<br>{_tok(110)} "
            "| +10 |" in report
        )

    def test_targets_with_different_changes_stay_apart(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro"),
                _collection(100, 120, "copilot"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "kiro"),
                _part(ALWAYS_RULE_BYTES, 100, 120, "copilot"),
                _row(1, 2),
            ]
        )

        summary = self._blocks(report)[2]
        assert "| kiro | +10 |" in summary
        assert "| copilot | +20 |" in summary

    def test_a_target_changing_only_in_agent_bodies_is_in_the_summary(self) -> None:
        report = render_markdown(
            [
                _collection(100, 100, "pi"),
                _part(ON_DEMAND_AGENT_BODY_BYTES, 20, 30, "pi"),
                _row(1, 2),
            ]
        )

        summary = self._blocks(report)[2]
        assert "| | target | rules | frontmatter | bodies | agent bodies |" in summary
        assert "| pi | - | - | - | +10 |" in summary

    def test_growth_within_the_limit_is_not_red(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "kiro"),
                _row(100, 110),
            ]
        )

        assert "&#x1F534;" not in report
        assert "0 over the limit" in report

    def test_badge_shows_the_change_in_parts_outside_the_worst_case(self) -> None:
        report = render_markdown(
            [
                _collection(100, 100, "pi"),
                _part(ON_DEMAND_AGENT_BODY_BYTES, 100, 110, "pi"),
                _row(1, 2),
            ]
        )

        assert "badge/pi-%2B5.0%25-" in report

    def test_worst_case_over_its_limit_gets_the_over_limit_emoji(self) -> None:
        over = Row(COLLECTION_BYTES, ("kiro",), "kiro", "-", 100, 60_000, 50_000)

        assert "| &#x1F534; | kiro |" in render_markdown([over, _row(1, 2)])

    def test_details_hold_before_and_after_and_the_uncounted_parts(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro", "copilot"),
                _collection(5, 5, "codex"),
                _part(START_BYTES, 100, 110, "kiro", "copilot"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "kiro", "copilot"),
                _part(ON_DEMAND_AGENT_BODY_BYTES, 20, 30, "kiro", "copilot"),
                _part(ON_DEMAND_ROLE_RULE_BYTES, 0, 4, "kiro", "copilot"),
                _part(ALWAYS_RULE_BYTES, 5, 5, "codex"),
                _row(1, 2),
            ]
        )

        details = report.split("<details>")[1]
        assert details.startswith("\n<summary>Details</summary>\n\n")
        assert (
            "| target | rules | frontmatter | bodies | agent bodies "
            "| role-only rules | start | worst case |" in details
        )
        assert (
            "| &#x1F7E1; | kiro | 100 -> 110 (+10) | - | - | 20 -> 30 (+10) "
            "| 0 -> 4 (+4) | 100 -> 110 (+10) | 100 -> 110 (+10) |" in details
        )
        assert "| copilot |" in details
        assert "codex" not in details

    def test_role_only_rules_are_not_in_the_summary(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro"),
                _part(ALWAYS_RULE_BYTES, 100, 110, "kiro"),
                _part(ON_DEMAND_AGENT_BODY_BYTES, 20, 90, "kiro"),
                _part(ON_DEMAND_ROLE_RULE_BYTES, 0, 75, "kiro"),
                _row(1, 2),
            ]
        )

        assert "+75" not in self._blocks(report)[2]

    def test_tokens_are_estimated_from_one_bytes_per_token_constant(self) -> None:
        rows = [
            _collection(60_000, 90_000, "pi"),
            _part(START_BYTES, 50_000, 80_000, "pi"),
            _part(ALWAYS_RULE_BYTES, 50_000, 80_000, "pi"),
            _row(1, 2),
        ]
        blocks = render_markdown(rows).split("\n\n")

        assert f"80,000 (+60.0%)<br>{_tok(80_000)}" in blocks[2]

    def test_old_collection_and_part_tables_are_gone(self) -> None:
        report = render_markdown(
            [
                _collection(100, 110, "kiro"),
                _part(ON_DEMAND_SKILL_BODY_BYTES, 50, 60, "kiro"),
                _row(1, 2),
            ]
        )

        assert "Per-agent impact" not in report
        assert "Always loaded vs on demand" not in report
        assert "| part |" not in report
        assert "collection_bytes" not in report

    def test_details_and_changed_files_are_collapsed_and_unchanged_rows_hidden(
        self,
    ) -> None:
        rows = [
            _collection(100, 110, "kiro"),
            _part(ON_DEMAND_SKILL_BODY_BYTES, 50, 60, "kiro"),
            _row(100, 110),
            Row(RULE_BYTES, ("kiro",), "", "shared/rules/same.md", 7, 7, 5_000),
        ]

        report = render_markdown(rows)

        blocks = report.split("<details>")
        assert len(blocks) == 3
        assert blocks[2].startswith("\n<summary>Changed files</summary>\n\n")
        assert "rules/a.md" in blocks[2]
        assert "same.md" not in report
        assert ON_DEMAND_SKILL_BODY_BYTES not in report
        assert blocks[2].rstrip().endswith("</details>")

    def test_parts_are_not_changed_files_in_the_headline(self) -> None:
        report = render_markdown(
            [_part(ON_DEMAND_SKILL_BODY_BYTES, 50, 60, "kiro"), _row(1, 2)]
        )

        assert "1 file changed size in this PR" in report

    def test_collection_credits_are_not_changed_files(self) -> None:
        credit = Row(
            COLLECTION_SHARE_BYTES,
            ("kiro",),
            "",
            "overlay:shared/workflows/external-workflow.md",
            50,
            60,
            None,
        )

        report = render_markdown([credit, _row(1, 2)])

        assert "1 file changed size in this PR" in report
        assert "external-workflow.md" not in report

    def test_a_lowered_ceiling_is_reported_without_a_size_change(self) -> None:
        base, head = (
            _artifact(
                root,
                100,
                metric=COLLECTION_BYTES,
                target="kiro",
                name="kiro",
                allowance=allowance,
            )
            for root, allowance in ((BASE_ROOT, 200), (HEAD_ROOT, 50))
        )
        rows = compare([base], [head], [BASE_ROOT], [HEAD_ROOT])

        report = render_markdown(rows)

        assert "0 files changed size in this PR, 1 over the limit" in report
        assert "1 limit changed" in report
        assert "| 200 -> 50 |" in report

    def test_an_unchanged_over_limit_target_is_named_with_size_and_limit(
        self,
    ) -> None:
        over = Row(COLLECTION_BYTES, ("kiro",), "kiro", "-", 60_000, 60_000, 50_000)

        report = render_markdown([over])

        assert "1 over the limit" in report
        assert "kiro: 60,000 bytes, limit 50,000" in report

    def test_each_over_limit_target_counts_once(self) -> None:
        report = render_markdown(
            [
                Row(COLLECTION_BYTES, (t,), t, "-", 100, 60_000, 50_000)
                for t in ("kiro", "codex")
            ]
            + [_row(1, 2)]
        )

        assert "1 file changed size in this PR, 2 over the limit" in report


def _prompts_tree(root: Path, rule_name: str, rule_text: str) -> Path:
    rules = root / "shared" / "rules"
    rules.mkdir(parents=True)
    (rules / rule_name).write_text(rule_text)
    for target in CHECKED_TARGETS:
        (root / target).mkdir()
        (root / target / "vars.json").write_text("{}")
    return root


class TestMeasure:
    def test_measures_each_tree_separately_with_its_own_overlays(
        self, tmp_path: Path
    ) -> None:
        base = _prompts_tree(tmp_path / "base", "own.md", "x" * 100)
        head = _prompts_tree(tmp_path / "head", "own.md", "x" * 150)
        base_overlay = _prompts_tree(
            tmp_path / "base_overlay", "base_extra.md", "y" * 10
        )
        head_overlay = _prompts_tree(
            tmp_path / "head_overlay", "head_extra.md", "y" * 30
        )

        rows = size_report.measure(
            base, head, base_overlays=[base_overlay], head_overlays=[head_overlay]
        )

        sizes = {
            row.file.rsplit("/", 1)[-1]: (row.base, row.head)
            for row in rows
            if row.metric == RULE_BYTES
        }
        assert sizes == {
            "own.md": (101, 151),
            "base_extra.md": (11, None),
            "head_extra.md": (None, 31),
        }

    def test_skips_targets_the_base_has_no_variables_for(self, tmp_path: Path) -> None:
        base = _prompts_tree(tmp_path / "base", "own.md", "x" * 100)
        head = _prompts_tree(tmp_path / "head", "own.md", "x" * 100)
        (base / CHECKED_TARGETS[-1] / "vars.json").unlink()

        rows = size_report.measure(base, head, base_overlays=[], head_overlays=[])

        new_target = {
            (row.base, row.head)
            for row in rows
            if row.metric == RULE_BYTES and CHECKED_TARGETS[-1] in row.targets
        }
        assert new_target == {(None, 101)}


class TestBuildReport:
    def test_missing_base_says_there_is_nothing_to_compare(
        self, tmp_path: Path
    ) -> None:
        report = build_report(tmp_path / "missing")
        assert report.startswith("## Prompt size report")
        assert "No base" in report

    def test_measures_base_with_its_own_variables_and_head_overlays(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        overlay = Path("/work/overlay/prompts")
        monkeypatch.setattr(
            size_report, "_size_guard_roots", lambda: [HEAD_ROOT, overlay]
        )
        calls: list[tuple[list[Path], Path | None]] = []

        def fake_check(
            roots: list[Path],
            *,
            targets: tuple[str, ...] = (),
            vars_root: Path | None = None,
        ) -> CheckResult:
            calls.append((roots, vars_root))
            value = 100 if vars_root else 120
            return CheckResult(True, [_artifact(roots[0], value)], [], "")

        monkeypatch.setattr(size_report, "check", fake_check)
        report = build_report(tmp_path)
        assert calls == [([HEAD_ROOT, overlay], None), ([tmp_path, overlay], tmp_path)]
        assert "| rules/a.md | rule_bytes | claude-code | 100 | 120 | +20 |" in report
