// Queues a Herdr agent prompt that arrives while the user has a draft, so it does not join and submit the draft. On shutdown, unsent prompts go back into the editor and into a notice, which a fork or quit can still discard.
// Env: HERDR_ENV (1 when running inside Herdr)
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export const PASTE_WINDOW_MS = 50;
const STATUS_KEY = "herdr-prompt-queue";
const PASTE = /^\x1b\[200~([\s\S]*)\x1b\[201~$/;
const ENTER = /^(?:\r|\x1b\[13(?:;1(?::1)?)?u)$/;

export default function (pi: ExtensionAPI) {
	let unsubscribe: (() => void) | undefined;
	let held: { text: string; draft: string; at: number } | undefined;
	let queued: string[] = [];
	let compacting = false;

	const showStatus = (ctx: ExtensionContext) =>
		ctx.ui.setStatus(STATUS_KEY, queued.length > 0 ? `herdr prompt queued (${queued.length}), sent after your next submit` : undefined);
	const send = (ctx: ExtensionContext) => {
		for (const text of queued) pi.sendUserMessage(text, { deliverAs: "followUp" });
		queued = [];
		showStatus(ctx);
	};
	const sendWhenRunning = (ctx: ExtensionContext) => {
		if (queued.length > 0 && !compacting && !ctx.isIdle()) send(ctx);
	};

	pi.on("session_start", (_event, ctx) => {
		unsubscribe?.();
		unsubscribe = undefined;
		if (ctx.mode !== "tui" || process.env.HERDR_ENV !== "1") return;
		unsubscribe = ctx.ui.onTerminalInput((data) => {
			const paste = held;
			held = undefined;
			if (paste && ENTER.test(data) && Date.now() - paste.at <= PASTE_WINDOW_MS) {
				const now = ctx.ui.getEditorText();
				if (now !== paste.draft) {
					// shortcut: the restore puts the cursor at the end and expands [paste #N] markers inline, upgrade when pi exposes cursor and paste-marker APIs to extensions.
					ctx.ui.setEditorText(paste.draft);
					queued.push(paste.text);
					showStatus(ctx);
					sendWhenRunning(ctx);
					return { consume: true };
				}
			}
			const text = PASTE.exec(data)?.[1];
			const draft = ctx.ui.getEditorText();
			if (text !== undefined && draft !== "") held = { text, draft, at: Date.now() };
			else if (queued.length > 0 && !ENTER.test(data))
				setImmediate(() => {
					if (unsubscribe && queued.length > 0 && !compacting && ctx.isIdle() && ctx.ui.getEditorText() === "") send(ctx);
				});
		});
	});
	pi.on("agent_start", (_event, ctx) => {
		if (queued.length > 0 && !compacting) send(ctx);
	});
	pi.on("session_before_compact", () => {
		compacting = true;
	});
	const compacted = (_event: unknown, ctx: ExtensionContext) => {
		compacting = false;
		setImmediate(() => unsubscribe && sendWhenRunning(ctx));
	};
	pi.on("session_compact", compacted);
	pi.on("session_compact_failed", compacted);
	pi.on("session_shutdown", (_event, ctx) => {
		unsubscribe?.();
		unsubscribe = undefined;
		held = undefined;
		if (queued.length === 0) return;
		ctx.ui.setEditorText([ctx.ui.getEditorText(), ...queued].filter(Boolean).join("\n"));
		ctx.ui.notify(`herdr-prompt-queue: unsent herdr prompt, put back in the editor:\n${queued.join("\n")}`, "warning");
		queued = [];
		showStatus(ctx);
	});
}
