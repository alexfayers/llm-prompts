---
description: Shell-specific coding guidelines
kiro_inclusion: fileMatch
kiro_file_match_pattern: '**/*.sh, **/*.bash, **/*.zsh'
roles: lead, reasoner, worker, surveyor, reviewer
---

# Shell coding guidelines

- Before `find`/`grep`/`ls` to locate a file, MUST check whether the context (a skill, a prior tool result, a known path pattern)
  or config (e.g. a build tool's output/cache/source directory) names or implies its directory, and search there first.
  MUST NOT scan from `/` or another too-broad root when a narrower known start exists, nor widen the search until that place is checked and lacks the answer.
- MUST write the simplest command that does the job. MUST NOT pass a flag that only repeats a default.
- MUST NOT prepend command batches with `set -e`.
- MUST NOT filter a build or test runner's output with `| tail`, `| head` or `| grep`, nor redirect it to a log and filter that log in the same call.
  MUST run the runner bare and read its summary. If the output is too large, MAY redirect it in one call and read the file with the Read tool in the next.
- MUST extract or filter JSON in ad hoc shell commands with `jq` (e.g. `jq -r '.version' package.json`), not inline `python -c` or `node -e`. Project tools that take JSON input are exempt.
- MUST NOT pass `-f` to `rm` - use `rm -r`.
- MUST NOT kill processes by port (e.g. `kill $(lsof -ti:PORT)`) - MUST kill by specific PID.
- MUST NOT delete a Docker volume (e.g. `docker compose down -v`) to reset state or clean test data.
  MUST delete only the specific test records, or first confirm the volume is disposable (e.g. verified created fresh this session).
- MUST NOT run a fixed `sleep` or poll in a loop{% if AGENT == "pi" %}, except a short-backoff retry loop of an MCP call inside one codemode
  script{% else %}, except the one background delegate timer `delegation.md` requires{% endif %}.{% if AGENT == "claude-code" and
  env_set("CLAUDE_CODE_EXPERIMENTAL_CODE_MODE") %} MAY run a short-backoff retry loop of an MCP call inside one `REPL` script.{% endif +%}
  Run long commands in the foreground with an explicit `timeout`.
- To wait for an external event (PR or command output), MUST run `llm-prompts watch <source> <target> --until <alias|field=value|changed:field|label=glob>`, not a `sleep` poll.
  The root session runs it {% if AGENT == "pi" %}with `process start`{% elif AGENT == "claude-code" %}with Bash `run_in_background`{% else %}in the foreground with
  `timeout`{% endif %}{% if AGENT in ["pi", "claude-code"] %} and ends the turn{% endif %}. Exit codes: 0 matched, 124 timeout, 1 error.
  A session MUST pass all the PRs it waits on to one `watch gh-pr` (any match ends it, `--all` waits for every one) instead of one process per PR.
  A delegate MUST run the watch in the foreground, alone in its own shell call with no `cd`, chaining or redirect.
  Unless a skill sets the watch's `--timeout`, it passes `--timeout 540`, and on 124 reruns at most 3 times, then hands back with the watch command.
- GitHub's GraphQL budget (5000 points/hour per user) is shared by every agent. MUST NOT use `gh pr checks --watch` or loop `gh pr view`/`gh pr list`.
  MUST wait with `llm-prompts watch gh-pr` (REST, ETag) at `--interval 300` or more, `llm-prompts watch gh-triage` at its default or more, one watch for all repos.
  SHOULD prefer `gh api` REST.
{% if AGENT == "pi" %}
- To run a long command (server, watcher, long build) in the background while you keep working, SHOULD use the `process` tool, not a blocking `bash`.
- A `process` watcher MUST set `on: "context"` on each `notify.logMatches` entry whose match needs no action (a server's ready line, a progress line),
  and `notify.onSuccess: "context"` where its exit needs none.
  A result that needs action, such as ci=fail, a review comment or a step a skill names, MUST wake with `turn`. A watch whose exit can mean either MUST keep `onSuccess` at `turn`.
{% endif %}
