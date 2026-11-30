# llm-prompts Source Editing

Decision order for touching this repo's own rule/skill/workflow/agent sources.

## 1. Gate

- MUST NOT create, edit or delete a rule or skill source file without an explicit yes in the current conversation - a correction, a hook reminder, or an obvious mapping is NOT permission.
- The proposal MUST name the exact file, the literal wording, and why. MUST iterate wording in conversation, write ONCE on the approved text.
- Persisting the learning to memory instead needs no permission.

## 2. Scope

- Generic across every project and person -> rule/skill. Specific to one person/repo/task -> memory, not here.
- Every line MUST hold for any repo, tool and user.
- A hook enforces with certainty; a rule/skill only requests compliance.
  Anything that genuinely must not happen, or any behaviour checkable at a tool call or lifecycle event, belongs in a hook, not a MUST/NEVER rule.
- A behaviour a hook can only partly catch deterministically MUST stay a SHOULD rule, with the hook as a note.
- Where the event reached for fires only after the change has landed, MUST check whether an earlier event can predict the outcome from the tool's own input, not conclude enforcement is impossible.

## 3. Rule vs skill

- A rule always applies, everywhere. A skill is one process for one task. Not clear which -> escalate to the user for a decision.
- A new mandatory skill or part MUST ship its `002-skill-usage` trigger line in the same change.

## 4. Dedup

- Find the real source file first with `llm-prompts source {{AGENT}}` - never guess a path.
- MUST scope prompt-rule audits and edits to the files listed in `${XDG_CONFIG_HOME:-~/.config}/llm-prompts/installed.json` (`$LLM_PROMPTS_HOME/llm-prompts/config/` when set),
  not every agent subdirectory under prompts/.
- MUST grep the rule AND skill sources for existing coverage - sharpen the most specific match in place, not a second overlapping instruction.
- MUST check you did not already make this edit earlier in the session.
- MUST find any rule, skill or `.github/instructions` file that conflicts with the edit, and suggest a fix for each conflict.
- Smallest edit that fixes the case - one sentence, not a new file.
- MUST check the edit against the prompt change checklist in CONTRIBUTING.md.

## 5. Write

- RFC 2119 bullets only; no filler, justification or restatement. MUST/MUST NOT for absolute requirements; SHOULD/SHOULD NOT for defaults overridable with good reason; MAY for free choices.
- A skill is a directory: SKILL.md plus optional scripts. Prefer a script or hook over prose wherever the step is checkable or computable exactly.
- New skill: `src/llm_prompts/prompts/shared/skills/<name>/SKILL.md`, `name` = directory, `description` states what + when. Directory scan registers it.
- A task that fits an existing skill's group SHOULD be a part of it: a sibling `<part>.md` listed in that skill's index, never named `SKILL.md`.
  A skill a hook or `pi_skills` names MUST keep its own `SKILL.md`.

## 6. Size

- Just write it. A hook blocks an oversized rule/skill/workflow file.
- Compressing or rewriting MUST keep every directive and condition. `MUST NOT` stays `MUST NOT`, and no qualifier is dropped.
  A plainer wording MUST still require what the old one did, such as a length limit, not a nearby rule in its place.
- Blocked -> compress that file: cut filler words, redundant reasoning, duplication, and restatements. Never split the file or raise the ceiling. In a multi-edit sequence, apply shrinking edits first.

## 7. Commit and PR

- Commit the change right after making it. Do not leave it uncommitted.
- Where no auto-reinstall hook runs (cline-hooks not installed), MUST run the installed `llm-prompts update` after editing a source.
- If an unpushed commit already changes the same rule or skill, fix that commit up instead of making a new one.
- Keep a compression edit in its own commit, separate from the content change - easier to review.
- MUST set a review tier with `llm-prompts contribute ready --tier agent|owner|non-owner`, which sets the `review:<tier>` label.
  The `owner` tier waits for the owner's `approved` PR comment. The `non-owner` tier also waits for one approval from another collaborator.
  MUST pick `owner` only for user-data loss with no fallback, a weaker secret, permission, sandbox or guard,
  or a user-visible default flip the user did not ask for.
  Otherwise MUST pick `agent`, including for skill text edits and migrations that copy data and keep a fallback.
- To open the change as a PR: `{{SKILL_DIR}}/contribute.md`.
