# Telemetry

llm-prompts sends anonymous events to PostHog (EU). PostHog derives a coarse location from the sender's IP address.

## Turn it off

Set `DO_NOT_TRACK=1`, `LLM_PROMPTS_NO_TELEMETRY=1` or `CI`, or set `enabled = false` under `[telemetry]` in `config.toml`.

- Nothing is sent, written or printed while no agents are installed, or with `--root`.
- The first run with an agent installed sends nothing and prints a notice.
- `LLM_PROMPTS_TELEMETRY_DEBUG=1` prints each event and sends it before the command exits.

## Never sent

Paths, usernames, hostnames, repo names, PR numbers, branches, titles, review text, names of overlays not installed from a public github.com repo, prompt or config contents, and local commits not on `origin/main`.

## Command events

Each command sends one event with:

- the command and the sorted names of its flags, never their values
- agent names, the overlay count, and the version of each overlay from a public github.com repo (found with an anonymous GitHub API call)
- tool versions before and after, each with `release` (the newest `vX.Y.Z` tag), `base` (the newest `origin/main` commit installed), `commit` (a local checkout's commit, only when it is on `origin/main`), `ahead`, `dirty`, `local` and a `label` such as `v0.11.0 +2 local dirty`
- outcome, duration, OS, Python version and schema version
- for an early exit, one code from a fixed list
- for an update that stops at `source_sync_failed`, the first failed step: `source_fetch_failed`, `source_release_failed`, `source_cleanup_failed` or `source_merge_failed`
- a random run id, a random install id, and a random event `uuid` and `timestamp` that PostHog uses to drop a repeated post

A failure sends a second event with:

- the tool versions and up to three exception types
- the file, function, module and line of each llm-prompts, cline-hooks and mcp-memory frame
- `github` or `mcp` when that service failed
- for llm-prompts and cline-hooks exceptions only, the message, cut to 200 characters, with paths, URLs, hosts, emails, IPs, long opaque strings and other local values removed. Others, mcp-memory included, send `<message withheld>`.

A failed command sends only its exit status. Exits and Ctrl-C send no failure event.

## Session events

- `startup-check`, at session start: the command fields plus `auto_update`, which is `started` or why the update did not start: `off`, `failed`, `session`, `local-changes`, `no-update`, `check-failed`, `lock-busy` or `error`. When a source's check failed, `check_failed_source` names the first one: `llm-prompts`, `cline-hooks`, `mcp-memory`, `overlay` or `plugin`.
- `update --auto`: outcome `blocked` with the `auto_update` reason, or `stopped` with `update_running`.
- `session_start`, at each main session start, resume or compaction: `frontend` (`claude-code`, `codex`, `kiro`, `pi`, `antigravity` or `other`), `source` (`fresh`, `resume`, `compact` or `other`), the tool versions and the platform fields.
- `pi_session`, when a pi session or fork that made a model call ends:
  - `role` (`main`, `reader`, `writer` or `other`) and `model_tier` (`opus`, `sonnet`, `haiku` or `other`)
  - `fork_mode`: `main` (the lead), `warm` (a copy of the lead's session), `cold` (a worker with its own model, or a fork over the size limit), `from` (a copy of a finished fork), `resume` (a fork continued on its own session) or `other`
  - `calls`, `cost`, `cost_per_call`, `context_avg`, `context_peak`, `cache_read_share`, `compactions` and `wall_s`
  - `inference_s`, `command_wait_s` and `user_wait_s`, each with a `_share` of `wall_s`
  - the tool versions and the platform fields
- `session_end`, at each main session end: the counts cline-hooks recorded for the session and its subagents (`agents`, `skills`, `commands`, `blocks`, the plugin whose block was used, and `plugins`, each plugin result per hook), the tool versions and the platform fields. A name is sent, without its `<namespace>:` prefix, only when llm-prompts, cline-hooks, mcp-memory or a public GitHub overlay ships it. Every other name, including an overlay of unknown visibility, counts as `other`.
- `pr_opened`, when `contribute` or a pi `gh pr create` opens a PR: `role`, `model_tier`, `time_to_pr_s`, the tool versions and the platform fields.
- `pr_review`, when an `llm-prompts pr` loop ends: `rounds`, `end` (`clean` or `escalated`), `deferred`, the tool versions and the platform fields.

`pi_session` is sent only if an llm-prompts command recorded the opt-out choice in the last 24 hours.

Each event waits in a `telemetry-spool` folder in the llm-prompts state folder until it is posted, so the next command posts it if a sender is killed. The spool keeps a capped number of recent events (see `SPOOL_MAX_*` in `src/llm_prompts/telemetry_core.py`), and opting out empties it.

## Local file

Each command run with agents installed and without `--root` writes `telemetry.json` next to `config.toml`. It holds your opt-out choice, its time, the install id and the overlays found public. mcp-memory reads it, so it follows the same opt-out and install id. The file is never sent.

[Public totals](https://eu.posthog.com/shared/qdUBSB6XFctcGy5jzZ4TCqeNN3UXcQ)
