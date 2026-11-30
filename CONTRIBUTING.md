# Contributing

```bash
git clone https://github.com/llm-prompts/llm-prompts.git
cd llm-prompts
uv sync
just    # lint, type-check, test
```

Open a PR against `main`. [AGENTS.md](AGENTS.md) holds the rules for commits, PRs and prompt files.
Each PR needs a `review:*` label, which `llm-prompts contribute ready --tier` sets. Each tier is described in the [llm-prompts-ci README](https://github.com/llm-prompts/llm-prompts-ci#blocked-prs). The owner approves a PR by commenting `approved`.

## Prompt change checklist

A change under `src/llm_prompts/prompts/**` MUST follow the editing rules in the llm-prompts `edit` skill (`src/llm_prompts/prompts/shared/skills/llm-prompts/edit.md`).

Such a change MUST be checked against this checklist:

- It applies to any work, tool and user.
- No rule or skill already says it.
- It is a rule if it always applies. It is a skill if it is one process for one task.
- Anything a hook or script can check MUST be a hook or script, not a prompt line.
- It conflicts with no rule, skill or `.github/instructions` file.
- It is terse RFC 2119 bullets.
- A compression MUST keep every directive and condition, in its own commit.

A human MUST review the change when:

- It removes or weakens a MUST or MUST NOT. Strengthening one needs no review.
- It changes what an agent may do without asking, such as push, delete or change shared state.
- It changes the workflow for all users or frontends, such as a new rule file or mandatory skill.
- It changes rule precedence or which instructions an agent trusts.

A non-owner MUST also approve the change when it greatly changes how agents work in every session.
