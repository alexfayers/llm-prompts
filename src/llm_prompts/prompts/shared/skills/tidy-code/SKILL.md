---
name: tidy-code
description: "Shrink code in a changeset or file - remove duplication, dead code, verbosity - keeping behaviour. Use to tidy, shrink, reduce, deduplicate, DRY up, consolidate, or simplify code."
---

# Tidy Code

**Goal: fewer lines, identical behaviour.**

- Every accepted change MUST delete more than it adds.
- MUST NOT alter behaviour, including an error message, default or edge case. MUST keep it byte-identical.
  A behaviour change is a separate task: record a TODO and leave it out.
- MUST NOT bug-hunt (`cr-review`). A redesign is in scope ONLY if it is simpler AND byte-identical, with no abstraction and no behaviour change.
- Use it for dead code, copy-paste, boilerplate that could collapse, or a commit that bloated a file.

## Scope

- Changeset (default): `git -P diff` plus `git -P diff @{u}..`. A file or module when named.
- A wider scope MUST be explicitly asked for. It is higher risk and needs more verification.
- MUST stay minimal, with no unrelated reformatting or "improving" outside the reduction.

## Workflow

1. Gather the target code per scope. MUST read it for conventions (naming, error handling, types) and match the existing style.
2. Find reductions with parallel read-only subagents in one message, one per category:
   - Dead or unreachable code: unused functions, params, imports, variables, unreachable branches, commented-out blocks.
   - Verbatim repeats: an identical expression, statement, idiom or literal repeated, even one line, across files.
   - Duplication: near-identical blocks that differ by a few values (method, key, message), extractable into a helper, generator, constant or data-driven loop.
   - Redundancy: needless intermediate variables, redundant conditionals, manual loops a comprehension or builtin replaces, repeated literals one constant replaces.
   - Structural collapse: parallel if/elif arms or dict lookups varying by one value, repeated record construction, boilerplate a small abstraction erases.

   Each agent returns candidates only: file and line ranges, an exact grepped count (MUST NOT estimate), lines-removed estimate, invariant vs varying parts,
   and behaviour-preserving confidence. Main merges, dedupes and ranks them by lines removed, and MAY skip the fan-out on a trivial scope.
   MUST NOT merge blocks that share syntax but not meaning. MUST leave them separate when unsure.
3. Apply the highest-value reductions first (most lines for least complexity). MUST apply edits one at a time: one edit, one test run, one commit.
   MUST NOT write in parallel. Worktree isolation is no substitute (no `build`/`env` symlinks).
   - For duplication MUST use the lightest abstraction (parameter > generator > data-driven lookup > constant), and reuse an existing one over recreating it.
   - MUST confirm a new param is used, and MUST inline a value that is always the same constant.
     A boolean param that switches between two unrelated paths is two functions in one.
   - MUST add imports with the code using them, and keep each edit revertible.
   - MUST verify an introduced type name exists in the installed stub or library version: grep the stub or reuse an imported type.
   - Before deleting an "unused" symbol, MUST grep the whole package to check it isn't re-exported, referenced by string, or public API.
   - Fewer lines MUST also be clearer. Do not golf lines at the cost of readability.
4. Prove behaviour is unchanged.
   - Existing tests MUST pass unmodified. Editing a test to pass means behaviour changed: MUST stop and reconsider.
   - MUST preserve tests asserting call counts, ordering and side effects.
   - MUST build and run the full suite (`pre-implementation`, project build skill). Linting and formatting MUST pass.
5. Gate: the diff MUST be net-negative, or net-neutral with a clear maintainability win.

   ```bash
   python3 "{{SKILL_DIR}}/check_reduction.py" [range]
   ```

   `range` is an optional commit range (e.g. `@{u}..`), default the working tree vs `HEAD`.
   It prints JSON (`added`, `removed`, `net`, `pass`, `reason`) and exits non-zero past the +5-line neutral band.
   - `pass: true` with `net` <= 0 clears outright. `net` 1-5 clears only with an obvious structural win, else MUST revert.
   - MUST revert a net-positive diff (over about 5 lines), any behaviour change, an abstraction that doesn't simplify call sites,
     and a helper that costs as many lines as it saves.
   - Duplication REQUIRES 3+ sites to pay for a helper. Verbatim repeats are net-negative at 4+, by grepped count.
   - Nothing qualifies: report "left as-is". MUST report lines removed vs added and, for a neutral-cost change, the specific win.
6. Commit per repo style and `git-usage`. One coherent reduction is one commit, or amend it into the unpushed or unapproved commit it belongs to.
