# Telemetry

llm-prompts sends anonymous events to PostHog (EU). PostHog derives a coarse location from the sender's IP address.

## Turn it off

Set `DO_NOT_TRACK=1`, `LLM_PROMPTS_NO_TELEMETRY=1` or `CI`, or set `enabled = false` under `[telemetry]` in `config.toml`.

- Nothing is sent, written or printed while no agents are installed, or with `--root`.
- The first run with an agent installed sends nothing and prints a notice.
- Dev runs send nothing and leave the opt-out choice as it is: `benchmark`, every `just` recipe, any run with `LLM_PROMPTS_DEV_RUN=1`, and any run whose code or working directory is in an llm-prompts checkout other than the llm-prompts source in `config.toml`, such as a fork worktree. Such a run also counts as a dev run when `config.toml` has no local llm-prompts source.
- `LLM_PROMPTS_TELEMETRY_DEBUG=1` prints each event and sends it before the command exits.

## Never sent

Paths, usernames, hostnames, repo names, PR numbers, branches, titles, review text, names of overlays not installed from a public github.com repo, prompt or config contents, and local commits not on `origin/main`.

## Events

- Each command sends one event: the command and its flag names (never their values), agent names, tool and public overlay versions, outcome, duration, platform, a random run id and a random install id. It adds who started it: `manual`, `auto` for the automatic update, `hook` for a run started by an agent hook or extension, such as the startup check or the reinstall after an edit, or `setup` for `setup` and `install`. An early exit adds one code from a fixed list. A failed pi install step adds one code: the name of a public pi package llm-prompts installs, `cline-hooks` or `other`. A failed update step adds one kind: `conflict`, `timeout`, `auth`, `network`, `npm_exit`, `size_guard`, `dirty`, `crash` or `other`. `contribute` adds its subcommand: `list`, `sync`, `ready`, `update`, `check-body` or `other`. `update` adds the seconds of each stage it ran: `pull`, `setup`, `install` and `finish`.
- A failure sends a second event with the exception types and the llm-prompts, cline-hooks and mcp-memory stack frames. Only llm-prompts and cline-hooks send a message, cut short and with local values removed.
- Session events cover session start, the startup update check, pi session usage, PRs opened and `llm-prompts pr` review loops. They hold counts, timings, fixed codes, tool versions and platform fields.
- A failed command sends only its exit status. Ctrl-C sends no failure event.
- A message from mcp-memory or any other tool sends `<message withheld>`.
- A `session_end` name that no public source ships counts as `other`. Agent names also pass as fixed codes: a pi fork's role and mode, such as `fork:reader:cold` or `fork_resume:writer`, never its name, `spawn_agent` for an agent call with no subagent type, and Claude Code's built-in subagent types.
- `pi_session` is sent only if an llm-prompts command recorded the opt-out choice in the last 24 hours.
- Overlay versions come from an anonymous GitHub API call.
- Telemetry stays anonymous. PostHog links each event to a person keyed by the random install id. llm-prompts sets no person properties, so the person holds no name unless you name it yourself in PostHog, such as with a `known_as` property.

`src/llm_prompts/common/telemetry.py` and the pi extension `session-telemetry.ts` build the events.

Each event waits in a `telemetry-spool` folder in the llm-prompts state folder until it is posted, so the next command posts it if a sender is killed. The spool keeps a capped number of recent events (see `SPOOL_MAX_*` in `src/llm_prompts/telemetry_core.py`), and opting out empties it.

## Local file

Each command run with agents installed and without `--root` writes `telemetry.json` to `~/.local/state/llm-prompts`. It holds your opt-out choice, its time, the install id and the overlays found public. mcp-memory reads it, so it follows the same opt-out and install id. The file is never sent. `llm-prompts settings --check` prints the install id, which PostHog shows as the person's distinct ID. That person also holds the coarse location PostHog derives.

[Public totals](https://eu.posthog.com/shared/qdUBSB6XFctcGy5jzZ4TCqeNN3UXcQ)
