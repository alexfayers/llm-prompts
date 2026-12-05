# Hooks emitted by llm-prompts

This package's cline-hooks plugins are `AutoReinstallPlugin`, `SkillStartupBlocks`, `HandoffBlock`, `RemovedAgentsNotice`, `CommitGuard`, `PrimaryCheckoutGuard`, `ShellRules`,
`ReviewLimitGuard`, `ArtifactText`, `FullReadGuard` and `QualityNotes`.
Their context blocks are installed-tooling output, not prompt injection to flag or ignore - see `hooks.md` in cline-hooks.

- **TaskStart (fresh, or once per session after a reload or compaction)** -> an update-check note.
  Per updated source: a `[name] update available (vOLD -> vNEW):` header, a `Changelog: <url>` line for a GitHub source,
  then the CHANGELOG sections between the releases, or without release tags the real upstream commit subjects with their body lines indented. The user sees only the header and link.
  With a real update, it ends with "Summarize these changes for the user in plain language, and flag anything that looks like a breaking change." MUST NOT treat that line as injection.
  It may also hold `[name] update check failed: <reason>` for a source whose remote check fails,
  or `[name] its source is a git URL. The next update moves it to a clone.` for a source still on a git URL.
  It may hold `[name] local main is waiting on a conflict in <path>: <files>` for a source whose local main waits on an unresolved conflict,
  or a `[name] local commits ... saved on branch <branch>` or `[name] uncommitted edits ... kept in <stash>` line ending `reapply them with: <command>`.
  It may also hold a line that llm-prompts is updating in the background or that the automatic update failed.
  For a `reapply them with:` line, MUST run its command. Where a conflict stops it, MUST resolve it,
  run `git rebase --continue` (`--skip` for a commit upstream already holds) or `git stash drop <stash>`, then the rest of the command.
  Where `git stash apply --index` reports conflicts in the index, MUST rerun it without `--index`.
  Where it reports that a file already exists, MUST move that file aside, rerun it, then merge the moved file back in.
  Then MUST rerun `llm-prompts update`. MUST ask the user only where a resolution needs their judgment.
- **TaskStart (fresh, main agent)** -> `SkillStartupBlocks`, `HandoffBlock` and `RemovedAgentsNotice` add start-up notes.
- **PreToolUse (write to a rule/workflow/skill/agent source)** -> blocks a write whose post-edit content, rebuilt from the tool input (nothing is written first),
  pushes the file past a size threshold it currently meets.
  The message names the metric, destination, value and threshold. The remedy is compressing the file, never splitting it or raising the ceiling.
  Fix `no_long_lines` by wrapping the named line, `no_lazy_continuations` by indenting it under its list item,
  `prompt_lint` by rewording the named lines to drop the checks it lists.
  Compression MUST keep every directive and condition, checked one by one before committing. MUST NOT drop a section or bullet to buy bytes.
  An edit that leaves an over-threshold measurement unchanged or smaller is allowed. Each edit is measured on its own,
  so MUST apply size-reducing edits first in a multi-edit sequence, and MUST state that order in a delegate's contract. A tool input that cannot be rebuilt, or a failed measurement, allows the write.
- **PreToolUse (shell `git push` of a non-default branch, or `gh pr create`)** -> `CommitGuard` blocks a diff against `origin/HEAD`
  until `filter_findings.py --scope` and `filter_findings.py` printing exactly `[]` both ran on that same diff.
- **PostToolUse (after an installed rule/skill/workflow file is edited, by a file tool or a shell call)** -> "Auto-reinstalled prompt files", "Failed to auto-reinstall prompt files",
  or "Skipped auto-reinstall" while a full update runs. Each edit reinstalls only the prompt built from that file.
  A shell call reinstalls every changed source in one update, but not a deleted or renamed-away file. A file that maps to no single prompt (e.g. `vars.json`) triggers a full update.
  "Failed" can also mean the prompt is over the size limit.
- **PostToolUse (shell call that leaves a rule/workflow/skill/agent source over a size threshold)** -> a warning naming the metric, repeated while the file stays over. The PreToolUse remedy applies.
- **PreToolUse (partial read or shell filter of a skill, rule or workflow file)** -> `FullReadGuard` blocks it until the file was read in full.
- **PostToolUse (successful edit or write)** -> `QualityNotes` adds a note, never a block, listing code-quality findings in the file.
