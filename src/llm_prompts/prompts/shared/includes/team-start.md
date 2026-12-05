{% if AGENT == "pi" %}
- You have no memory or MCP tools - your spawn prompt carries the facts you need.
{% else %}
- MUST set a task `in_progress` before {{ FIRST_STEP }}, and MUST confirm the owner field reads your own name.
- Claiming is not atomic: after claiming you MUST `TaskGet` again, and if the owner is someone else MUST NOT do the work - confirm with the winner and take another task.
{% endif %}
{% if EXTRA_BULLET %}
{{ EXTRA_BULLET }}
{% endif %}
{% if AGENT != "pi" %}
- After finishing a task, SHOULD claim the next unowned unblocked task instead of going idle.
{% endif %}
