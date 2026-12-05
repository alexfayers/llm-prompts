# Reference

`llm-prompts --help` lists every command, and `llm-prompts <command> --help` lists its flags and defaults.

- `install` sets up a new agent. `update` applies changes to installed agents.
- `install` runs `setup` first. `--no-update` skips it.
- `watch` exits 0 on a match, 124 on `--timeout` and 1 on an error.
- `watch --json` prints each match and timeout as one JSON object per line: `{"source", "condition", "fields"}`. `fields` holds every field the source read on that poll, and a timeout's `condition` is `timeout`.
- `watch gh-pr` keeps `ci` at `pending` while a commit status is pending, except contexts in `ignore_statuses` under `[watch]` in `config.toml`.
- `watch gh-pr` reports `branch`, `base`, `draft`, `auto_merge`, `ready` (not a draft, with `ci=pass`) and `blocked` (a `blocked*` label other than `blocked:dependencies`). `ci` is `approval` while a check suite waits for a maintainer to approve its runs, and `contribute ready` then leaves the PR as it is. `ci` is `cancelled` when no check or workflow run is still queued or running and a cancelled job has no newer run, so the run needs `gh run rerun`. `--until ci` also stops on `ci=cancelled` and `ci=approval`. `merged` is `true` only for a merge into the default branch, so a stacked PR merged into another branch reports `state=CLOSED merged=false`.
- `watch gh-pr --until ready` stops on `ready=true`, and `--until approval` stops on `ci=approval`. `--until blocked` stops on `blocked=true`.
- `watch gh-pr` and `watch gh-issue` read a bare number in the repo of the only `--repo`. With several `--repo`, give `owner/repo#N`.
- `watch gh-pr --until comments` stops on a new issue or inline review comment from a person or Copilot, not another bot, whose body does not start with `[LLM]`. It also skips the PR author's replies in review threads, and the repo owner's approval comment, read from `approvalComment` in the repo's `.github/review.json`.
- `watch gh-issue` watches issue targets, and with `--repo` and `--follow`, given filters or no targets, every open issue there that `--author`, `--assignee` and `--label` match, and those closed since the last poll, leaving out Renovate's Dependency Dashboard issues unless `--label dependency-dashboard` is given. It reports `state`, `closed`, `labels`, `assignees`, `comments` and `updated`. Its aliases are `closed`, `comments`, `update` and `labels`. `comments` skips bot comments other than Copilot's and those starting with `[LLM]`.
- `update`, `install`, `setup`, `contribute sync --apply` and the automatic update share one lock. A second run refuses to start.
- `contribute sync --apply` rebases a branch onto `origin/main` before it pushes it, unless its PR is approved. It then runs the repo's CI checks on a clean clone of the branch: `uv sync --locked` and `pnpm install --frozen-lockfile` where their lockfile exists, `just`, and `just bench-diff <base>` where the justfile has that recipe. On a failure it prints the failing command's output tail and does not push.
- `contribute sync --apply` opens each new PR as a draft, or ready for review once `--reviewed BRANCH` recorded its branch. It force-pushes a rewritten branch to its open PR, draft or not, while the remote branch is unchanged since the last sync.
- `contribute sync --apply` deletes unrecorded `<login>/` branches that no worktree has checked out, rebases or bisects and whose own commits are on `origin/main`, `backup/` branches on `origin/main` that have not moved for 7 days, and the `refs/remotes/pr/` refs that no remote fetches. Without `--apply` it counts them and names the first few. A `--branch` run skips this.
- `update` stops before it installs when a pull or copy fails. A conflict in a copy leaves `main` as it is and prints the worktree to resolve it in.
- `uninstall` also removes the cline-hooks hooks and the mcp-memory server it added. It keeps the memory service unless `install` created it and no other agent uses it.

## What gets installed

| Kind | What it is | Where it goes |
|---|---|---|
| Rules | Always-read instructions | Kiro: one file each in `~/.kiro/steering/`. Claude Code: `~/.claude/rules/llm-prompts.md`. Others: one `AGENTS.md` |
| Skills | `SKILL.md` folders read before a kind of task | Symlinked, so edits show at once |
| Workflows | Step-by-step procedures | Pi only, as prompt templates |
| Agents | Subagent definitions | Claude Code and pi |
| Permissions | `allow`, `ask` and `deny` rules | Claude Code's `~/.claude/settings.json` |

- Permissions: `install` adds only the rules you do not have. A rule you remove is not added again. `uninstall` removes only the rules it added.
- Claude Code agents also install as `<role>-low`, `<role>-mid` and `<role>-deep`, for lookup, mechanical and judgment work.
- Pi also gets extensions and seeded config. See [pi.md](pi.md).

## Config

Files live in the `llm-prompts` folder of `$XDG_CONFIG_HOME`, `$XDG_DATA_HOME`, `$XDG_STATE_HOME` and `$XDG_CACHE_HOME`, else of `~/.config`, `~/.local/share`, `~/.local/state` and `~/.cache`. `<config>` is the first of these. With `$LLM_PROMPTS_HOME` set, they live in `$LLM_PROMPTS_HOME/llm-prompts/{config,data,state,cache}`. With `--root DIR`, the default folders sit under `DIR`.

