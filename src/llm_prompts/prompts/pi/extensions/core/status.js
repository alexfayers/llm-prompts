// Shared by the pi extension and the Claude Code mod: the text of the context and prompt cache status row. Keep it free of pi and Claude Code imports.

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

/**
 * The status row of the context use and the prompt cache.
 * @param {{ context: { percent?: number }, promptCache?: { isWarm: boolean, expiresAt?: number } }} usage
 * @param {number} now
 */
export const usageRow = (usage, now) => `ctx ${usage.context.percent === undefined ? "-" : `${usage.context.percent}%`} | ${cacheLabel(usage.promptCache, now)}`;
