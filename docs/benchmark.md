# Benchmark

`llm-prompts benchmark` runs claude and pi agents through scenarios on two llm-prompts refs, and reports changes in task success, peak context and cost.

```bash
llm-prompts benchmark --level light
llm-prompts benchmark --help   # every option and its default
```

Run it from an llm-prompts checkout. A ref is a commit, a branch or `:worktree`. Side A defaults to the newest stable `vX.Y.Z` release tag, or `origin/main` without one or with `--feature` or `--b-drop`. Side B defaults to `HEAD`, the committed tree. Pass `--b :worktree` to run uncommitted and untracked files too. Each run has its own memory server and config, so yours are never touched. Runs need `sandbox-exec` (macOS) or `bwrap` (Linux), unless `--no-os-sandbox` is given.

With `--absolute`, only ref B runs. The gate checks each scenario's pass rate against `--min-pass-rate`, a fraction above 0 and at most 1 (default 1). Without `--repeats` each scenario runs once, so pass `--repeats` for a rate below 1 to differ from 1. A failed budget check counts as a failure. Prompt size is not compared.

## Exit codes

- `0`: no regression.
- `1`: a regression, or in an `--absolute` run a pass rate below the minimum.
- `2`: the run stopped, every run errored, or one side only had startup errors.

## Output

A run ends with a table comparing A and B per scenario and agent. The run folder under `~/.local/state/llm-prompts/benchmark/runs/` holds `results.jsonl` (one row per run), `report.md` and `report.json` (the comparison and gate result), and one folder per run with its agent log, trace, memory and workspace.

## Scenarios

Each scenario is a TOML file in `src/llm_prompts/benchmark/scenarios/`, with its workspace in `fixtures/`. The existing files show the format. `src/llm_prompts/benchmark/types.py` defines the fields and gate defaults, and `scenarios/checks/` the check kinds.