`llm-prompts doctor` lists files that llm-prompts, cline-hooks and mcp-memory left at their old paths, such as `~/.local/share/llm-prompts/<tool>/{config,data,state,cache}`. Nothing reads them. It deletes none.

`<config>/config.toml` lists the tools `setup` installs:

```toml
[[tools]]
name = "llm-prompts"
source = "~/.llm-prompts/llm-prompts"
ref = "main"        # optional: follow a branch, tag or commit instead of releases
test = "just test"  # optional, local checkouts: run after update rebases local commits
```

- `source` is a local path. `install.sh` clones each tool into `~/.llm-prompts/<name>` at its newest `vX.Y.Z` tag, and the starter config lists those clones. `setup` clones a listed clone that is missing. Both clone from `$LLM_PROMPTS_REPO_BASE/<repo>.git` when it is set, else from `https://github.com/fayers-ai`.
- `setup` and `update` move a git URL source from an older config to a clone in `~/.llm-prompts/<name>` and point `source` at the clone. A clone of a source with a `ref`, or an `@ref` in its URL, checks out that ref, and `ref` keeps it following that branch, tag or commit.
- When a git URL source cannot move to a clone, `setup` and `update` stop and say how to fix it.
- A local path is installed as a copy. `update` keeps its local commits on top of the newest release.
  When some conflict with it, `update` saves `main` on a `llm-prompts/conflict-<sha>` branch, keeps only the commits that apply cleanly on `main` and prints how to reapply the rest.
  `update` stashes uncommitted edits and untracked files while it syncs and restores them after. When they would not apply on the synced main, main stays at its version with the edits in place, and `update` holds that source. Edits that change while it syncs stay in the stash, and `update` prints how to reapply them.
- `setup` and `update` stop while an installed copy has edits a reinstall would lose.
- When a source, a plugin or the tool env cannot update, `update` keeps it at its installed version and updates the rest. It then prints `Updated except:` with each cause and exits 3.
- When a reinstall leaves the tools unable to start or missing a script, `setup` and `update` put back the previous install. If an update is killed before it ends, run `llm-prompts-recover` to put it back.
- `test` runs after `update` changes a local main. A failure or a timeout only prints a warning with how to undo it.
- `llm-prompts settings --check` prints every key with its default and the telemetry install id.
- `llm-prompts settings` runs inline under the shell output and shows the settings as one list, with each `reviews.repos` repo and each `[[tools]]` and `[[plugins]]` entry on its own lines. Enter switches a true/false setting or edits a value, `a` adds a repo or an entry, `d` resets a value or removes a repo or an entry, shift+up and shift+down move an entry, and ctrl+s reviews and saves.
- `llm-prompts settings` also shows and edits the settings of cline-hooks and mcp-memory, and saves each to that tool's own config file. A tool lists its settings through an `llm_prompts.settings` entry point named after it. That entry point returns `{"config_file": ..., "schema": ...}`, where `schema` is the JSON schema of its settings. A tool without one shows `<tool>: update it to show its settings`. It edits top-level booleans, numbers, strings and lists of those, with list items separated by commas or written as a TOML array. It shows a table or a field of several types as not editable here, and marks a file value its schema rejects as invalid.

### Automatic updates

At session start, llm-prompts runs `llm-prompts update` in the background when updates exist, and logs to `auto-update.log` in the data dir. The log names each held checkout, and a blocked run adds one line naming what blocked it and why, unless another update or update check is running. Only the latest blocked line stays. It syncs local commits and edits the way `llm-prompts update` does. It holds a local checkout a live session uses, and a plugin checkout with unpushed commits or edits, at its installed version, and the others still update. The start-up note names each held source. A source whose update check failed stays at its installed version, and the others still update. A held tool reinstalls at its installed commit. A run that would fetch a held git dependency, or a held tool with no installed commit, keeps the tool env at its installed version. Reload the session when it finishes. Turn it off with:

```toml
[update]
auto = false
```

### Review limit

`gh pr create` is blocked once you have this many open PRs in a repo. PRs in the merge queue do not count. While any pi session is AFK, `limit_factor` under `[afk]` scales the limit and the fork limit for every session and agent. It defaults to 1 (no change). A value above 1 raises them and a value below 1 lowers them, rounded down to at least 1:

```toml
[reviews]
max_in_flight = 5

[reviews.repos]
"owner/repo" = 10

[afk]
limit_factor = 2
```

### Code quality checks

