# llm-prompts setup

- MUST use the installed `llm-prompts` (PATH), never `uv run llm-prompts` - it can miss overlays and delete their installed files.
- `llm-prompts setup` is for initial setup only. `llm-prompts update` reinstalls every tool, including local changes, from its sources.
- `llm-prompts install <agent>` MUST run only to set up a new agent. To apply changes, MUST run `llm-prompts update`.
- Config is at `${XDG_CONFIG_HOME:-~/.config}/llm-prompts/config.toml` (`$LLM_PROMPTS_HOME/llm-prompts/config/` when set) - run `llm-prompts setup --init` to create it.

## Adding a tool

- To add an overlay package, mcp-memory or cline-hooks, add a `[[tools]]` entry to the config:

  ```toml
  [[tools]]
  name = "<package-name>"
  source = "<git-url-or-local-path>"
  ```

- `source` MUST be a pip-installable reference: `git+https://github.com/user/repo.git`, `git+ssh://host/path/to/repo` or a local path (`~/path/to/repo`).
  Given a repository web URL, MUST convert it to a `git+https://` or `git+ssh://` URL.
- Memory: `name = "mcp-memory"`, `source = "git+{{ repo_url("mcp-memory") }}.git"`.
- Lifecycle hooks: `name = "cline-hooks"`, `source = "git+{{ repo_url("cline-hooks") }}.git"`.
- Then run `llm-prompts update` to install it and apply its rules, workflows and skills.
