import json
from pathlib import Path

import pytest

from llm_prompts.benchmark.report.fork_cost import NORMAL_975, main, report, welch
from llm_prompts.benchmark.types import ResultRow


def _row(scenario: str, variant: str, cost: float | None, calls: int) -> ResultRow:
    return ResultRow.from_json(
        {
            "run_id": "r",
            "cell_id": f"{variant}-{cost}",
            "variant": variant,
            "ref": "x",
            "commit": "x",
            "agent": "pi",
            "model": "m",
            "scenario": scenario,
            "level": "heavy",
            "repeat": 0,
            "passed": True,
            "fork_costs_usd": [cost],
            "fork_calls": [calls],
            "fork_start_contexts": [1000],
        }
    )


def test_a_clear_gap_over_ten_percent_names_the_cheaper_side() -> None:
    assert (
        welch([1.0, 1.1, 0.9, 1.0, 1.05], [0.5, 0.55, 0.45, 0.5, 0.52]).cheaper
        == "warm"
    )


def test_overlapping_samples_name_no_cheaper_side() -> None:
    assert welch([1.0, 1.5, 0.5, 1.2, 0.8], [1.1, 0.6, 1.4, 0.9, 1.0]).cheaper is None


def test_a_significant_gap_under_ten_percent_names_no_cheaper_side() -> None:
    assert welch([1.0, 1.001, 0.999], [0.95, 0.951, 0.949]).cheaper is None


def test_the_report_gives_each_cell_and_the_follow_up_calls_per_role() -> None:
    rows = [
        _row("feature-warm-fork-reader-small", "a", cost, 3) for cost in (1.0, 1.1, 0.9)
    ] + [
        _row("feature-warm-fork-reader-small", "b", cost, 5) for cost in (0.5, 0.6, 0.4)
    ]

    lines = report(rows).splitlines()

    assert "cheaper warm" in lines[0]
    assert lines[1:] == [
        "N reader cold: 2.00 follow-up calls of the busiest fork over 3 runs",
        "N reader warm: 4.00 follow-up calls of the busiest fork over 3 runs",
    ]


def test_a_cell_with_under_two_runs_a_side_lists_its_costs_without_a_gap() -> None:
    rows = [
        _row("feature-warm-fork-reader-small", "a", 1.0, 2),
        _row("feature-warm-fork-reader-small", "b", 0.5, 2),
        _row("feature-warm-fork-reader-small", "b", 0.6, 2),
    ]

    assert report(rows).splitlines()[0] == (
        "feature-warm-fork-reader-small: cold [1.0] warm [0.5, 0.6] start {'cold': 1000, 'warm': 1000}"
    )


def test_rows_with_no_or_unknown_fork_cost_are_counted_as_skipped() -> None:
    rows = [
        _row("feature-warm-fork-reader-small", "a", None, 2),
        ResultRow(variant="b", agent="pi", scenario="feature-warm-fork-reader-small"),
        ResultRow(variant="b", agent="pi", scenario="other"),
    ]

    assert report(rows) == "skipped 2 rows with no fork cost"


def test_over_thirty_degrees_of_freedom_uses_the_normal_quantile() -> None:
    cold, warm = [1.0, 2.0] * 20, [1.0, 2.0] * 20

    gap = welch(cold, warm)

    half = NORMAL_975 * (2 * (0.25 * 40 / 39) / 40) ** 0.5
    assert (gap.low, gap.high) == pytest.approx((-half, half))


def test_main_prints_the_report_of_the_given_results(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    results = tmp_path / "results.jsonl"
    results.write_text(
        json.dumps(_row("feature-warm-fork-reader-small", "a", 1.0, 2).to_json()) + "\n"
    )

    main([str(results)])

    assert capsys.readouterr().out.startswith(
        "feature-warm-fork-reader-small: cold [1.0]"
    )
