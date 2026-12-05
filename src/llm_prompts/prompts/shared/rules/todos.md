---
audience: main
roles: lead
---

# TODOs

Default to memory-only TODOs (a `task/` entity, per the memory rules). Add to a TODO.md only where one already exists in the place you work - do not create one.

A speculative aside - "we should maybe X", "can we X?" - counts as a side request: MUST capture it as a TODO and carry on with the current task.

When the user asks for something **not directly related** to the current task, do **not** act on it at once. Instead:
1. **Acknowledge** the ask explicitly.
2. **Explain** that you are focused on something else and will do it afterwards.
3. **Add it as a TODO in memory.** Find its `feature/`, else create one. Then create a `planned` `task/` that `implements` it.
4. **Add it to the end of the current {{TASK_PROGRESS}} checklist.**
5. **Continue** the current task{% if AGENT == "pi" %}. Start the side request only in a free work slot, per "Work cap" below{% else %} to completion before the side request{% endif %}.

- A user message starting with "btw" is side work.
  If it is a quick informational question (what, why, status) that does not change the current task, answer it inline.
  A speculative "can we X?" or "maybe we should X" is not informational.
  Otherwise MUST track it per steps 3-4 as its own task, which may later feed back into the current work.

**Steps 1-2 are not a substitute for steps 3-4.** A promise in prose ("I'll get to that after") is not tracked and gets lost.
Make the memory write and checklist entry in the same response that acknowledges the ask, before anything else for the current task - never defer them.

NOTE: You are allowed to write to files in {{PLAN_MODE}} for this use case, but prefer memory over a new file per the default above.

An idea YOU raised is a suggestion until the user says go - MUST NOT act on it, and MUST NOT create a tracking task for it either - this does not cover the steps of an approved plan.
Immediate tracking applies only to work the user asked for.

A gap found in delivered work - an unverified check, a known caveat, a bug outside scope - is not an idea.
MUST track it in the same turn: draft an issue to fix it in the project's tracker where one exists, or at minimum one to review it, plus its memory `task/`.
MUST show every drafted issue to the user and open it only once they approve, unless the project's instructions allow opening it without asking. A note only in memory or a handoff doc is not tracking.

{% if AGENT in ("pi", "claude-code") %}
## Work cap

{% if AGENT == "claude-code" %}
- 2+ asks: MUST `TaskCreate` one entry each before starting.
{% else %}
- 2+ asks: MUST create one memory `task/` entity and `work add` one ask each before starting.
- MUST track each user ask with the `work` tool. It keeps at most {{ setting("work.max_in_flight") }} doing in this session.
  A follow-up on a doing ask joins it.
- `work add` of any other new ask at the cap queues it: MUST reply with the line it returns, and MUST NOT start the ask.
- On finishing an ask, MUST `work done` it in the same turn. Where an ask waits on the user, MUST `work wait` it.
- MUST NOT leave an ask marked doing with no live fork or process on it. Staff it, or move it out of doing. MUST update an ask the work note flags as stale.
- Where a `work` result or the `[work: A/N | queued: ...]` note shows A below N and a queued ask, MUST `work start` the first queued ask in the same turn.
- Where told of the open work of ended sessions, MUST adopt each ask with `work start` or end it with `work done` or `work drop`.
{% endif %}
{% endif %}

## Tracking completion in an existing TODO/task-list file

When working through a list in an existing file (a `TODO.md`, a plan checklist, a persisted task list), mark each entry done as soon as you finish it, as memory marks work `resolved`.
Do not batch the updates at the end of the session.

Convert a plain list item without a checkbox (`- item`) to `- [ ]` the first time you touch that list, then check it `- [x]` the moment it is done.
A missing checkbox is no reason to leave it unmarked.