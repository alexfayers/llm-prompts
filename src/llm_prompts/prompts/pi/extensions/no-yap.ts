// Keeps the no-yap mode the user turns on with /skill:no-yap or "use no-yap", or off with "stop no-yap", across compaction by adding a hidden message with the state when it changes or after a compaction, so the system prompt stays cached.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { noYapState, noYapSwitch } from "./core/no-yap.js";
import { branchOf } from "./pi-context/branch.ts";

const ENTRY_TYPE = "no-yap";

export default function (pi: ExtensionAPI) {
	pi.on("input", (event) => {
		if (event.source === "extension") return;
		const on = noYapSwitch(event.text);
		if (on !== undefined) pi.appendEntry(ENTRY_TYPE, { on });
	});

	pi.on("before_agent_start", (_event, ctx) => {
		const branch = branchOf(ctx.sessionManager);
		const saved = branch.flatMap((entry) => (entry.type === "custom" && entry.customType === ENTRY_TYPE ? [entry.data as { on: boolean }] : [])).pop();
		if (!saved) return;
		const compaction = [...branch].reverse().find((entry) => entry.type === "compaction");
		const firstKept = compaction ? branch.findIndex((entry) => entry.id === compaction.firstKeptEntryId) : 0;
		const kept = compaction ? branch.slice(firstKept >= 0 ? firstKept : branch.indexOf(compaction)) : branch;
		const content = noYapState(saved.on);
		const sent = [...kept].reverse().find((entry) => entry.type === "custom_message" && entry.customType === ENTRY_TYPE);
		if (sent?.type !== "custom_message" || sent.content !== content) return { message: { customType: ENTRY_TYPE, content, display: false } };
	});
}
