// Queues a Herdr agent prompt that arrives while the user has a draft, so it does not join and submit the draft. A paste into a dialog while the main editor holds a draft can land in the main editor. On shutdown, unsent prompts go back into the editor and into a notice, which a fork or quit can still discard.
// Env: HERDR_ENV (1 when running inside Herdr)
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

export const PASTE_WINDOW_MS = 50;
const STATUS_KEY = "herdr-prompt-queue";
const PASTE = /^\x1b\[200~([\s\S]*)\x1b\[201~$/;
const ENTER = /^(?:\r|\x1b\[13(?:;1(?::1)?)?u)$/;

export default function (pi: ExtensionAPI) {
	let unsubscribe: (() => void) | undefined;
	let held: { text: string; timer: ReturnType<typeof setTimeout> } | undefined;
	let queued: string[] = [];

	const showStatus = (ctx: ExtensionContext) =>
		ctx.ui.setStatus(STATUS_KEY, queued.length > 0 ? `herdr prompt queued (${queued.length}), sent after your next submit` : undefined);
	const send = (ctx: ExtensionContext) => {
		for (const text of queued) pi.sendUserMessage(text, { deliverAs: "followUp" });
		queued = [];
		showStatus(ctx);
	};
	const release = (ctx: ExtensionContext) => {
		if (!held) return;
		clearTimeout(held.timer);
		ctx.ui.pasteToEditor(held.text);
		held = undefined;
	};

	pi.on("session_start", (_event, ctx) => {
		unsubscribe?.();
		unsubscribe = undefined;
		if (ctx.mode !== "tui" || process.env.HERDR_ENV !== "1") return;
		unsubscribe = ctx.ui.onTerminalInput((data) => {
			if (held) {
				if (!ENTER.test(data)) return void release(ctx);
				clearTimeout(held.timer);
				queued.push(held.text);
				held = undefined;
				if (ctx.isIdle()) showStatus(ctx);
				else send(ctx);
				return { consume: true };
			}
			const text = PASTE.exec(data)?.[1];
			if (text !== undefined && ctx.ui.getEditorText() !== "") {
				held = { text, timer: setTimeout(() => release(ctx), PASTE_WINDOW_MS) };
				return { consume: true };
			}
			if (queued.length > 0 && !ENTER.test(data))
				setImmediate(() => {
					if (unsubscribe && queued.length > 0 && ctx.isIdle() && ctx.ui.getEditorText() === "") send(ctx);
				});
		});
	});
	pi.on("agent_start", (_event, ctx) => {
		if (queued.length > 0) send(ctx);
	});
	pi.on("session_shutdown", (_event, ctx) => {
		unsubscribe?.();
		unsubscribe = undefined;
		release(ctx);
		if (queued.length === 0) return;
		ctx.ui.setEditorText([ctx.ui.getEditorText(), ...queued].filter(Boolean).join("\n"));
		ctx.ui.notify(`herdr-prompt-queue: unsent herdr prompt, put back in the editor:\n${queued.join("\n")}`, "warning");
		queued = [];
		showStatus(ctx);
	});
}
