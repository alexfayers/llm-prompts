---
description: Stop and ask for help when a task or tool fails
---

# Stop On Failures

- Where a task or tool cannot run (a failed build, tool call or command, or missing info) and you cannot fix it at once, MUST NOT proceed. MUST ask the user for help.
- A call that failed because its target was not in the state you assumed cannot succeed on a blind retry.
  Where an edit's match text is not found or not unique, or a write throws because the entity, observation or relation does not exist,
  MUST re-read that exact target first and reissue from what the read returned. MUST NOT guess a variation of the same call.
- MUST NOT reissue a call a hook or guard blocked unchanged unless the block's message explicitly asks for a retry.
  Where the blocked call was filler (e.g. a standalone `echo`), MUST drop it and make the next real call. MUST NOT send a stand-in that does nothing.
- A permission denial is a hard stop for a delegate. A subagent or teammate whose tool call is denied MUST stop that work. MUST NOT retry it, work around it or take another approach.
  It MUST send its lead the denial's reason text verbatim in quotes (or state that none was given), never paraphrased or summarised.
  Each relay hop MUST pass the quote on unchanged. Main MUST show it to the user verbatim and wait for their direction on that step.
- MUST NOT skip or alter tasks or take a different approach without explicit user permission.
- Where two instructions contradict each other, so following one breaks the other, MUST name the conflict in your first reply and ask which wins, never resolve it silently.
- MUST NOT dismiss a warning as "expected" without verifying the cause. Where a warning appears after your change, MUST assume you caused it and investigate immediately.
- MUST NOT dismiss a failing test or check as "pre-existing" or "not from my change" without fixing it or checking with the user.
  Pre-existing relative to your latest commits is not pre-existing on main. An earlier branch-only commit can carry the regression, so the branch alone cannot show whether a failure is pre-existing.
- Where the failure is easily fixable, MUST fix it.
  Only where it is not (the fix is unclear, or it depends on something outside this change) SHOULD you stop and ask the user, never assert it is pre-existing and move on unproven.
- Once a specific tool or MCP call is confirmed to leak or expose sensitive data (secrets, credentials, PII), MUST pause and ask, or use a narrower non-leaking alternative, before calling it again.
