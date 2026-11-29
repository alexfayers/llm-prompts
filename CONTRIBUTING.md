# Contributing

```bash
git clone https://github.com/alexfayers/llm-prompts.git
cd llm-prompts
uv sync
just    # lint, type-check, test
```

Open a PR against `main`. [AGENTS.md](AGENTS.md) holds the rules for commits, PRs and prompt files.

## Prompt change checklist

A change under `src/llm_prompts/prompts/**` MUST follow the editing rules in the llm-prompts `edit` skill (`src/llm_prompts/prompts/shared/skills/llm-prompts/edit.md`).

A human MUST review the change when:

- It removes or weakens a MUST or MUST NOT. Strengthening one needs no review.
- It changes what an agent may do without asking, such as push, delete or change shared state.
- It changes the workflow for all users or agent tools, such as a new rule file or mandatory skill.
- It changes rule precedence or which instructions an agent trusts.

The repo owner MUST also approve the change when it greatly changes how agents work in every session.
