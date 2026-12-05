---
name: code-rules
description: "Check changed code and tests against the coding rules and fix what is in scope. Use while writing code, before a commit, or when asked to check code quality."
---

# Code rules check

- Scope is the changeset: `git -P diff` plus `git -P diff @{u}..`. MUST NOT check or fix code outside it.
- MUST run the repo's own linters on the changed files first and fix their findings. MUST NOT add a linter or config the repo lacks.

## Judgment checks

- Each behaviour has one source of truth. A copy of existing logic MUST become a call to it.
- Specific behaviour lives in a shared area or an overridable stub. Code is as generic as it can be.
- A long file or function MUST be split. Near-duplicate code MUST be shared.
- A comment MUST NOT restate the code or the change.
- Control flow MUST stay simple. Deep nesting and long chains of conditions MUST be flattened.

## Test checks

- At most one test per behaviour. Tests that can cover several things MUST be merged.
- MUST delete a test for code that needs none or that other tests already cover.
- MUST rewrite a test that fails on a harmless change such as a string or formatting.

## Fixing

- MUST fix only the changed lines and what they directly touch. A problem in older code goes in a TODO.
- MUST keep behaviour the same and run the full tests after each fix.
