---
applyTo: "**/*.{ts,tsx,js,mjs}"
excludeAgent: "cloud-agent"
---

# TypeScript and JavaScript review

## Tests

- Load a Pi extension in a test with `loadExtension` and the fakes in `tests/ts/helpers.ts`.
- In cline-hooks, test `extension.ts` from `tests/test_pi_extension.py` through `tests/pi_extension_harness.mjs`.
- A Pi extension runs again on `/reload`. Flag state that a second start in one process duplicates or loses, and a `/reload` fix with no test that starts the extension twice.
