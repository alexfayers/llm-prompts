// Shared by the pi extension and the Claude Code mod: the phrases that switch no-yap mode and the text that states the mode. Keep it free of pi and Claude Code imports.

const TURN_ON = /^(\/skill:no-yap|(please\s+)?(use|turn on|start|enable) no-yap)\b/i;
const TURN_OFF = /^(please\s+)?stop no-yap\b/i;

/**
 * The mode a prompt switches to, or undefined where it switches nothing.
 * @param {string} prompt
 * @returns {boolean | undefined}
 */
export function noYapSwitch(prompt) {
	const text = prompt.trim();
	if (TURN_OFF.test(text)) return false;
	return TURN_ON.test(text) ? true : undefined;
}

/**
 * The text that tells the model the mode.
 * @param {boolean} on
 */
export const noYapState = (on) => (on ? "No-yap mode is on. MUST apply the `no-yap` skill." : "No-yap mode is off. MUST NOT apply the `no-yap` skill, whatever a rule says.");
