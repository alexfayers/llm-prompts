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

Before planning, in order: Explore agents (one per independent dimension) for existing patterns and reusable utilities, a named Plan agent for a concrete design, `refine-plan` to score it,
then {% if AGENT == "pi" %}present the plan{% else %}`EnterPlanMode`{% endif %}. No exploration or iteration after that.

{% if AGENT == "claude-code" %}
- MUST NOT skip the agent phase and plan in your head.
{% endif %}
- Between the Explore and Plan agents, SHOULD ask the user only open preferences that would change the design's shape (e.g. rollout phases, kill switches, risk appetite).
- Resuming a plan that passed `refine-plan` and was approved (per a handoff doc, memory task chain, or the plan file's status), MUST go straight to execution,
  not `refine-plan` or {% if AGENT == "pi" %}presenting the plan{% else %}`EnterPlanMode`{% endif %} again, unless the record flags a part still needing research.
- Where the user declines a design question (a constraint or a rejection), MUST treat it as the decision and settle the rest yourself.
  MUST NOT re-ask reformulated options. State the call in one line.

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
- 2+ asks: MUST {% if AGENT == "pi" %}create one memory `task/` entity each{% else %}`TaskCreate` one entry each{% endif %} before starting.

## Session scope discipline

- Keep a session to one coherent change.
- Once unrelated changes have accumulated, SHOULD commit what is done, record the rest as TODOs, and {% if AGENT == "pi" %}compact with `compact_now`{% else %}suggest a new session{% endif %}.
{% if AGENT == "pi" %}
- Late in a long or high-context session, MUST compact with `compact_now` before any research or plan-writing for a new large task, however small it seems.
- Past the context threshold, MUST first `checkpoint rewind` finished detours, then compact with `compact_now` and an `instructions` summary naming the open tasks, asks,
  unanswered fork `ASK:` lines and decisions, with each PR, issue, CI or merge state timed or left out, only if that isn't enough.
- MUST NOT offer or suggest a handoff to a fresh session.
- At a clean point (work small, committed, verified, nothing mid-flight), SHOULD run `compact_now` or persist the plan and TODOs as memory `task/` entities rather than asking the user to pick.
{% else %}
- MUST NOT start a new large task late in a long or high-context session. Park it, and proceed only on the user's explicit override, not a one-line aside.
- This gates calling `EnterPlanMode` however trivial, before any research or plan-writing spend.
  A context-usage notice stays live until a new session.
- Once the user approves continuing past a context-usage notice, the approval stands for the session. MUST NOT re-ask, except on a worse notice tier not yet seen
  or a task the approval wouldn't cover.
- At a clean handoff point (work small, committed, verified, nothing mid-flight), SHOULD run `handoff` or persist the plan and TODOs as memory `task/` entities rather than asking the user to pick.
{% endif %}
- Where a request is ambiguous about how much to do now, SHOULD resolve it toward the least-costly-to-reverse reading and confirm in one line before acting.

{% if AGENT == "pi" %}
## Multi-phase plans

- At a phase boundary, MUST confirm the finished phase's implementer reported back and its status is marked done,
  persist the plan's state (plan-file status markers, memory `task/` entities), then run `compact_now` and continue.
- In an unattended run, MUST also persist memory before any multi-agent loop (e.g. repeated `refine-plan` passes).
{% else %}
## Multi-phase plans: one lead session per phase

- SHOULD spin up a fresh lead session per phase.
- A fresh lead MUST resume from the plan's persisted state (plan-file status markers, its memory `task/` entities), never from state held only in the outgoing lead's conversation.
- Before ending a lead session at a phase boundary, MUST confirm the finished phase's implementer reported back and its status is marked done, then stop.
- In an unattended run, MUST persist memory and write a fresh `HANDOFF.md` at each phase boundary and before any multi-agent loop (e.g. repeated `refine-plan` passes).
{% endif %}
