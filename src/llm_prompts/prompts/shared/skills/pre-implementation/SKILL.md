---
name: pre-implementation
description: Implementation workflow for code changes. Use once the user confirms they are ready to start implementing a plan.
---

# pre-implementation

Once you begin the implementation you MUST follow these rules.

- Before you or a delegate writes code, MUST record the plan in memory. Only main writes memory. Delegates report decisions and why, and main records them.
- MUST find the `feature/` the work belongs to, else create one. It holds only project-specific gotchas and decisions with why, never how the code does it.
- MUST create one small atomic `task/` per planned step, each `implements` its `feature/`. Status is `planned`, `in-progress` when started, then its decision and `resolved` when done.

## Per change

MUST do these steps in order after each change. A failed gate sends you back to step 1. MUST NOT continue past a gate until it passes.

1. Review the implementation plan.
1. Make the changes, following the plan.
1. Gate: linting and formatting pass.
1. Gate: unit tests pass.
1. Suggest updates to any rule or instruction to add new information you gained. Refer to each by its `.md` filename where possible.
1. Gate: integration tests pass, if any exist.
1. Gate: every change is necessary, maintainable and in scope. Adjust any that are not, add TODOs, and return to step 1.
1. Commit with a SHORT, meaningful message in the repository's commit style. MUST NOT assume formatting.
1. If the change affects a running service (e.g. mcp-memory, an MCP server, a daemon), reload it with the project's standard command (e.g. `llm-prompts update`) and smoke test live.
   MUST NOT restart a service by hand when a managed command exists.
1. Resolve the step's `task/` with any decision (why). Add an outcome line only for what git can't show: where it landed (PR number, merged, deployed), what is unverified, a surprise.
   Each open follow-up becomes its own `planned` `task/`.

- Tests are NOT required where the workspace has none, or the change is a small script.
- MUST commit after each atomic change, and MUST have all tests passing before any commit.
- MUST record any other issue, or a request outside the original plan, as a TODO: a `task/` entity implementing its `feature/`, or a line in an existing `TODO.md`.
- MUST NOT {{TOOL_COMPLETE}} until all focus chain steps are done, ALL tests pass, memory is updated if needed, instruction suggestions are made and everything is committed.

{{TOOL_WRAP_UP}}
