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
  source = "<local-path>"
  ```

- `source` MUST be the path of a local clone (`~/path/to/repo`). Given a repository URL, MUST clone it first and use the clone's path.
- Memory: `name = "mcp-memory"`, `source = "~/.llm-prompts/mcp-memory"`.
- Lifecycle hooks: `name = "cline-hooks"`, `source = "~/.llm-prompts/cline-hooks"`.
- `setup` clones a missing `~/.llm-prompts/<name>` folder for those two.
- Then run `llm-prompts update` to install it and apply its rules, workflows and skills.
