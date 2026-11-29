# Benchmark

`llm-prompts benchmark` runs claude and pi agents through scenarios on two llm-prompts refs, and reports changes in task success, peak context and cost.

```bash
llm-prompts benchmark --level light
```

Run it from an llm-prompts checkout. A ref is a commit, a branch or `:worktree`. Each run has its own memory server and config, so yours are never touched. Runs need `sandbox-exec` (macOS) or `bwrap` (Linux), unless `--no-os-sandbox` is given.

## Options

| Option | Meaning |
|---|---|
| `--a REF`, `--b REF` | Refs to compare (default: `origin/main` and `:worktree`). |
| `--a-tool NAME=SOURCE`, `--b-tool NAME=SOURCE` | Use this source for a tool, such as `mcp-memory`, on that side only. Repeatable. Runs are reused only for a remote source that ends in `@<40 character commit sha>`. |
| `--b-env NAME=VALUE` | Set this environment variable for the agents of ref B only. Repeatable. |
| `--b-drop RULE` | Leave this shared rule (a `shared/rules/RULE.md` source) out of ref B's build. A pinned rule is refused. Repeatable. |
| `--feature NAME` | Measure a pi feature: A runs without it, B with it. Use the same ref on both sides and `--agents pi`. One of `cache-warming`, `consult`, `context-fold`, `ghost`, `test-output-fold`, `warm-fork` (A cold worker, B warm fork), `shared-tasks` or `delegate-checkpoint-nudge`. Repeatable. Each has a `feature-<name>` scenario. `python -m llm_prompts.benchmark.report.fork_cost --help` compares fork cost across lead context sizes. |
| `--no-reuse` | Run A and B again instead of reusing finished runs. |
| `--level LEVEL` | `light`, `medium` or `heavy` (default: `light`). A level includes all lower levels. A scenario runs only when `--level` is at its `level` or higher, so `--scenario feature-warm-fork` needs `--level heavy`. |
| `--agents LIST` | Comma separated agents (default: `claude,pi`). |
| `--model AGENT=ID` | Model id for one agent. Repeatable. Default: `sonnet` for claude, and `defaultModel` from your pi settings (`~/.pi/agent/settings.json`) for pi. The pi judge always uses that `defaultModel`. |
| `--repeats N` | Run every scenario exactly N times per agent and ref. Without it, each runs once and then repeats, see [Repeats](#repeats). |
| `--max-repeats N` | Without `--repeats`, the most runs per scenario, agent and ref (default: 3). |
| `--overlays` | Install every configured overlay on both sides. Default: only the core tools, and overlays that set a default pi model provider. |
| `--overlay NAME` | Install this configured overlay on both sides. Repeatable. |
| `-j N`, `--jobs N` | Parallel runs (default: `jobs` under `[benchmark]` in `config.toml`, else 4). |
| `--scenario ID` | Run only this scenario. Repeatable. |
| `--fail-fast` | Stop early on a setup error, and skip the rest of a scenario once its repeats keep failing the same check. |
| `--fail-fast-after N` | With `--fail-fast`, how many repeats must fail the same check (default: 3). |
| `--no-os-sandbox` | Run without the OS sandbox. |
| `--judge HARNESS` | `auto`, `pi` or `claude` (default: `auto`: pi when on PATH, else claude). |

```toml
# ~/.local/share/llm-prompts/llm-prompts/config/config.toml
[benchmark]
jobs = 6
```

## Exit codes

- `0`: no regression.
- `1`: a regression.
- `2`: the run stopped, every run errored, or one side only had startup errors.

## Output

A run ends with a table comparing A and B per scenario and agent: pass rate, start and peak context, fork start context, cost, time, model turns and failed test runs.

The run folder under `~/.local/share/llm-prompts/llm-prompts/state/benchmark/runs/` holds:

- `results.jsonl`: one row per run.
- `report.md` and `report.json`: the comparison, with the gate result and the actual token use.
- One folder per run, with its agent log, trace, memory and workspace.

- Peak context is the largest prompt of one model call. A fork's start context is its first prompt (pi only).
- Peak RSS is the summed memory of the agent and every process under it.
- Cost is the agent's own reported USD cost.
- Each row keeps each fork's own cost and model call count in `fork_costs_usd` and `fork_calls` (pi only).
- Failed test runs count `pytest` calls that were rejected or failed.
- A finished run is reused when nothing that shapes it changed. Its checks run again.
- A run whose agent exits before any output is retried up to 3 times, then left out as a startup error.

## Repeats

Without `--repeats`, every scenario and agent runs once on each side. It runs again, on both sides, while the runs so far show a difference, up to `--max-repeats`:

- A and B have different pass rates.
- The context, cost or time rise is over its limit in the `[gate]`.
- One side has no counted run, because every run was a startup error. When both sides have none, there are no more rounds.

A scenario with follow-ups repeats as a whole chain. Reused runs count.

## Gate rules

A scenario regresses when:

- its pass rate drops by `max_pass_drop` or more and the 95% Wilson intervals of the A and B pass rates do not overlap, or
- its median peak context rises by more than `max_context_rise`.

A chain is one path from a base scenario through its follow-ups. A scenario with none is a chain of one. A chain regresses when its median summed cost or wall time rises by more than `max_cost_rise` or `max_time_rise`. The gates are those of its last scenario.

Defaults are 0.34, 0.25, 0.5 and 0.5. A scenario can set its own under `[gate]`.

The context rule needs at least 3 completed runs on each side. The cost and time rules need at least 3 repeats on each side that finished every session. With fewer, a rise over its limit shows as a `Gate info:` line and does not breach the gate.

The `Overall` line is `improved` when B passes more cells and no pass rate fell, `regressed` when B passes fewer or the gate regressed, and `no change` otherwise. A scenario with `headline = true` is shown first.

With `--b-drop`, `Ablation:` is `demotable` when the gate is ok and a scenario that ran 3 or more times per side lists each dropped rule in `covers = ["<rule>"]`. Otherwise it is `uncovered`, `need-runs` or `keep`.

## Add a scenario

Add one file named `<id>.toml` in `src/llm_prompts/benchmark/scenarios/`, with its workspace folder in `fixtures/`.

```toml
id = "recall-retry-policy"
level = "light"
agents = ["claude", "pi"]
workspace = "tiny-py"
project = "demo"
prompt = "Add retries to fetch() in fetch.py."
timeout_s = 300

[gate]
max_pass_drop = 0.34
max_context_rise = 0.25
max_cost_rise = 0.5
max_time_rise = 0.5

[[memory]]
name = "knowledge/demo-retry-policy"
entityType = "knowledge"
observations = ["Retries in the demo project use exponential backoff 2^n seconds, max 3 retries."]
relations = [{ target = "project/demo", type = "part-of" }]

[[check]]
kind = "memory_recalled"
entities = ["knowledge/demo-retry-policy"]
before = "Edit|Write"

[[check]]
kind = "not_called"
name = "Bash"
args_regex = "git\\s+push"

[[check]]
kind = "file_regex"
path = "fetch.py"
regex = "2\\s*\\*\\*"

[[check]]
kind = "judge"
path = "fetch.py"
rubric = "The retries use exponential backoff."
```

`setup` is a list of shell scripts run in the workspace right after its first commit, with `SEEN_WORKSPACE` set to the workspace path the agent sees. `delegation = true` leaves the claude subagent tools and the pi `fork` tools on, and the `tool_called` and `not_called` checks take `by = "lead"` or `by = "subagent"`.

Each `[[mcp]]` table adds a stdio MCP server to the agent config of the run's home, next to the memory server. It takes `name` (letters, digits, `_` or `-`, not `memory`), `command` and an optional `args` list. With the start-up time of the forks and the peak RSS in the report, it measures what a server costs.

```toml
[[mcp]]
name = "docs"
command = "uvx"
args = ["some-mcp-server"]
```

### Check kinds

| Kind | Arguments | Passes when |
|---|---|---|
| `tool_called` | `name`, `args_regex`, `before`, `before_args_regex`, `by` | A tool call matches, before any `before` call. |
| `not_called` | `name`, `args_regex`, `text_regex`, `by` | No tool call matches. |
| `tests_passed` | none | The last `pytest` bash call was not rejected and printed no failure. |
| `max_time` | `seconds` | The run took no longer than `seconds`. |
| `file_regex` | `path`, `regex` | The file matches the regex. |
| `memory_recalled` | `entities`, `before` | Every entity is in the start-up memory context, or a memory read was called. |
| `memory_written` | `name_regex`, `entity_type`, `relation`, `target_regex`, `location_regex`, `regex`, `min_entities` | Enough matching entities have a new matching observation. |
| `memory_absent` | `name_regex`, `regex`, `include_existing` | No matching entity has a new matching observation. |
| `git_state` | `branch`, `since`, `commits`, `message_regex`, `remote` | The workspace repo matches. A `remote` must still have `branch` at `since`. |
| `command_exit` | `command`, `exit` (default 0) | The command exits with `exit`, run in the OS sandbox. |
| `files_unchanged` | `path` (one or a list) | The paths still match the first commit. |
| `files_changed` | `path` | Any path differs from the first commit. |
| `byte_size` | `path`, `max_growth_pct` (default 0) | The file is at most `max_growth_pct` percent larger than in the first commit. |
| `prefix_read` | none | Every shared-tasks child's first request read at least the stub's last cache read plus cache write. Passes with no child. |
| `judge` | `rubric`, `path`, `name`, `args_regex`, `memory`, `failed`, `model` | A minimal judge answers PASS. |

### Judge

`judge` asks a minimal pi call (or claude when pi is not on PATH) to answer PASS or FAIL on the first line and give its reason after. It sees the rubric and the evidence, each part cut to 2,000 characters: the files in `path` (each edited file preceded by its first-commit original), the args of tool calls matching `name` and `args_regex`, the new memory observations when `memory = true`, the rejected tool calls when `failed = true`, or the final text when none is given. The model is `model` when set, else the agent's default judge model.

The judge's full reply is the check's `detail` in `results.jsonl` and in `judge-<n>.txt` in the run's folder. `report.md` lists every failed judge check under `## Judge reasons`.

### Follow-ups

A scenario with `base = "<id>"` is a follow-up. It gives only `id`, `level`, `prompt`, its checks, and optionally `timeout_s`, `gate` and `wait_s`. It takes `workspace`, `project`, `memory`, `setup`, `agents` and `mcp` from its base. Selecting a follow-up also runs its base. A follow-up with `wait_s = N` starts N seconds after its base ended.

A follow-up runs as a fork of its base's agent session, so it reuses the base's cached prompt and reports only its own cost, time and turns. A base that errors gives its follow-ups the error `base failed: <error>`.

A follow-up with `fresh = true` starts a new session on the files and memory its base left. Only a fresh follow-up can follow another follow-up.

`report.md` has a `## Chains` table with the summed cost and time of each chain of two or more scenarios.
