# Opening a PR

Covers llm-prompts, cline-hooks and mcp-memory. Read the TARGET repo's AGENTS.md (else CONTRIBUTING.md) and `.github/PULL_REQUEST_TEMPLATE.md`. Never apply another repo's.

- MUST open every PR as a draft until review is clean. MUST NOT request reviewers unasked.
- MUST NOT rewrite commits backing an approved PR. New work MUST get its own commit and PR. MUST ask if unsure.
- MUST get different-model review and fix notes until re-review has none, then MUST run `contribute ready --tool NAME N --tier TIER`
  to mark it ready, with squash auto-merge and `review:<tier>`. MUST NOT use `--admin`.
  What each tier needs: <{{ ci_url() }}#blocked-prs>.
- `watch gh-pr` MUST add `--until comments`, on ready PRs also `--until 'label=blocked*'`.

## Prompt sources (`**/prompts/**`)

Prompts use `llm-prompts contribute`, never a manual branch. Each worktree branch is one PR:

- MUST work in a `git worktree` on your own branch from `origin/main`, any number of commits ahead.
  `list` shows each worktree's state offline, flagging a diff over `.github/pr-body.json`'s line guideline.
- A change needing another unmerged same-repo change MUST go in that change's worktree and PR, never stacked.
  `sync` skips a branch holding another worktree's or other local `main` commits.
- `sync --tool NAME --branch B` records the worktree, local only: `sync` squashes it into local `main`, pulls remote changes, never pushes or touches a PR.
- `sync --tool NAME --why B "TEXT"` records B's PR Why, local only, and MUST precede `--ready`. `sync` skips (exit 1) a PR with an empty required section.
- `sync --tool NAME --ready B` lets `sync --apply` push B as `<login>/contribute/B` and open its PR (ready with `--reviewed B`) per the repo's template,
  then refresh its What, and its title only while sync wrote it. `--local B` reverses it. `--forget B` drops it.
- `sync --rescan` records your open PRs in worktrees, local only. `--only B` syncs B alone.
- `sync` is a dry run until `--apply`. It rebases onto `origin/main` unless approved, runs CI checks, then pushes.
  It force-pushes only a PR unchanged remotely since last sync. Once it merges, `--apply` removes the worktree and branch.
- `update --apply` rebases your open PRs behind `main`, leaving auto-merge PRs to the rebase queue unless `--include-auto-merge` or `--pr` names them.
- MUST NOT edit local `main` by hand. `update` copies ready worktrees into it, then installs. On a conflict naming a worktree, MUST resolve its files, `git add`, rerun.
  A merged PR's copy fails, keeping no worktree.

## Other

- `contribute` works without gh given GH_TOKEN or GITHUB_TOKEN.
- MUST keep each primary checkout on `main` and work in a worktree, never a fresh clone.
- Every PR SHOULD target `main`. Link PRs across repos only with `sync --depends-on` (`TOOL:BRANCH` or `owner/repo#N`).
  Sync writes the `Depends on` lines. MUST NOT copy another PR's commits or add rebase notes.
- Shared CI logic MUST live in {{ ci_repo }}. Other repos MUST import it, not copy it.
- Check push access with `gh repo view --json viewerPermission`. Without `WRITE`/`MAINTAIN`/`ADMIN`, push to a fork from `gh repo fork --remote`, else `git push -u origin <branch>`.
  Then `gh pr create --draft --fill` (`--head <username>:<branch>` for a fork).
- To change your own PR, MUST fold each change into its commit with `git commit --fixup=<sha>` and `git -c sequence.editor=: rebase -i --autosquash <base>`, push with `--force-with-lease`
  and edit the PR in place. MUST close only a dropped PR.

## Before opening

- MUST set the issue's status per `{{SKILL_DIR}}/issue-rules.md`: `In progress` when a writer starts.
- Run the target repo's `just`.
- Changed prompt sources MUST stay within their size budget. In llm-prompts, SHOULD link the user to CI's size-report comment.
- Before each push, MUST pass the repo's gate. A manual PR branch MUST hold exactly one commit in `origin/main..HEAD`.
  MUST push with a timeout, using `--force-with-lease` only after rewriting. After each PR create or update, MUST watch CI and fix failures.

## PR content

- Follow the template (What/Why, optional Dependencies/Issues). MUST run `llm-prompts contribute check-body FILE` on a body before `gh pr create`/`gh pr edit`.
- `sync` writes the recorded Why and no placeholder comments. A body edit MUST NOT contain `<!--`. Sync marks its What bullets `[](#sync)`.
  At most 3 short bullets per section, not restating the title. Descriptions MUST be easy for reluctant reviewers to follow.
- Title: first commit's subject plus `(+N more)`, the squash subject. A multi-commit PR MUST set one with `--title B "TEXT"`.
- Description: full-sentence WHAT and WHY bullets, not HOW. No diff restating or process notes.
- MUST post an eagle-vision plan directory you used or the user names once, as its own PR comment:
  `python3 "{{SKILL_DIR}}/../eagle-vision/focus.py" comment <dir> | gh pr comment <pr-url> --body-file -`. MUST NOT put it in the description.
