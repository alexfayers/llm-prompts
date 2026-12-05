// Shared by the pi extension and the Claude Code mod: the text of the context and prompt cache status row and of the status view. Keep it free of pi and Claude Code imports.

const MS_PER_MINUTE = 60_000;

/**
 * @param {{ isWarm: boolean, expiresAt?: number } | undefined} cache
 * @param {number} now
 */
function cacheLabel(cache, now) {
	if (!cache) return "cache: none";
	if (!cache.isWarm || cache.expiresAt === undefined) return "cache: cold";
	return `cache: warm ${Math.max(0, Math.ceil((cache.expiresAt - now) / MS_PER_MINUTE))}m`;
}

export const GIT_STATUS_ARGS = ["git", "status", "--short", "--branch"];

/**
 * The branch, its tracking state and the dirty file count, from `git status --short --branch` output, or unavailable without it.
 * @param {string | undefined} porcelain
 */
export function formatGit(porcelain) {
	if (porcelain === undefined) return "unavailable";
	const [header = "", ...changes] = porcelain.split("\n").filter(Boolean);
	const [, branch, tracking] = /^## (.+?)(?:\.\.\.\S+)?(?: \[(.+)\])?$/.exec(header) ?? [];
	return `${branch ?? header}${tracking ? ` [${tracking}]` : ""}, ${changes.length} dirty`;
}

/**
 * A titled group of the status view, indented, or the title with none.
 * @param {string} title
 * @param {string[]} lines
 */
export const group = (title, lines) => (lines.length ? [`${title}:`, ...lines.map((line) => `  ${line}`)] : [`${title}: none`]);

/**
 * The pinned asks as lines of the waiting group.
 * @param {{ id: string, text: string }[]} asks
 */
export const askRows = (asks) => asks.map(({ id, text }) => `ask ${id}: ${text}`);

/**
 * The status row of the context use and the prompt cache.
 * @param {{ context: { percent?: number }, promptCache?: { isWarm: boolean, expiresAt?: number } }} usage
 * @param {number} now
 */
export const usageRow = (usage, now) => `ctx ${usage.context.percent === undefined ? "-" : `${usage.context.percent}%`} | ${cacheLabel(usage.promptCache, now)}`;
