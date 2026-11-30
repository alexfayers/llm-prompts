# Benchmark

`llm-prompts benchmark` runs claude and pi agents through scenarios on two llm-prompts refs, and reports changes in task success, peak context and cost.

```bash
llm-prompts benchmark --level light
llm-prompts benchmark --help   # every option and its default
```

Run it from an llm-prompts checkout. A ref is a commit, a branch or `:worktree`. Side B defaults to `HEAD`, the committed tree. Pass `--b :worktree` to run uncommitted and untracked files too. Each run has its own memory server and config, so yours are never touched. Runs need `sandbox-exec` (macOS) or `bwrap` (Linux), unless `--no-os-sandbox` is given.

## Exit codes

- `0`: no regression.
- `1`: a regression.
- `2`: the run stopped, every run errored, or one side only had startup errors.

## Output

A run ends with a table comparing A and B per scenario and agent. The run folder under `~/.local/share/llm-prompts/llm-prompts/state/benchmark/runs/` holds `results.jsonl` (one row per run), `report.md` and `report.json` (the comparison and gate result), and one folder per run with its agent log, trace, memory and workspace.

## Scenarios

Each scenario is a TOML file in `src/llm_prompts/benchmark/scenarios/`, with its workspace in `fixtures/`. The existing files show the format. `src/llm_prompts/benchmark/types.py` defines the fields and gate defaults, and `scenarios/checks/` the check kinds.
