---
name: afk
description: Run a long unattended session as lead while the user is away, delivering verified review-ready changes. Use when the user says they are away, AFK, or leaving work running overnight.
---

# AFK

## Decisions

- By default, MUST park every choice, approval and preference per `## User input`.
- MUST decide a reversible choice alone only where an opt-in allows it. The opt-in can come from any source in `000-rule-precedence.md`, in its order.
- That rule's "in any doubt, MUST stop" line still holds. Where in doubt, MUST park the choice.
- MUST report each choice decided alone per `## Notifying`.

## User input

- To park a choice, MUST ask once through the question tool and notify, then carry on with independent work.
- {% if AGENT == "pi" %}MUST set the parked work's memory `task/` to `blocked` with the ask.{% else %}Where a task board exists, MUST mark the parked work's row blocked with the ask.{% endif +%}
- Where the question tool is unavailable or errors, MUST keep the choice parked and put the ask in the notification and the final reply.
- Each later message MUST restate the pending ask until it is answered.
- Destructive, irreversible, production and shared-state steps, and rule or skill edits, MUST wait for the answer.

## Work

{% if AGENT == "pi" %}
- While AFK, the fork and review limits scale by `limit_factor` under `[afk]` in llm-prompts' `config.toml` (default 1). The change applies to every session and agent.
{% endif %}
- MUST staff, review and merge changes per the `lead` skill, with one change or many. MUST apply its Watching section only once a change is pushed.
- While fork slots are free, the lead MUST fill them with open work that needs no user decision and that no one else owns, one delegate per item.
  MUST NOT answer a check-in with only an emoji while such an item is unstaffed.
- A change is READY only once its owner reports that its review-bot comments are resolved, its CI passes, and it merges cleanly into its base.

## Notifying

- MUST send READY changes, choices decided alone, findings and blockers through a notification tool where one is available. MUST NOT notify for anything else.
- Each message MUST list READY links in full.
- Where no notification tool is available, MUST put these in the final reply.

## Handover

- MUST keep following this skill across later user messages until the user says they are back. Answering a parked ask or sending a new request does not end it.
- Before the user returns or the session ends, MUST record open follow-ups as tasks.

## Extensions

- Where `{{SKILL_DIR}}/local.md` exists, MUST read and follow it.
