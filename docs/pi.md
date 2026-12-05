# Pi

`llm-prompts install pi` writes to `$PI_CODING_AGENT_DIR`, else `~/.pi/agent`.

## What gets installed

- `AGENTS.md` with the lead's rules, and one file per rule under `rules/`.
- `AGENTS.delegate.md` and `AGENTS.reader.md`: the rules for delegates and for read-only delegates. `AGENTS.writer.md`: the writer-only rules, which a cold writer gets in its first message.
- One agent definition per role, built from the rules for that role. A change applies to new agents only.
- [cline-hooks](https://github.com/fayers-ai/hooks) as a pi extension, and the pi packages in `prompts/pi/settings.json`. Packages you add yourself are left alone.
- The memory servers in `mcp.json`, from `mcp-memory install pi`.
- The extensions in `src/llm_prompts/prompts/pi/extensions/`.
- The config files in `src/llm_prompts/prompts/pi/seed/`, copied only where absent, so they stay yours to edit.

The guard hooks (`CommitGuard`, `PrimaryCheckoutGuard`, `ShellRules`, `ReviewLimitGuard`) block risky commands. `ArtifactText` blocks a commit, PR or issue text with a banned word, a non-ASCII character or a semicolon. `FullReadGuard` blocks a read of a skill, rule or workflow file that skips lines or stops before the end, and a shell `cat`, `grep`, `rg`, `head`, `tail`, `sed`, `awk`, `less`, `more`, `nl`, `bat`, `tac` or `cut` of one, until the session has read it in full. It checks only those commands, by file argument or `<` redirect. A file over the read tool's cap may be read in chunks, each starting where the last one stopped. A file the agent writes counts as read. A file read in full stays read after later edits. A recursive search of a directory is not checked. `src/llm_prompts/guards/` holds them, and `commit_guard.py` holds `CommitGuard` and `PrimaryCheckoutGuard`. `CommitGuard` also blocks a push of HEAD during a rebase, merge, cherry-pick, revert or bisect. It blocks a push of a commit with nothing beyond the default branch to another remote branch that has commits beyond it. It blocks `git push` of a non-default branch, and `gh pr create`, until the diff against `origin/HEAD` has two receipts from the pr-review skill's `filter_findings.py`. It stores one when run with `--scope`, and one when it prints `[]`. `filter_findings.py` runs `llm-prompts review-receipt` to store them. `llm-prompts contribute` checks the same receipts in a pi session, and `llm-prompts pr` stores both on a clean review. To push without a review, the user pushes from their own terminal.

`CommitGuard` also blocks `git commit` and `git push` until the repo's test command passed on the current files. `$PI_CONTEXT_TEST_CMD` sets that command. Without it, the first gate in `shared/test-gates.json` (an overlay's gates before the core ones) whose files match (on an orphan branch, only files in the index count) and whose program is on PATH, or is an executable path from the repo root, picks it, for example `just`, `make test`, `npm test`, `uv run pytest`, `cargo test`, `go test ./...` or `./gradlew test`. A repo that matches no gate has no test check.

The seeded `pi-permission-system` config asks before `git push`, `gh pr` and `gh issue` writes, llm-prompts install, setup, update, uninstall and contribute, and edits to rule files. `git commit` never asks, so a commit message holding `push` or `-f` runs. Install adds that rule once to an existing config. `net-guard` is best effort and not a security boundary. `pane-reaper` never uses `--force` or `-D`.

## Extensions

Each extension file starts with a header that says what it does and lists its commands, its `llmPrompts` keys in pi's `settings.json`, and its env vars with their defaults.

## Forks

- A reader can only read. A writer works in its own git worktree under `pi-context/worktrees`, and its commits land on the current branch. A taken worktree directory gives `<name>-2`. A team coordinates readers and writers, and can own one change from the request to a merged PR.
- A writer or team may call every tool main can except ask_user and asks, and only a team may fork. A reader may call read-only MCP tools, and never one with `write` in its name unless `forks.readMcp` names it.
- A fork's permission asks go to the top-level session, named by the fork's `PI_SUBAGENT_PARENT_SESSION`, while that session is running. Its auto-approve applies to them.
- A fork's task or message gets the text of each of main's result refs (`rc-` or `fold-`) it names, cut to a capped length.
- `agent` (`<role>[@<alias>[:<effort>]]`, such as `worker` or `reasoner@opus:xhigh`) starts a cold worker at that role's installed model and effort. It is a reader or writer by the role's installed tools, unless `role` is set.
- `branch` puts a writer or team on its own branch, which it pushes instead of landing on the current branch. A new branch starts from `base`. A branch already on origin, such as an open PR's, starts from its origin tip when `base` is left out.
- `model` starts a cold worker on that model, with a fresh session. Without it, the fork copies the session, unless the session is too large.
- `work` (a work ask key) links a fork to the ask it staffs. While a linked fork is live, the `work` tool counts that ask as staffed. A fork without `work` counts for the ask named after it, or the ask its task names. The `[work: ...]` note in fork results lists each doing ask with no live fork as stale. `fork_resume` with a task takes `work` too.
- `fork_resume`, `fork_steer` and `fork_cancel` continue, message or stop a fork. `fork_resume` with a task and `role: "writer"` turns a finished reader into a writer on its own session, in a new worktree. A finished fork over 150000 tokens of context resumes cold on the same model with a summary of its own session.
- After a reload, a restart (such as `pi --session <file>`) or a crash of the same session, main and each team resume their lost forks by themselves, unless another pi process still runs them. A fork that 3 resumes in a row leave without a reply is reported lost instead. A message `fork_steer` sends before a fork starts waits in the session, so it reaches the fork after a reload.
- `max_live` under `[forks]` in `config.toml` caps how many forks run at once in a session, counting the forks of its teams. The rest queue. A queued fork whose prompt cache expires soonest starts first, and cold forks start last.
  A queued warm fork whose copy of the lead's cache expired starts on the lead's current context, or cold on a summary when that costs less. Its result line says how long it waited.
- A team needs a `max_live` of 2 or more. Teams hold at most `max_live` - 1 slots, and each team member counts toward `max_live`.
- `--orchestrate` lets the main session only plan and delegate.

## Repair fork usage

To preview a repair of old fork usage records:

```bash
node ~/.pi/agent/extensions/pi-context/usage-sessions.ts --agent-dir ~/.pi/agent
```

Add `--apply` to apply it. First exit or `/reload` every lead that runs an older `pi-context`.
