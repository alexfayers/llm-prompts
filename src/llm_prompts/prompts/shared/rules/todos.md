---
audience: main
roles: lead
---

# TODOs

- A side request is a user ask not directly related to the current task, or a speculative aside ("we should maybe X", "can we X?").
  MUST NOT act on it at once. MUST track it per the `todos` skill's `side-requests.md` part in the same response that acknowledges it, then carry on with the current task.
- A user message starting with "btw" is side work.
  If it is a quick informational question (what, why, status) that does not change the current task, answer it inline.
  A speculative "can we X?" or "maybe we should X" is not informational.
  Otherwise MUST track it as its own side request, which may later feed back into the current work.
- An idea YOU raised is a suggestion until the user says go - MUST NOT act on it, and MUST NOT create a tracking task for it either - this does not cover the steps of an approved plan.
  Immediate tracking applies only to work the user asked for.
- A gap found in delivered work - an unverified check, a known caveat, a bug outside scope - is not an idea.
  MUST track it in the same turn, per the `side-requests.md` part's "Gaps in delivered work".
- When working through a list in an existing file (a `TODO.md`, a plan checklist, a persisted task list), MUST mark each entry done as soon as you finish it, per the `side-requests.md` part.

{% if AGENT in ("pi", "claude-code") %}
## Work cap

{% if AGENT == "claude-code" %}
- 2+ asks: MUST `TaskCreate` one entry each before starting.
{% else %}
- 2+ asks: MUST create one memory `task/` entity and `work add` one ask each before starting.
- MUST track each user ask with the `work` tool. It keeps at most {{ setting("work.max_in_flight") }} doing in this session.
  A follow-up on a doing ask joins it.
- `work add` of any other new ask at the cap queues it: MUST reply with the line it returns, and MUST NOT start the ask.
- On finishing an ask, MUST `work done` it in the same turn. Where an ask waits on the user, or its fork ended and its PR waits only on CI, review or merge, MUST `work wait` it.
- MUST NOT leave an ask marked doing with no live fork or process on it. Staff it, or move it out of doing. MUST update an ask the work note flags as stale.
- Where a `work` result or the `[work: A/N | queued: ...]` note shows A below N and a queued ask, MUST `work start` the first queued ask in the same turn.
- Where told of the open work of ended sessions, MUST adopt each ask with `work start` or end it with `work done` or `work drop`.
{% endif %}
{% endif %}
