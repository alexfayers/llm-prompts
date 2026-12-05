---
name: lead
description: Run a pipeline of delegates that each own one change from request to a merged PR or code review. Use when a lead session staffs one or more changes.
---

# lead

## Intake

- MUST file each new problem as a short issue with success criteria before starting its owner.
- MUST get the user's approval for any item they did not ask for.
- MUST track each item as its own memory `task/` entity.
- SHOULD order work by what improves the workflow now first.

## Owners

- MUST start one owner delegate per issue or change.{% if AGENT == "pi" %} Each is a `fork` `team` with `branch` and `base`,
  so its writers land on that branch and it pushes it{% else %} Each can start its own delegates,
  with each writer in its own worktree or the repo's isolated workspace mechanism{% endif %}.
- Each owner task MUST be self-contained: the issue, the branch, the repo's test command, that it may push and open the PR, and that it follows the `lead` skill's Owners section.
- The lead MUST only start the owner and read its one-line result. MUST NOT run the change's review, scan, tests, push, PR or merge steps itself.
- The owner MUST, in order:
  1. Start a writer whose commits land on the owner's branch.
  2. Start a cold reviewer and run the review loop per `pr-review`'s `review-loop.md`, resuming the writer with findings, until `CLEAN`.
  3. Run any pre-push scan the rules require in its own call, then the repo's full test suite, to a pass.
  4. Push its branch and open a draft PR or review, with any agent-review label the repo uses in the create call.
{% if AGENT == "pi" %}
  5. Once the PR is open, mark it ready with auto-merge through the repo's own ready or merge command, else mark it ready and enable auto-merge.
     MUST NOT start a watch, even where another skill says to watch CI.
{% else %}
  5. Wait with one foreground watch on its PR until CI ends, per the watch command and interval the rules name, with a timeout.
     On a pass, mark it ready with auto-merge through the repo's own ready or merge command, else mark it ready and enable auto-merge.
     Re-arm that watch until it merges.
{% endif %}
     Before marking it ready, add an owner-review label where the repo needs one.
     A PR left for the user's review or merge MUST be marked ready per the repo's ready command and carry that label,
     never a draft, an agent-review label or none.
  6. CI failures, review comments and conflicts -> MUST have the writer fix or rebase, back to step 2, until it merges.
     MUST NOT rebase by hand where the repo's automation rebases auto-merge PRs. Otherwise rebase it on the base.
{% if AGENT == "pi" %}
  7. Reply with one line: the PR number and its merge state.
     The lead resumes this owner on each CI failure, review comment or conflict, for step 6.
{% else %}
  7. Reply with one line: the PR and its merge state.
{% endif %}
     Where only a person can act (an approval), MUST reply blocked with that ask.

## Watching

- MUST run one background watch over all the user's open PRs or reviews across the repos, with the watch command the rules name, in follow mode.
  For GitHub: `llm-prompts watch gh-pr --author @me --repo <each> --follow --json --interval 300 --until merged --until ci=fail --until ci=cancelled
  --until conflicts --until comments --until approval`.
{% if AGENT == "pi" %}
  Log matches MUST match `"condition": "<alias>"` or a quoted value, never a bare word: every line holds every field name.
{% endif %}
- The lead MUST NOT start one watch per change, nor poll in the foreground.
- Per event, the lead MUST:
{% if AGENT == "pi" %}
  - `ci=fail`, `comments` or `conflicts` -> resume the owner that replied for the event's `branch` (`fork_resume` with a task).
    MUST NOT act where that owner still runs. With none, start a new owner that checks out the pushed branch itself.
{% endif %}
  - `ci=cancelled` -> `gh run rerun <id>` for each run from `gh run list --commit <head> --status cancelled`.
  - `merged` -> delete the branch.
  - `state=CLOSED` or `ci=approval` -> ask the user.
- On each merge, MUST record it in memory and resolve its task.
- MUST restart the watch after a reload.

## Staffing

- SHOULD keep the delegate count near the configured cap, and refill it after every result, within the in-flight review limit.
