# Reference

`llm-prompts <command> --help` lists every flag.

## Commands

```bash
llm-prompts install <agent>                    # install for kiro, claude-code, codex, antigravity, opencode, pi or all
llm-prompts install kiro --agent-config PATH   # also patch a Kiro agent JSON
llm-prompts install <agent> --root DIR         # use DIR as the home directory
llm-prompts update                             # pull sources, copy ready worktrees into local main, reinstall installed agents
llm-prompts update --check                     # list updates only
llm-prompts update --verbose                   # also list every file changed
llm-prompts update --only PATH                 # reinstall only what this edited file builds
llm-prompts uninstall <agent>                  # remove installed files, hooks and config patches
llm-prompts source <agent>                     # show the source paths
llm-prompts setup [--dry-run]                  # install the tools in config.toml
llm-prompts setup <tool>                       # rebuild that tool's environment from scratch
llm-prompts setup --init                       # create the starter config
llm-prompts settings                           # edit config.toml in a terminal UI
llm-prompts settings --check                   # print the config with defaults, exit 1 on errors
llm-prompts check                              # check prompt sizes and pi extension headers
llm-prompts size-report --base-root DIR        # markdown report of prompt size changes
llm-prompts benchmark                          # see benchmark.md
llm-prompts watch gh-pr|gh-triage|cmd TARGET --until COND   # wait for a PR, a ready-PR list or a command
llm-prompts pr N --tool NAME                   # review and fix PR N until clean, then mark it ready
llm-prompts contribute list|sync|update|ready  # keep worktree branches in sync with local main and their PRs
```

- `install` runs `setup` first. `--no-update` skips it.
- `watch` exits 0 on a match, 124 on `--timeout` and 1 on an error. `--all` waits for every target. `--follow` keeps watching.
- `watch gh-pr` also takes `--until label=GLOB`, `--until conflicts`, and `--author USER|@me --repo OWNER/REPO` to follow new PRs. A value the field never takes exits 1. Each source's `--help` lists its fields.
- `pr` reviews with pi, or claude when pi is not on PATH, for at most 5 fix rounds.
- `update`, `install`, `setup`, `contribute sync --apply` and the automatic update share one lock. A second run refuses to start.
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
- Pi also gets extensions and seeded config. See [pi.md](pi.md).

## Config

Files live in `<root>/llm-prompts/{config,data,state,cache}`. `<root>` is `$LLM_PROMPTS_HOME`, else `$XDG_DATA_HOME/llm-prompts`, else `~/.local/share/llm-prompts`. With `--root DIR`, `<root>` is `DIR/.local/share/llm-prompts`.

Files from the old `~/.config`, `~/.local/share`, `~/.local/state` and `~/.cache` `llm-prompts` folders are copied in where the new folder is missing or empty. The old files stay.

`<root>/llm-prompts/config/config.toml` lists the tools `setup` installs:

```toml
[[tools]]
name = "llm-prompts"
source = "git+https://github.com/alexfayers/llm-prompts.git"
ref = "main"        # optional: follow a branch, tag or commit instead of releases
test = "just test"  # optional, local checkouts: run after update rebases local commits
```

- `source` is a `git+` URL or a local path. A `git+` source installs its newest `vX.Y.Z` tag.
- `setup` and `update` clone a `git+` source without a `ref` into `~/.llm-prompts/<name>` and point `source` at the clone.
- A local path is installed as a copy. `update` keeps its local commits on top of the newest release.
- `setup` and `update` stop while an installed copy has edits a reinstall would lose.
- `test` runs after `update` changes a local main. A failure, or a timeout after 10 minutes, only prints a warning with how to undo it.

### Automatic updates

At session start, llm-prompts runs `llm-prompts update` in the background when updates exist, and logs to `auto-update.log` in the data dir. It skips while a session uses a local checkout or that checkout has unpublished commits or edits. A source whose update check failed stays at its installed version, and the others still update. A held tool reinstalls at its installed commit. A run that would fetch a held git dependency, or a held tool with no installed commit, stops instead. Reload the session when it finishes. Turn it off with:

```toml
[update]
auto = false
```

### Review limit

`gh pr create` is blocked once you have this many open PRs in a repo (default 5):

```toml
[reviews]
max_in_flight = 5

[reviews.repos]
"owner/repo" = 10
```

### Plugins

`[[plugins]]` installs skills and agents from a git repo with a `skills/**/SKILL.md` layout:

```toml
[[plugins]]
name = "mattpocock-skills"
source = "https://github.com/mattpocock/skills.git"
ref = "main"                      # optional
skills = ["tdd", "code-review"]   # optional, default all
```

`update` resets each plugin in `<root>/llm-prompts/config/plugin-sources/<name>` to its upstream tip. A plugin's `agents/` install for Claude Code and pi. Its `commands/`, `hooks/` and MCP or LSP servers are ignored. A built-in or overlay skill or agent wins over a plugin one with the same name.

## Overlays

An overlay is a package that adds rules, skills and agents on top of the core set. [mcp-memory](https://github.com/alexfayers/mcp-memory) is one. Register it under the `llm_prompts` entry point group:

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

Point `config.toml` at local checkouts, such as `source = "~/llm-prompts"`. `install` picks up prompt edits at once. See [CONTRIBUTING.md](../CONTRIBUTING.md).
