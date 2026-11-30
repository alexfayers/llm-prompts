# Agent instructions

Rules for changing this repo. The README and `docs/` are for users.

## Build and test

- `uv sync` installs the dev environment, with cline-hooks from GitHub (`[tool.uv.sources]` in `pyproject.toml`).
- `just` runs the lint, type checks and tests that the `justfile` lists. It needs just 1.47.1 or newer.
- Run `just` before every commit. CI runs the same checks on every push and PR.
- A fix for a user-facing problem MUST add a test that fails without the fix.

## Prompt sources

Rules, skills, workflows and agents live under `src/llm_prompts/prompts/`.

- Every line under `src/llm_prompts/prompts/` MUST hold for any repo, tool and user. Put anything specific in memory.
- `tests/test_prompt_sizes.py` enforces a size budget per file. The auto-reinstall hook also blocks a write that pushes a file over its budget. Compress the wording. Do not split the file or raise the budget.
- A `no_long_lines` block names a prose line over the length limit: wrap it.
- A `no_lazy_continuations` block names a column-0 line right after a list item: indent it under the item.
- Shared files are Jinja2 templates. Variables come from each agent's `vars.json`, such as `{{RULE_FILES}}`. `{% if AGENT == "pi" %}` varies text per agent, `has_command("herdr")` checks PATH at install time, `setting("output.no_yap")` reads a `config.toml` setting from `settings.py` `SETTINGS` at install time, and `{{SKILL_DIR}}` is a skill's installed directory. Put each block tag on its own line. `check` fails a template with invalid syntax.
- Each pi extension file starts with a `//` header naming its commands, config and env vars. `llm-prompts check` validates the headers.

### Frontmatter

- `paths: <glob list>` loads a rule when the agent touches a matching file. Codex, Antigravity and OpenCode always load it.
- `load_when: env:<NAME>` or `tool:<command>` loads a rule or skill only when the variable is set or the command is on PATH. A list needs every condition to hold. `<target>_load_when` (such as `pi_load_when: []`) replaces it for one target. `requires_env` and `requires_command` are deprecated aliases. Any other `requires_*` key fails the install.
- Pi checks `load_when` in the session, where `tool:` also matches a pi tool, for a rule with no roles or only `roles: lead`. With several conditions, install decides the `env:` and `tool:` ones and the session checks the one left. Every other case is decided at install. Other condition kinds go to `conditional-rules.json` for another extension to check.
- `roles:` (pi only) limits a rule to the roles in `_RULE_ROLES` in `install.py`. No `roles`, or `roles: all`, reaches every role.
- `audience: main` keeps a rule out of `AGENTS.delegate.md`. `audience: writer` also keeps it out of `AGENTS.reader.md`.
- `load_when` cannot be combined with `paths` or `audience: writer`. `audience` cannot be combined with `paths`. An unknown frontmatter value fails the install.
- A skill with `inject_at_start: true` in its `metadata` is injected as a `Startup block` at the start of a main session.
- An agent source with `rules` gets only those rules, and `omitClaudeMd: true` gets none.

## Commits

- One line, conventional commits (`feat:`, `fix:`, `docs:`, `chore:`, `refactor:`), no body. Match `git log --oneline -20`.

## Pull requests

- `main` is protected and merges by squash only. A PR that changes `src/llm_prompts/prompts/` or the size limit code must be up to date with `main`. The rebase queue merges those PRs one at a time, and only with auto-merge on.
- Work on your own branch in a `git worktree`. For a change under `src/llm_prompts/prompts/`, record the branch with `llm-prompts contribute` instead of pushing it:

```sh
git worktree add ../my-change -b my-change origin/main
llm-prompts contribute sync --tool NAME --branch my-change          # record it, local only
llm-prompts contribute sync --tool NAME --why my-change "Why"       # the PR's Why
llm-prompts contribute sync --apply                                 # copy it into local main
llm-prompts contribute sync --tool NAME --ready my-change           # push and open a draft PR
llm-prompts contribute sync --apply
```

- Set `--why` before `--ready`. `sync` opens no PR while a required PR template section is empty.
- `contribute list` shows each worktree's state and size.
- `contribute sync --help` lists every flag.
- Run `llm-prompts contribute check-body FILE` on a PR body before `gh pr create` or `gh pr edit`.
- `llm-prompts contribute ready --tool NAME N` marks a PR ready and turns on squash auto-merge. It requires `--tier agent|owner|non-owner` and sets the matching `review:<tier>` label first. The `owner` tier passes once the owner comments `approved` on the PR. The `non-owner` tier also needs an approval from another collaborator and is the only tier that requests review-owners.
- `llm-prompts contribute update --apply` rebases your open PRs that are behind `main`. It leaves auto-merge PRs to the rebase queue unless `--include-auto-merge` or `--pr` names them.
- When a copy conflicts with `main`, `sync --apply` and `update` leave `main` as it is and print a worktree. Resolve the files there, `git add` them, then rerun. A merged PR's copy fails with the conflict and keeps no worktree.
- `contribute` uses `gh`, else `GH_TOKEN`, `GITHUB_TOKEN` or git's github.com credential. Without push access, fork first: rename `origin` to `upstream` and add your fork as `origin`.
- Never commit to local `main` for a recorded worktree. `sync` replaces its copy.
- Change your open PR as `src/llm_prompts/prompts/shared/skills/llm-prompts/contribute.md` says.
- Title: `type: subject`. Body: bullets that say what changed and why, not how.
- List a PR that must merge first as a `Depends on <PR URL>` line. The `check-dependencies` check fails until it merges.
- Copilot approvals do not count toward `min-reviews` labels.

## Copilot review

- The files under `.github/instructions/` are copies from `alexfayers/llm-prompts-ci`. Edit them there.

## Benchmark scenarios

- Copy an existing file in `src/llm_prompts/benchmark/scenarios/`. `src/llm_prompts/benchmark/types.py` defines the fields, and `src/llm_prompts/benchmark/scenarios/checks/` the check kinds.
