// Shared by the pi extension and the Claude Code mod: the log of pinned asks and the rules of the asks tool. Keep it free of pi and Claude Code imports.

/** @typedef {{ title: string, description?: string }} AskOption */
/** @typedef {{ action: "add" | "resolve", id?: string, text?: string, options?: AskOption[] }} AskEvent */
/** @typedef {{ id: string, text: string, options?: AskOption[] }} Ask */

/**
 * The asks added and not yet resolved, oldest first.
 * @param {AskEvent[]} events
 * @returns {Ask[]}
 */
export function openAsks(events) {
	/** @type {Map<string, Ask>} */
	const open = new Map();
	for (const { action, id, text, options } of events) {
		if (!id) continue;
		if (action === "add") open.set(id, { id, text: text ?? "", options });
		else open.delete(id);
	}
	return [...open.values()];
}

/**
 * One `<id>: <text>` line per ask.
 * @param {Ask[]} asks
 * @returns {string[]}
 */
export const askLines = (asks) => asks.map((ask) => `${ask.id}: ${ask.text}`);

/**
 * The open asks, one per line.
 * @param {AskEvent[]} events
 */
export const listAsks = (events) => askLines(openAsks(events)).join("\n") || "no pending asks";

/**
 * Check an asks tool call against the log and build the event it appends.
 * @param {AskEvent[]} events
 * @param {AskEvent} call
 * @returns {{ event: AskEvent & { id: string }, confirmation: string }}
 * @throws {Error} where the call is invalid
 */
export function askEvent(events, { action, id = "", text, options }) {
	if (action === "add") {
		if (!text) throw new Error("add needs text");
		if (id) throw new Error("add assigns its own id: drop id, and resolve with the id that add returns");
		const newId = `a${events.filter((event) => event.action === "add").length + 1}`;
		return { event: { action, id: newId, text, ...(options?.length && { options }) }, confirmation: `ask ${newId} pinned` };
	}
	if (options) throw new Error("options are only for add");
	if (!openAsks(events).some((ask) => ask.id === id)) throw new Error(`unknown ask "${id}"`);
	return { event: { action, id }, confirmation: `ask ${id} resolved` };
}
