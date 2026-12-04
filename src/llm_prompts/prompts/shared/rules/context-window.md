# Context Window Management

## Efficient Tools
- SHOULD use dedicated read/search/edit/write tools over shell commands for file operations - a dedicated tool returns only the relevant content
- MUST NOT read or filter a whole file's contents via shell commands (e.g. `cat`, `grep`, `head`, `tail`) when a dedicated read/search tool is available
- MUST NOT read an entire large file at once. MUST search it with a targeted query/pattern, or read it in bounded chunks.
  Except: MUST read a skill or workflow, and every file it links or names for the task, in full before following it - in bounded chunks where large,
  with any capped or truncated result fetched to its end. A search or partial read MUST NOT replace the full read
- SHOULD use targeted, scoped queries over broad searches (compact memory searches excepted)
{% if AGENT == "pi" %}

## Checkpoint rewind
- SHOULD `checkpoint rewind` after a finished detour (investigation, debug loop, exploratory calls) once only its conclusion matters, and after large raw outputs (logs, diffs, dumps) already acted on
- Before compacting, MUST try a rewind first. Compact only when a rewind can't free enough (most of the context is old history)
- MUST NOT rewind over raw detail that later steps still need
- Before an action that breaks the prompt cache (`reload_now`, `restart`) on a large context, SHOULD rewind or `compact_now` first, with the pending action named in the summary, then run that action
- Before an idle wait likely to outlast cache warming (a long CI watch, the user away), SHOULD rewind or `compact_now` while the cache is warm, so the next request rebuilds only a small cache
- A rewind or `compact_now` summary MUST open with a Goals section: each active effort's goal and why, quoting the user's words.
  A handoff doc follows the `handoff` skill's structure instead.
  The summary MUST name each in-progress memory `task/` entity, and keep every finding, decision, open ask and unanswered fork `ASK:` line from the region it replaces,
  and restate each fact it relies on, never "per earlier summary" or "prior summaries still hold".
  A rewind summary MUST end by saying to keep using checkpoints (rewind after each detour)
- SHOULD rewind to a recent call or `user`, `turn` or `fork:<name>` rather than to an old mark
- A rewind or `compact_now` summary MUST give each PR, issue, CI or merge state with the UTC time it was read (e.g. "PR #123 open at 14:02 UTC"), or leave it out.
  Later steps MUST re-check a timed state live before acting on it
{% endif %}
