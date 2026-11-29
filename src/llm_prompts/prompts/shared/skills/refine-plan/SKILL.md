---
name: refine-plan
description: Evaluate and refine a plan before implementation. Use when ready to present a plan or design to the user.
---

# Refine Plan

MUST score the plan objectively and with care across quality and confidence dimensions. MUST be brutally honest and MUST NOT sugarcoat.

MUST split the problem into component parts and assign each an integer score from 1 to 10 per category below.

## 1. Score each category (1-10)

**Quality:**
- `elegance` - Does the solution feel right? 10 is most elegant.
- `simplicity` - Can this be done with less? 10 is simplest.
- `readability` - Can someone understand it in 30 seconds? 10 is most readable.
- `testability` - Can simple unit tests be written for it? 10 is most testable. MAY be ignored where the workspace has no tests.
- `decoupling` - Can pieces be changed independently? 10 is least coupled.
- `reusability` - Does the solution reduce repetition? 10 is most reusable.
- `focus` - Does each piece do exactly one thing? 10 is most focused.

**Confidence:**
- `feasibility` - Do you know how to build it? Are there existing patterns? 10 is most feasible.
- `scope_clarity` - Are requirements well-defined? 10 is exact scope defined.

For any score below 10, MUST note how to improve it.

## 2. Validate with script

MUST run the scoring script with your scores and evidence. MUST pipe the JSON via stdin, not as a shell argument:

```bash
python3 "{{SKILL_DIR}}/score.py" <<'JSON'
<json>
JSON
```

The JSON MUST contain:
- `scores`: category -> integer 1-10
- `evidence`: category -> concrete citation (REQUIRED for scores >= 7). MUST reference a specific file path, pattern, or verifiable finding.
  MUST prefix each claim `existing:` (true of the code now) or `proposed:` (true once the plan lands).
- `testability_skipped`: true (optional, if no tests exist)

The script rejects scores >= 7 without evidence. MUST present the full output to the user.

## 3. Validate evidence

MUST launch a validation {% if AGENT == "pi" %}cold worker (`fork` with `model`){% else %}subagent via `{{TOOL_AGENT}}`{% endif %} with ONLY the evidence strings and scores.
Without the {{TOOL_AGENT}} tool (e.g. a delegate), MUST instead return the script's JSON input with the plan and state the validator has not run.
The lead MUST run this step on it before presenting the plan. The delegate MUST NOT implement until the lead validates.

The validator prompt:

> For each `existing:` claim, MUST read the cited file/pattern/resource and confirm or dispute.
> MUST NOT dispute a `proposed:` claim for being absent from the code - judge only whether the design holds. MUST be skeptical - 9+ means near-perfect and is rare.
>
> 1. [category]: [score] - "[evidence]"
> ...

If the validator disputes any score, MUST lower it and re-run the script.

## 4. Gate and iterate

- **`pass: false`**: MUST improve the plan to address below-threshold categories, re-score ALL categories, and re-run the script. MUST NOT ask the user before improving. MUST repeat until it passes.
- **`pass: true`**: MUST present the scores, then the plan in this layout:
  - `#` heading naming the outcome, then one line of why.
  - `## What happens`: numbered plain-word steps.
  - `## Commits`: only where the plan commits - one item per logical change per `git.md`, saying whether pushed.
  - `## Check`: one line naming how success is verified.

If you cannot reach a passing score after deep investigation, {{TOOL_ASK}}.

**MUST NOT start implementation until both quality and confidence averages >= 9.**

Once passing, main MUST record capability decisions and why on the `feature/` and step-only decisions on their `task/` entities, creating any missing entities. Delegates MUST report them to main.

{{TOOL_WRAP_UP}}

> NOTE: if any of the rules contradict existing coding styles or best practices in the current project, they MAY be overridden - but this MUST be **explicitly** mentioned to the user.
