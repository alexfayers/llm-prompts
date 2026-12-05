# Agent instructions

Rules for changing this repo. The README and `docs/` are for users.
Rules shared by every repo, such as commits, PRs and Copilot review, are in [.github/AGENTS.shared.md](.github/AGENTS.shared.md).

## Build and test

- `uv sync` installs the dev environment, with cline-hooks from GitHub (`[tool.uv.sources]` in `pyproject.toml`).
- `just` runs the lint, type checks and tests that the `justfile` lists. It needs just 1.47.1 or newer.
- Run `just` before every commit. CI runs the same checks on every push and PR.
- A code fix for a user-facing problem MUST add a test that fails without the fix. Wording changes in `src/llm_prompts/prompts/` need no test.

## Prompt sources

Rules, skills, workflows and agents live under `src/llm_prompts/prompts/`.

- Every line under `src/llm_prompts/prompts/` MUST hold for any repo, tool and user. Put anything specific in memory.
- `tests/test_prompt_sizes.py` enforces a size budget per file. The auto-reinstall hook also blocks a write that pushes a file over its budget. Compress the wording. Do not split the file or raise the budget.
- A `no_long_lines` block names a prose line over the length limit: wrap it.
- A `no_lazy_continuations` block names a column-0 line right after a list item: indent it under the item.
- A `prompt_lint` block names lines that break a wording rule (banned word, non-ascii, semicolon, hedge, stock AI word, staged opener, sentence over `MAX_SENTENCE_WORDS` in `size/prompt_lint.py`, a sentence repeated in another file): reword them. Wrapped lines join into one sentence. Code spans, double-quoted text and fenced code are skipped. `_COPY_GROUPS` in `size/guard.py` lists the files that may share sentences.
- Shared files are Jinja2 templates. Variables come from each agent's `vars.json`, such as `{{RULE_FILES}}`. `{% if AGENT == "pi" %}` varies text per agent, `has_command("herdr")` checks PATH at install time, `env_set("NAME")` checks the process env or the Claude settings env block at install time, `repo_url("mcp-memory")`, `ci_url()` and `ci_repo` give repo URLs and the CI repo's `owner/name` from `repos.json`, `setting("output.no_yap")` reads a `config.toml` setting from `config/settings.py` `SETTINGS` at install time, and `{{SKILL_DIR}}` is a skill's installed directory. `extends`, `include` and `import` load files by path under the prompt roots, overlays first. A name starting with `core:` loads from core only, so an overlay file can extend the core file it overrides. Put each block tag on its own line. `check` fails a template with invalid syntax.
- Each pi extension file starts with a `//` header naming its commands, config and env vars. `llm-prompts check` validates the headers.

### Frontmatter

- `paths: <glob list>` loads a rule when the agent touches a matching file. Codex, Antigravity and OpenCode always load it.
- `claude_code_paths: <glob list>` replaces `paths` for Claude Code only. Unlike `paths`, it may be combined with `load_when`, so a rule whose `load_when` kind only pi checks can stay out of Claude Code's always-loaded file.
- `load_when: env:<NAME>` or `tool:<command>` loads a rule or skill only when the variable is set or the command is on PATH. A list needs every condition to hold. `<target>_load_when` (such as `pi_load_when: []`) replaces it for one target. `requires_env` and `requires_command` are deprecated aliases. Any other `requires_*` key fails the install.
- Pi checks `load_when` in the session, where `tool:` also matches a pi tool, for a rule with no roles or only `roles: lead`. With several conditions, install decides the `env:` and `tool:` ones and the session checks the one left. Every other case is decided at install. Other condition kinds go to `conditional-rules.json` for another extension to check.
- `roles:` (pi only) limits a rule to the roles in `_RULE_ROLES` in `install.py`. No `roles`, or `roles: all`, reaches every role.
- `audience: main` keeps a rule out of `AGENTS.delegate.md`. `audience: writer` also keeps it out of `AGENTS.reader.md`.
- `load_when` cannot be combined with `paths` or `audience: writer`. `audience` cannot be combined with `paths`. An unknown frontmatter value fails the install.
- A skill with `inject_at_start: true` in its `metadata` is injected as a `Startup block` at the start of a main session.
- An agent source with `rules` gets only those rules, and `omitClaudeMd: true` gets none.

## Pull requests

- A PR that changes a path in `up-to-date-paths` of `.github/workflows/project-automation.yml` must be up to date with `main`. The rebase queue merges those PRs one at a time, and only with auto-merge on.
- `contribute` uses `gh`, else `GH_TOKEN`, `GITHUB_TOKEN` or git's github.com credential. Without push access, fork first: rename `origin` to `upstream` and add your fork as `origin`.

## Benchmark scenarios

- Copy an existing file in `src/llm_prompts/benchmark/scenarios/`. `src/llm_prompts/benchmark/types.py` defines the fields, and `src/llm_prompts/benchmark/scenarios/checks/` the check kinds.
