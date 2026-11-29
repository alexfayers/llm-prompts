---
name: session-end
description: Wrap-up checklist - persist memory, check TODOs, leave nothing lost. Use before marking a task complete or ending a conversation.
---

# session-end

Before you end the session or {{TOOL_COMPLETE}}, work through this checklist:

1. **Persist memory (MANDATORY).** Save every lasting fact (decisions and why, gotchas, corrections, new preferences, open follow-ups) to project and/or global memory.
   MUST make at least one memory write (`create_entities`, `add_observations` or `set_entity_status`) before completing, unless nothing lasting was learned and no `task/` was worked on.
   With nothing lasting learned, write nothing new and only set the worked-on task's status.
   - Store only current-state facts and learnings, NOT session logs, implementation play-by-play, or anything duplicating steering rules.
     Place each per `memory.md`: a capability's gotchas and lasting decisions on its `feature/`, never how the code does it.
     Reusable how-tos go in a project-scope or `global` `pattern/` tree, never a hub.
     On resolving a task, move its gotchas to the `feature/` and how-tos to a `pattern/`, split each open follow-up into its own `planned` `task/`, then trim it to: the ask, a decision and why.
     Add an outcome line only for what git can't show: where it landed (PR number, merged, deployed), what is unverified, a surprise.
{% if AGENT == "pi" %}
   - Shared agent-team `tower_do` board items are not memory. If a board is active, run `tower_do_status` and check every non-`completed` item, including anything explicitly deferred.
     Each such item MUST get its own memory `task/` entity (status `planned`/`blocked`, `implements` its `feature/`) if it doesn't already have one.
{% else %}
   - Shared agent-team `TaskList` items are not memory - they die with the session.
     If a `TaskList` is active, run `TaskList` and check every non-`completed` item, including anything explicitly deferred.
     Each such item MUST get its own memory `task/` entity (status `planned`/`blocked`, `implements` its `feature/`) if it doesn't already have one.
{% endif %}
2. **Update task entities.** Set the status of every `task/` worked on (`resolved`, `blocked`, etc.) in every project scope touched this session, not just the starting one.
   Planning (`pre-implementation`) creates the `feature/` and step `task/` entities, and implementation resolves each step. MUST only reconcile leftovers here.
   Work never planned MUST get its `feature/` and `task/` entities now only if it left lasting facts or open follow-ups.
3. **Reflect on {{RULE_FILES}}.** After user feedback or corrections, update the {{RULE_FILES}} or skill files needed to prevent a repeat. Apply improvements directly.
4. **Review tasks.** Skip if arrived here from the `handoff` skill.
   Run `search_all_projects(query="task", projects=[...], expand_groups=True, entityType="task", status=["in-progress", "planned"], names_only=True, limit=500)` over each project touched this session
   plus `global`. MUST list only tasks this session worked on, unblocked or found. MUST run the `todos` skill and show the full list only when the user asks.

   Present ONE markdown table, not prose or bullets: one row per item, grouped by project, in-progress, then planned, then TODOs.
   Fill "What it is" from the task name, blank where the name says it. Call `get_entity_with_relations` only on tasks the user picks. Omit empty projects:

   ```
   | Project | Status | Task | What it is |
   |---|---|---|---|
   | <project> | in-progress | <task-name> | <what-it-is> - <status/next-step> |
   | <project> | planned | <task-name> | <what-it-is> [- unblocked by this session] [- blocks: <other-task>] |
   | <project> | TODO | <file>:<line> | <text> |
   ```

   Append bracketed tags only when they apply. Render a positive vote_score as star symbols (e.g. ★3) after the task name.

5. **Hand off remaining work (conditional).**
   If incomplete work in this project or directly related remains (`in-progress` tasks, related `planned` tasks,
   or any non-`completed` shared {% if AGENT == "pi" %}board{% else %}`TaskList`{% endif %} item per step 1),
   run the `handoff` skill{% if AGENT == "pi" %} and compact with it{% else %} to write `HANDOFF.md`{% endif %}.
   Base it on step 4, limited to the current or related effort. Do NOT trigger on the broad cross-project backlog.
   Skip if no such work remains, or a `HANDOFF.md` was already written this session, or arrived here from `handoff`.
6. **Suggest contributing local changes.**
   SHOULD run `llm-prompts contribute list`. If it shows anything worth contributing, point the user at the `llm-prompts` skill's `contribute.md` - MUST NOT run it yourself.

Then give the user a few bullets of concrete outcomes (what changed, was decided or fixed), not a replay of the checklist or tool calls.
Then tell the user "I have followed the session-end checklist" - and, if produced, that a handoff doc is ready at `HANDOFF.md`.

This checklist does not check uncommitted or unpushed changes - use `check_repos.py` (`git-usage` skill) for that.
