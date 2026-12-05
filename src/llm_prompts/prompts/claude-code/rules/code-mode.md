---
load_when: env:CLAUDE_CODE_EXPERIMENTAL_CODE_MODE
---

# Code Mode

The `REPL` tool runs a JavaScript script that calls tools as globals, e.g. `await Read({ file_path })`.

{% include "shared/includes/codemode-common.md" %}
- Where MCP tools are missing from your tool list, Code Mode routes them through the `REPL`: MUST call them inside a script.
