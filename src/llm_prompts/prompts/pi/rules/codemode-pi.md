---
roles: all
---

# Codemode - pi-specific

{% include "shared/includes/codemode-common.md" %}
- Where a schema hint shows a result shape, MUST read `r.structuredContent`, not `JSON.parse(r.content[0].text)`. Where it is absent, search the text by match.
- SHOULD put a memory write in the next codemode script you run.
- MUST NOT declare a codemode script variable named `tools`.
- Where the tool name is known, MUST NOT search for it. Before its first call, MUST read its arguments with `describeTool("mcp__<server>__<name>")` unless its schema is already in context.
- Where `llm-prompts watch` has no source, MAY poll with `await tools.sleep({ ms })`.
