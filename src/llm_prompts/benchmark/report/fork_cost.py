"""Compare warm and cold fork cost per cell of a `--feature warm-fork` run, and give the mean follow-up calls per role."""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from llm_prompts.benchmark.types import ResultRow

MIN_GAP = 0.10
# shortcut: two-sided 95% Student t quantiles for df 1-30, then the normal one. Switch to scipy if it becomes a dependency.
T_975 = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)  # fmt: skip
NORMAL_975 = 1.960


@dataclass(frozen=True)
class Gap:
    cold: float
    warm: float
    low: float
    high: float

    @property
    def cheaper(self) -> str | None:
        """Return the cheaper side when the interval excludes zero and the gap is over ``MIN_GAP`` of the dearer side."""
        if self.low <= 0 <= self.high:
            return None
        gap = abs(self.cold - self.warm) / max(self.cold, self.warm)
        if gap <= MIN_GAP:
            return None
        return "warm" if self.warm < self.cold else "cold"


def welch(cold: Sequence[float], warm: Sequence[float]) -> Gap:
    """Return the means and the Welch 95% interval of ``cold`` minus ``warm``."""
    va, vb = (statistics.variance(s) / len(s) for s in (cold, warm))
    se = math.sqrt(va + vb)
    df = (
        (va + vb) ** 2 / (va**2 / (len(cold) - 1) + vb**2 / (len(warm) - 1))
        if se
        else math.inf
    )
    t = T_975[int(df) - 1] if df < len(T_975) + 1 else NORMAL_975
    diff = statistics.fmean(cold) - statistics.fmean(warm)
    return Gap(
        statistics.fmean(cold), statistics.fmean(warm), diff - t * se, diff + t * se
    )


def _role(scenario: str) -> str:
    return scenario.removeprefix("feature-warm-fork-").split("-")[0]


def report(rows: Iterable[ResultRow]) -> str:
    """Return one line per cell with the gap in the summed cost of every fork in a run, then the mean follow-up calls of the busiest fork per role and side, then the count of rows skipped for a missing fork cost."""
    costs: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    starts: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    calls: dict[tuple[str, str], list[int]] = defaultdict(list)
    skipped = 0
    for row in rows:
        if not row.scenario.startswith("feature-warm-fork-"):
            continue
        if not row.fork_costs_usd or None in row.fork_costs_usd:
            skipped += 1
            continue
        side = "warm" if row.variant == "b" else "cold"
        costs[row.scenario][side].append(
            sum(c for c in row.fork_costs_usd if c is not None)
        )
        starts[row.scenario][side].extend(row.fork_start_contexts)
        calls[_role(row.scenario), side].append(max(row.fork_calls))
    lines = []
    for scenario, sides in sorted(costs.items()):
        start = {
            s: round(statistics.fmean(v)) if v else 0
            for s, v in starts[scenario].items()
        }
        if min(len(sides["cold"]), len(sides["warm"])) < 2:
            lines.append(
                f"{scenario}: cold {sides['cold']} warm {sides['warm']} start {start}"
            )
            continue
        gap = welch(sides["cold"], sides["warm"])
        lines.append(
            f"{scenario}: all-fork cost cold ${gap.cold:.4f} warm ${gap.warm:.4f}"
            f" gap 95% [{gap.low:.4f}, {gap.high:.4f}] cheaper {gap.cheaper or 'neither'}"
            f" start {start} n {len(sides['cold'])}/{len(sides['warm'])}"
        )
    for (role, side), counts in sorted(calls.items()):
        lines.append(
            f"N {role} {side}: {statistics.fmean(counts) - 1:.2f} follow-up calls of the busiest fork over {len(counts)} runs"
        )
    if skipped:
        lines.append(f"skipped {skipped} rows with no fork cost")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "results", nargs="+", type=Path, help="results.jsonl files of benchmark runs"
    )
    rows = [
        ResultRow.from_json(json.loads(line))
        for path in parser.parse_args(argv).results
        for line in path.read_text().splitlines()
        if line.strip()
    ]
    print(report(rows))


if __name__ == "__main__":
    main()
