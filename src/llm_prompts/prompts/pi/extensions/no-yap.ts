// Keeps the no-yap mode the user turns on with /skill:no-yap or "use no-yap", or off with "stop no-yap", across compaction by restating it in the system prompt each turn.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const ENTRY_TYPE = "no-yap";
const TURN_ON = /^(\/skill:no-yap|(please\s+)?(use|turn on|start|enable) no-yap)\b/i;
const TURN_OFF = /^(please\s+)?stop no-yap\b/i;
const STATE = {
	on: "No-yap mode is on. MUST apply the `no-yap` skill.",
	off: "No-yap mode is off. MUST NOT apply the `no-yap` skill, whatever a rule says.",
};

export default function (pi: ExtensionAPI) {
	pi.on("input", (event) => {
		if (event.source === "extension") return;
		const text = event.text.trim();
		if (TURN_OFF.test(text)) pi.appendEntry(ENTRY_TYPE, { on: false });
		else if (TURN_ON.test(text)) pi.appendEntry(ENTRY_TYPE, { on: true });
	});

	pi.on("before_agent_start", (event, ctx) => {
		const saved = ctx.sessionManager
			.getBranch()
			.flatMap((entry) => (entry.type === "custom" && entry.customType === ENTRY_TYPE ? [entry.data as { on: boolean }] : []))
			.pop();
		if (saved) return { systemPrompt: `${event.systemPrompt}\n\n${saved.on ? STATE.on : STATE.off}` };
	});
}
