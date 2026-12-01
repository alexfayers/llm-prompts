---
name: retrospective
description: Analyse recent sessions for corrections, failures, recurring issues, speed, tokens, cost and cache misses. Use when the retrospective counter is due, or when asked about any of those.
---

# retrospective

Analyse recent Claude Code and pi sessions to surface patterns, corrections, pain points and waste that should become rules, memory, skills or fixes.

## 1. Pick the scope

- Counter mode (default): the sessions since the last retrospective.
  Read the `cline-hook` session counter and pass it to the script (clamp to a minimum of 1 if the counter is missing or 0, and let an explicit `SESSIONS` override win).
- Window mode: where the user asks about a period, or about speed, tokens, cost, cache misses or recurring issues, MUST pass `--since <ISO date>`, plus `--until <ISO date>` to close the window.
  To compare two periods, run the script once per window.

## 2. Extract signals

```bash
count=$(cline-hook retro-count --get 2>/dev/null || echo 0)
sessions=${SESSIONS:-$(( count > 0 ? count : 1 ))}
python3 "{{SKILL_DIR}}/extract_signals.py" --sessions "$sessions"
```

Window mode: `python3 "{{SKILL_DIR}}/extract_signals.py" --since <date> [--until <date>]`.

The script reads only Claude Code and pi transcripts. Save the JSON output for the next steps. The script counts each transcript entry once, so fork transcripts do not repeat their parent's entries.
`cost` is `null` where the transcript records none (Claude Code).

## 3. Analyse (parallel subagents)

Fan out one subagent per analysis below, in parallel, each with its part of the JSON.
In window mode, MAY run only the analyses the user's question needs.

### A: Corrections and Preferences
Give it `corrections`. For each correction, determine what rule or preference the user was enforcing. Group similar corrections. For each group:
- If a steering rule or skill should capture this, identify the file and suggest an addition
- If it is a preference, persist to memory (`user-preferences/` entity, global scope)
- If it is project-specific, persist to the relevant project scope
- Report back: for each group, state whether it was already captured or newly persisted, and what action was taken

### B: Failures and Knowledge Gaps
Give it `retries`. Identify:
- Build/test failures that revealed missing setup or configuration (persist as `pattern/` or `knowledge/` entities)
- Repeated failures suggesting a missing permission allowlist entry (suggest settings changes)
- Patterns where the agent took wrong approaches repeatedly (suggest rule additions)
- Report: knowledge gaps found and how they were addressed

### C: Session Health and Workflow
Give it `long_sessions` and `tool_patterns`. Identify:
- Why long sessions were long (check titles/projects for context)
- Heavy tool usage that suggests missing shortcuts or automation
- Whether subagent usage was effective or could be improved
- Report: session health summary and workflow suggestions

### D: Speed, Tokens, Cost and Cache
Give it `usage` and `cache_misses`. Identify:
- Spend and tokens by model, and the sessions that cost most
- Cache write share of spend, and the causes of the largest cache misses
- With two windows: the change per model, and its likely cause
- Report: the wastes ranked by cost, each with a proposed fix

### E: Recurring Issues
Give it `recurring_failures`. Search memory for each pattern. Identify:
- Failures that recur across sessions, and whether memory or a rule already covers them
- Report: each recurring issue with its proposed fix (rule, hook, script or setup change)

D and E MUST report findings and propose fixes. They MUST NOT write memory, rules, skills or settings.

## 4. Synthesise and report to user

After all subagents complete, compile a summary and **show it to the user**. This is the primary output of the skill - the user must see what was found and what actions were taken:

- Number of sessions analysed, and the window in window mode
- **Gaps closed**: corrections that were NOT previously captured but are now persisted (most important - show what was learned)
- **Already captured**: corrections that matched existing rules/memory (brief count)
- Any rule/skill file changes proposed (show the diff or addition)
- Speed, token and cost findings, cache misses and recurring issues, each with its proposed fix
- Session health observations (long sessions, workflow suggestions)
- Suggested next actions

## 5. Reset counter

In counter mode only:

```bash
cline-hook retro-count --reset
```
