import assert from "node:assert/strict";
import { test } from "node:test";
import { loadExtension, useEnv } from "./helpers.ts";

const PI_MOUSE_ON = "\x1b[?1000h\x1b[?1002h\x1b[?1003h\x1b[?1004h\x1b[?1006h";
const TRACKING_MODES: Record<string, string> = { "1000": "normal", "1002": "button", "1003": "any" };

useEnv({ HERDR_ENV: "1" });

// As in xterm and Ghostty: each tracking mode set replaces the last, and resetting any of them stops tracking.
function mouseTracking(written: string[]) {
	let tracking = "none";
	for (const [, mode, action] of written.join("").matchAll(/\x1b\[\?(\d+)([hl])/g)) {
		if (mode in TRACKING_MODES) tracking = action === "h" ? TRACKING_MODES[mode] : "none";
	}
	return tracking;
}

async function start(written: string[] = [], terminal = { write: (data: string) => void written.push(data) }, mode = "fullscreen") {
	const ext = await loadExtension("herdr-mouse");
	const ctx = ext.makeCtx({ ui: { ...ext.ctx.ui, setWidget: (_key: string, content: unknown) => void (typeof content === "function" && content({ terminal, mode }, {})) } } as never);
	await ext.fire("session_start", { reason: "startup" }, ctx);
	return { written, terminal };
}

test("under Herdr, pi's mouse tracking becomes button motion after startup", async () => {
	const written = [PI_MOUSE_ON];
	await start(written);
	assert.equal(mouseTracking(written), "button");
});

test("a regular-mode start turns on no mouse tracking", async () => {
	const { written } = await start([], undefined, "regular");
	assert.equal(mouseTracking(written), "none");
});

test("pi's later all-motion writes keep button motion", async () => {
	const { written, terminal } = await start();
	terminal.write(`\x1b[?1049h${PI_MOUSE_ON}\x1b[2J`);
	assert.equal(mouseTracking(written), "button");
	assert.equal(written.at(-1), "\x1b[?1049h\x1b[?1000h\x1b[?1002h\x1b[?1004h\x1b[?1006h\x1b[2J");
});

test("after a reload on the same terminal, mouse tracking stays button motion", async () => {
	const written = [PI_MOUSE_ON];
	const { terminal } = await start(written);
	await start(written, terminal);
	assert.equal(mouseTracking(written), "button");
});