These settings decide where the code-quality checks of LLM-written code run: in repos created after you turn this on, and in repos listed under `[quality.repos]`. The first run that sees `enabled = true` saves the time in `quality-since` in the state dir. Delete that file to reset it. `agent_gate` blocks `git push` while the branch's changes against the default branch have findings. Both default to false. The checks run ruff from `PATH` on Python, the repo's `node_modules` eslint on TypeScript and JavaScript, and pylint from the repo's `.venv` or `PATH` for duplicate Python code. A check is skipped where its tool is missing. They also flag a new code file that takes a non-root folder to 8 files or more, when the change grows that folder. The limits apply where the repo's own ruff or eslint config sets none, and the checks flag changed code over them:

```toml
[quality]
enabled = true
agent_gate = false
max_file_lines = 400
max_function_size = 50
max_complexity = 10
max_test_ratio = 3
min_test_ratio_lines = 10

[quality.repos]
"owner/repo" = true
```

A file over `max_file_lines` is flagged only when the change grows it. A Python file grows when it gains statements other than imports. Any other file grows when it gains lines. A change is flagged for having over `max_test_ratio` test lines per source line only when it adds at least `min_test_ratio_lines` source lines. Every code-quality check skips files that `.gitattributes` marks `linguist-generated`.

### No-yap mode

The `no-yap` skill makes the agent tell you only what you must decide, answer or do. Say "use no-yap" or run the `no-yap` skill to turn it on for a session, and say "stop no-yap" to turn it off. Pi keeps that choice after compaction. Other agents may lose it after compaction. Turn it on in every session with:

```toml
[output]
no_yap = true
```

### Work limit

In pi, each session works on at most this many of your asks at once and queues the rest (default 3). Every turn lists each ask marked doing with no live fork or background process. Each work reply and the work note also flag a doing ask whose forks all finished, and a waiting ask with a fork that finished since it waited:

```toml
[work]
max_in_flight = 3
```

### Maintenance mode

Maintenance mode makes the lead handle every PR watch, run retrospectives and look for improvements to the agent setup. It may open issues for setup problems without asking. In pi, each failed tool call is listed, and the lead starts an investigation fork for each new class of failure. It is off by default:

```toml
[maintenance]
enabled = true
```

### Claude Code plugin skills in pi

Pi loads the skills of every Claude Code plugin enabled in `~/.claude/settings.json` (default on). Turn it off when a pi extension adds those skills only in the repos where they apply:

```toml
[pi]
claude_plugin_skills = false
```

### Claude Code mods

Installs the `fai` plugin into `~/.claude/skills/fai` as a Claude Code skills-directory plugin (default off). Its mod adds the context use, the prompt cache and the pending asks to the status line, and an `asks` tool to pin and resolve them. It also adds two commands that answer without a model turn:

- `/asks` lists the pending asks.
- `/state` shows the git branch, its tracking state, the dirty file count and the pending asks.

The mod needs Claude Code 2.1.287 or newer, and `update` skips it with a warning on an older version:

```toml
[claude]
mods = true
```

Run `llm-prompts update` after editing the file by hand. `llm-prompts settings` runs it for you.

### Plugins

`[[plugins]]` installs skills and agents from a git repo with a `skills/**/SKILL.md` layout:

```toml
[[plugins]]
name = "mattpocock-skills"
source = "https://github.com/mattpocock/skills.git"
ref = "main"                      # optional
skills = ["tdd", "code-review"]   # optional, default all
```

`update` resets each plugin in `<config>/plugin-sources/<name>` to its upstream tip. A plugin's `agents/` install for Claude Code and pi. Its `commands/`, `hooks/` and MCP or LSP servers are ignored. A built-in or overlay skill or agent wins over a plugin one with the same name.

## Overlays

An overlay is a package that adds rules, skills and agents on top of the core set. [mcp-memory](https://github.com/fayers-ai/memory) is one. Register it under the `llm_prompts` entry point group:

```toml
[project.entry-points."llm_prompts"]
my-overlay = "my_package"
```

Prompts go in `<package>/prompts/`:

```
shared/rules/                 rules for all agents
shared/skills/                skills for all agents
shared/agents/                subagents for claude-code and pi
kiro/rules/                   kiro-only rules
claude-code/agents/           claude-code-only subagents
claude-code/permissions.json  rules for ~/.claude/settings.json
pi/settings.json              pi packages for ~/.pi/agent/settings.json
pi/extensions/                pi extensions
pi/seed/                      files copied into the pi agent dir only where absent
```

An overlay rule or workflow replaces the core one. Skill files add to the core skill. Agent frontmatter merges, `tools` are appended, and a non-blank body replaces core's. `pi/seed` JSON is deep merged over core, and other seed files replace it.

## Kiro

Kiro needs an agent config that points at the installed files:

```bash
llm-prompts install kiro --agent-config ~/.kiro/agents/my-agent.json
```

This adds the steering files and skills. When cline-hooks and mcp-memory are installed, it also adds the hooks, the memory server and auto-approval for the memory tools. To start from scratch, create the file with `{"name": "my-agent", "description": "My agent", "tools": ["*"]}` first.

## Development

Point `config.toml` at local checkouts, such as `source = "~/llm-prompts"`. `update` picks up prompt edits at once. See [CONTRIBUTING.md](../CONTRIBUTING.md).
