# Reporting an issue

Feature requests and ideas: `{{SKILL_DIR}}/request.md`.

## Target repo

- MUST pick the repo where the faulty behaviour lives:
  - `llm-prompts` - rules, skills, workflows, agents, installer, `llm-prompts` CLI.
  - `cline-hooks` - hook plugins, hook-emitted blocks and notes.
  - `mcp-memory` - memory server, memory tools, memory CLI.
{% include "shared/includes/issue-repo.md" %}

## Draft

- Title: short, plain, no `type:` prefix.
- Body: a few short paragraphs. What happens literally, what was expected, how to reproduce if known.
- MUST carry exactly ONE ask. Several problems -> one issue each.
{% include "shared/includes/issue-draft-rules.md" %}

## Open

{% set ISSUE_TYPE = "Bug" %}
{% set ISSUE_LABEL = "bug" %}
{% set STATUS_NOTE = "Set `Todo` when picked for now, else `Backlog`." %}
{% include "shared/includes/issue-open.md" %}
