// Keeps the no-yap mode the user turns on with /skill:no-yap or "use no-yap", or off with "stop no-yap", across compaction by adding a hidden message with the state when it changes or after a compaction, so the system prompt stays cached.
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

	pi.on("before_agent_start", (_event, ctx) => {
		const branch = ctx.sessionManager.getBranch();
		const saved = branch.flatMap((entry) => (entry.type === "custom" && entry.customType === ENTRY_TYPE ? [entry.data as { on: boolean }] : [])).pop();
		if (!saved) return;
		const compaction = [...branch].reverse().find((entry) => entry.type === "compaction");
		const firstKept = compaction ? branch.findIndex((entry) => entry.id === compaction.firstKeptEntryId) : 0;
		const kept = compaction ? branch.slice(firstKept >= 0 ? firstKept : branch.indexOf(compaction)) : branch;
		const content = saved.on ? STATE.on : STATE.off;
		const sent = [...kept].reverse().find((entry) => entry.type === "custom_message" && entry.customType === ENTRY_TYPE);
		if (sent?.type !== "custom_message" || sent.content !== content) return { message: { customType: ENTRY_TYPE, content, display: false } };
	});
}
