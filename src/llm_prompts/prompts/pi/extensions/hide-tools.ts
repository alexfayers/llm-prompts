// Hides the task board, process and ask tools in non-interactive sessions. Turns back on core file tools a resumed main session lost.
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const HEADLESS_HIDDEN = ["tower_do", "tower_do_status", "tower_do_talk", "tower_do_patch", "process", "asks", "ask_user"];
const ENTRY_TYPE = "hide-tools";
const CORE = ["read", "bash", "edit", "write"];

export default function (pi: ExtensionAPI) {
	pi.on("session_start", (_event, ctx) => {
		const registered = new Set(pi.getAllTools().map((tool) => tool.name));
		const lost = process.env.PI_CONTEXT_CHILD ? [] : CORE.filter((name) => registered.has(name) && !pi.getActiveTools().includes(name));
		const active = [...pi.getActiveTools(), ...lost];
		const saved = ctx.sessionManager
			.getBranch()
			.flatMap((entry) => (entry.type === "custom" && entry.customType === ENTRY_TYPE ? [entry.data as { hidden: string[] }] : []))
			.pop();
		const extra = saved?.hidden ?? (ctx.mode === "tui" ? [] : HEADLESS_HIDDEN.filter((name) => active.includes(name)));
		if (!saved) pi.appendEntry(ENTRY_TYPE, { hidden: extra });
		pi.setActiveTools(active.filter((name) => !extra.includes(name)));
	});
}
