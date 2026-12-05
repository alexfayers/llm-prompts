# Requesting a feature

Bugs and annoyances: `{{SKILL_DIR}}/report-issue.md`.

## Target repo

- MUST pick the repo that would own the change:
  - `llm-prompts` - rules, skills, workflows, agents, installer, `llm-prompts` CLI.
  - `cline-hooks` - hook plugins, hook-emitted blocks and notes.
  - `mcp-memory` - memory server, memory tools, memory CLI.
{% include "shared/includes/issue-repo.md" %}

## Draft

- Title: short, plain, no `type:` prefix.
- Body: a few short paragraphs. Open with the need, then the proposal as a hedged question. Cover the current behaviour only where it explains the need.
- MUST carry exactly ONE ask. Several ideas -> one issue each.
{% include "shared/includes/issue-draft-rules.md" %}

## Open

{% set ISSUE_TYPE = "Feature" %}
{% set ISSUE_LABEL = "enhancement" %}
{% set STATUS_NOTE = "Set `Backlog` for a new idea or parked work, `Todo` when picked for now." %}
{% include "shared/includes/issue-open.md" %}
