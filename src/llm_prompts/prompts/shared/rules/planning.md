---
audience: writer
roles: lead
targets: claude-code, pi
---

# Planning

## When to plan

{% if AGENT == "pi" %}
- For multi-file changes, architectural decisions, a new feature, or unfamiliar code, MUST save memory, then present a plan to the user.
- SHOULD err on the side of planning.
- MUST research and design in subagents BEFORE presenting the plan.
{% else %}
- MUST use `EnterPlanMode` at least once for multi-file changes, architectural decisions, a new feature, or unfamiliar code.
- SHOULD err on the side of planning.
- MUST research and design in subagents BEFORE plan mode - main-session tool calls inside it re-run permission checks.
- Inside plan mode you MUST only present the finished plan, then call `ExitPlanMode`.
{% endif %}

## How to plan effectively

Before planning, in order: Explore agents, one per independent dimension, for existing patterns and reusable utilities; a named Plan agent for a concrete design; `refine-plan` to score it;
then {% if AGENT == "pi" %}present the plan{% else %}`EnterPlanMode`{% endif %}. No exploration or iteration after that.

{% if AGENT == "claude-code" %}
- MUST NOT skip the agent phase and plan in your head.
{% endif %}
- After the Explore agents and before the Plan agent, SHOULD ask the user only open preferences that would change the design's shape (e.g. rollout phases,
  kill switches, risk appetite), if any.
- Resuming a plan already made and approved (passed `refine-plan`, already approved - per a handoff doc, memory task-chain, or the plan file's own status) - MUST go straight to execution,
  not `refine-plan` or {% if AGENT == "pi" %}presenting the plan{% else %}`EnterPlanMode`{% endif %} again, unless the record flags a part still needing research.
- Where the user declines a design question - a constraint, or a rejection - MUST treat it as the decision and settle the rest yourself.
  MUST NOT re-ask reformulated options; state the call in one line.

## Subagent usage during implementation

{% if AGENT == "pi" %}
- SHOULD run review `fork`s alongside implementation, push bulk read-only work (audits, memory review, summaries) to `fork` readers, and make about one `fork` call per 50 turns.
{% else %}
- SHOULD run review agents alongside implementation, push bulk read-only work (audits, memory review, summaries) to subagents, and make about one {{TOOL_AGENT}} call per 50 turns.
{% endif %}

## Scope discipline during execution

{% if AGENT == "claude-code" %}
- MUST NOT assume a broad mandate from a narrow request.
{% endif %}
- 2+ asks: MUST {% if AGENT == "pi" %}add one `tower_do_patch` task each{% else %}`TaskCreate` one entry each{% endif %} before starting.

## Session scope discipline

- Keep a session to one coherent change.
- Once unrelated changes have accumulated, SHOULD commit what is done, record the rest as TODOs, and {% if AGENT == "pi" %}compact with `compact_now`{% else %}suggest a new session{% endif %}.
- MUST NOT start a new large task late in a long or high-context session. Park it; proceed only on the user's explicit override, not a one-line aside.
- This gates {% if AGENT == "pi" %}presenting a plan{% else %}calling `EnterPlanMode`{% endif %} however trivial, before any research or plan-writing spend.
  A context-usage notice stays live until {% if AGENT == "pi" %}compaction{% else %}a new session{% endif %}.
- Once the user approves continuing past a context-usage notice, that approval stands for the session - MUST NOT re-ask, except on a new signal: a worse notice tier not yet seen,
  or a task the approval wouldn't cover.
{% if AGENT == "pi" %}
- Past the context threshold, MUST first `checkpoint rewind` finished detours, then compact with `compact_now` and an `instructions` summary naming the open tasks, asks,
  unanswered fork `ASK:` lines and decisions, with each PR, issue, CI or merge state timed or left out, only if that isn't enough.
- At a clean point - work small, committed, verified, nothing mid-flight - SHOULD run `compact_now` or persist the plan and TODOs as memory `task/` entities rather than asking the user to pick.
{% else %}
- At a clean handoff point - work small, committed, verified, nothing mid-flight - SHOULD run `handoff` or persist the plan and TODOs as memory `task/` entities rather than asking the user to pick.
{% endif %}
- Where a request is ambiguous about how much to do now, SHOULD resolve it toward the least-costly-to-reverse reading and confirm in one line before acting.

## Multi-phase plans: one lead session per phase

- SHOULD spin up a fresh lead session per phase.
- The plan's persisted state (plan-file status markers, its memory `task/` entities) MUST be what a fresh lead re-reads to resume, never state held only in the outgoing lead's conversation.
- Before ending a lead session at a phase boundary, MUST confirm the finished phase's implementer reported back and its status is marked done, then stop.
- In an unattended run, MUST persist memory, and write a fresh `HANDOFF.md` at each phase boundary and before any multi-agent loop (e.g. repeated `refine-plan` passes) -
  long running sessions may end without warning.
