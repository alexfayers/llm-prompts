// Deletes the env vars a pi session sets for itself and its delegates, so the TS tests see the same env in a pi shell as in CI.
const PI_SESSION_VARS = new Set([
	"PI_CACHE_RETENTION",
	"PI_CODING_AGENT_DIR",
	"PI_CONTEXT_CHECKPOINT_NUDGE",
	"PI_CONTEXT_CHILD",
	"PI_CONTEXT_FORK_MODE",
	"PI_CONTEXT_MEMBERS_FILE",
	"PI_CONTEXT_ROLE",
	"PI_CONTEXT_RUN_ID",
	"PI_CONTEXT_SLOT",
	"PI_CONTEXT_SLOTS_DIR",
	"PI_CONTEXT_WORKTREE",
]);

export const isPiSessionVar = (key: string) => PI_SESSION_VARS.has(key) || /^PI_(SUBAGENT|SESSION)_/.test(key);

for (const key of Object.keys(process.env)) if (isPiSessionVar(key)) delete process.env[key];
