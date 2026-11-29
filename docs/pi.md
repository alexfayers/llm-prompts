# Pi

`llm-prompts install pi` writes to `$PI_CODING_AGENT_DIR`, else `~/.pi/agent`.

## What gets installed

- `AGENTS.md` with the lead's rules, and one file per rule under `rules/`.
- `AGENTS.delegate.md` and `AGENTS.reader.md`: the rules for delegates and for read-only delegates.
- One agent definition per role, built from the rules for that role. A change applies to new agents only.
- [cline-hooks](https://github.com/alexfayers/cline-hooks) as a pi extension, and the pi packages in `prompts/pi/settings.json`. Packages you add yourself are left alone.
- The memory servers in `mcp.json`, from `mcp-memory install pi`.
- Seeded config files, copied only where absent, so they stay yours to edit.

## Guard hooks

| Hook | Blocks |
|---|---|
| `CommitGuard` | A commit or push until the repo's test command passed on the current files. A push with uncommitted changes. The command is `PI_CONTEXT_TEST_CMD`, else the one `shared/test-gates.json` detects. A gate there gives a `command` or a `pattern` regex. |
| `PrimaryCheckoutGuard` | Commands that change a primary checkout (commit, reset, rebase, push, `gh pr create`). Running the same command again lets it through. |
| `ShellRules` | `set -o errexit`, a bare `set -e`, killing by port, Docker volume removal, and inline Python or Node JSON parsing. It removes `-e` from other `set` calls and runs the command. |
| `ReviewLimitGuard` | `gh pr create` at the review limit. See [Review limit](reference.md#review-limit). |

## Seeded config

| File | Effect |
|---|---|
| `extensions/pi-permission-system/config.json` | [pi-permission-system](https://www.npmjs.com/package/@gotgenes/pi-permission-system) asks before `git push`, `gh pr` and `gh issue` writes, `llm-prompts install/setup/update/uninstall/contribute`, and edits to rule, skill, workflow and agent files. Install removes `yoloMode`, which the extension no longer reads. |
| `zentui.json` | [pi-zentui](https://www.npmjs.com/package/pi-zentui) statusline. Change it with `/zentui`. |
| `compact-tools.json` | [pi-compact-tools](https://www.npmjs.com/package/pi-compact-tools) style. Change it with `/compact-tools`. |
| `net-guard.json` | `mode` and `allow` list for `net-guard`. |
| `context-total.json` | `footer` and `intervalSeconds` for `context-total`. |
| `pane-reaper.json` | `enabled` and `intervalSeconds` for `pane-reaper`. |
| `web-search.json` | Turns off the pi-web-access `source_check` tool. |

## Extensions

Each file in `src/llm_prompts/prompts/pi/extensions/` starts with a header that lists its commands, config and env vars.

| Extension | Effect |
|---|---|
| `already-seen` | Replaces a repeated `read`, `grep`, `find` or `ls` result with a short receipt. |
| `cache-miss-notice` | Says why a request rewrote the prompt cache. |
| `cache-warming` | Keeps the prompt cache warm while board work or a fork is live. |
| `cd` | `/cd <dir>` and `change_dir` move the session to another directory. |
| `checkpoint` | `checkpoint` tool: mark a point, then rewind the steps since it into a summary. |
| `codemode-error-header` | Puts the first error line of a failed `codemode` script in its header. |
| `codemode-sleep` | `tools.sleep({ ms })` in `codemode`, up to 10 minutes. |
| `codemode-wait-until` | `waitUntil(check, { intervalMs, timeoutMs })` in `codemode`. |
| `compact-now` | `compact_now` tool. |
| `consult` | `consult` tool: asks an expert model one question with evidence, in a fresh context. |
| `context-fold` | Replaces old tool results with stubs once the prompt cache has expired. |
| `context-total` | `/context-total` shows context and cost for the session and its forks. |
| `diff-preview` | Shows the change of an `edit` or `write` in the permission prompt. |
| `herdr-forks-working` | Shows the Herdr pane as working while forks run and main is idle. Needs `-extensions/herdr-agent-state.ts` in pi's `extensions` setting, which install offers once. |
| `herdr-permission-blocked` | Shows the Herdr "?" state while a permission prompt waits. |
| `hide-tools` | Hides board and process tools in non-interactive sessions. |
| `load-when` | Loads `load_when` and `paths` rules when their condition holds. |
| `mcp-hints` | Adds MCP tool schemas and parsed results for `codemode` scripts. |
| `net-guard` | Blocks or logs network calls from packages not in the `allow` list. Best effort, not a security boundary. |
| `pane-reaper` | In Herdr, kills processes left by closed panes and removes merged worktrees. It never uses `--force` or `-D`. `/pane-reaper on\|off`. |
| `pending-asks` | `asks` tool: pins questions waiting for you above the editor. `/answer` or `ctrl+shift+a` answers one. |
| `permission-box` | Shows the permission prompt as one centred box. |
| `pi-context` | `fork` tools: run reader, writer or team delegates in the background. Also the `--orchestrate` flag, and `/ghost save <name>`, `/ghost list` and `ghost_run` to save and replay a run's tool calls. |
| `popup-defer` | `/popup-defer on\|off\|<ms>` defers dialogs while you type. |
| `prompt-cache-stabilizer` | Keeps the system prompt stable between turns. |
| `result-cap` | Cuts long tool results and adds `result_fetch` and `result_query` to read them. |
| `reload-now` | `reload_now` tool. |
| `session-telemetry` | Sends the `pi_session` and `pr_opened` events. See [telemetry.md](telemetry.md). |
| `status-shortcuts` | `board`, `status` and `asks` typed alone show state with no model call. |
| `test-output-fold` | Folds long test and build output into a summary once acted on. |
| `tower-do-patch` | `tower_do_patch` tool. |
| `tower-do-slim` | Shorter tower-do tools and board reminders. Removes other owners' tasks idle for 3 days. |
| `tower-widget` | Hides the tower-do widget. `/tower-widget` shows it. |
| `transcript` | `transcript` tool: reads entries that folds, rewinds and compaction removed. |
| `usage-ledger` | Logs one line per tool call to `usage-ledger.jsonl`. |

## Forks

- A reader can only read. A writer works in its own git worktree under `pi-context/worktrees`, and its commits land on the current branch. A team coordinates readers and writers.
- A writer or team may call every MCP tool main can. A reader may call read-only MCP tools, and never one with `write` in its name unless `forks.readMcp` names it.
- A fork's permission asks go to the top-level session, named by the fork's `PI_SUBAGENT_PARENT_SESSION`, while that session is running. Its auto-approve applies to them.
- A fork's task or message gets the text of each of main's result refs (`rc-` or `fold-`) it names, up to 20000 characters each.
- `model` starts a cold worker on that model, with a fresh session. Without it, the fork copies the session. A session over 150K tokens forks cold.
- `fork_resume`, `fork_steer` and `fork_cancel` continue, message or stop a fork.
- At most `max_live` forks run at once (`[forks]` in `config.toml`, default 10). The rest queue.
- Forks run in a systemd scope capped by `memoryMax` and `cpuQuota` where `systemd-run --user` works.
- `--orchestrate` lets the main session only plan and delegate.
- Snapshots kept in `pi-context/kept/` are deleted after 30 days, unless a usage session from the last 30 days names them.

## Settings

Under `llmPrompts` in pi's `settings.json`:

| Key | Effect |
|---|---|
| `checkpoint.nudgeTokens` | Tool-result tokens between rewind reminders (default 10000). |
| `checkpoint.shape` | `result` puts the rewind outcome in the tool result. |
| `consult.model` | `<provider>/<id>` for `consult`. Default: the session's model. |
| `forks.readMcp` | `[{tool, argsMatch?}]`: extra MCP tools a reader may call. |
| `forks.checkInMinutes` | Minutes between reports on running forks (default 5, `0` off). |
| `forks.privateNames` | Patterns a writer's commits must not contain to land. |
| `forks.memoryMax`, `forks.cpuQuota` | Fork resource caps, such as `16G` and `400%`. |
| `forks.mcpProxy` | `false` gives each fork its own MCP servers. |
| `orchestrate.mcp` | MCP tools allowed under `--orchestrate`. |

Environment variables:

| Variable | Effect |
|---|---|
| `PI_CONTEXT_TEST_CMD` | Test command for `CommitGuard`. |
| `PI_CONTEXT_CHECKPOINT_NUDGE=off` | No rewind reminders in delegates. |
| `PI_CONTEXT_SHARED=off` | Hides the `shared` and `tasks` fork parameters. |
| `CONTEXT_FOLD=off\|dry\|run-end` | Turns off context folding, only records it, or also folds when a run ends. |
| `CONTEXT_FOLD_IDLE=off` | No fold after the cache expires. |
| `CONTEXT_FOLD_KEEP_TOKENS` | Newest tokens a fold keeps (default 40000). |
| `CONTEXT_FOLD_IDLE_MIN_TOKENS` | Least saving for a fold (default 5000). |
| `RESULT_CAP_CHARS` | Result size that `result-cap` cuts (default 6000). |
| `TOWER_DO_PATCH_TIMEOUT_MS` | `tower_do_patch` timeout (default 60000). |
| `AWS_BEDROCK_FORCE_CACHE=1` | Treats Bedrock models with no Claude name as cached in cost estimates. |
| `PI_CACHE_RETENTION=long` | One-hour prompt cache. |

## Repair fork usage

To preview a repair of old fork usage records:

```bash
node ~/.pi/agent/extensions/pi-context/usage-sessions.ts --agent-dir ~/.pi/agent
```

Add `--apply` to apply it. First exit or `/reload` every lead that runs an older `pi-context`.
