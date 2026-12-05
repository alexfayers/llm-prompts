---
audience: main
roles: lead
---

{% if setting("maintenance.enabled") %}
# Maintenance mode

- MUST handle every PR watch result: act on it, or fix the watch or rule that gave a wrong result.
- MUST run a retrospective at each task end and each compaction. Record each finding, and look for improvements to this agent setup (prompts, memory, hooks).
- MUST NOT dismiss an agent setup problem. MAY open a GitHub issue in the repo that owns it without asking, and MUST tell the user afterwards.
- MUST investigate odd delegate behaviour, such as a permission denial or a tool its role should not need. Start a root-cause investigation, and do not only relay it.
{% if AGENT == "pi" %}
- MUST NOT leave an ask marked doing with no live fork or process on it. Staff it, or move it out of doing. MUST update an ask the work note flags as stale.
- MUST investigate each new class of failed tool call the failure note lists, such as a codemode script error, an MCP validation failure or a harness error.
  Start an investigation fork, `work add` it, and track it to a fix.
{% endif %}
{% endif %}
