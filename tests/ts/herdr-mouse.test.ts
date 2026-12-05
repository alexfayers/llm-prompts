import assert from "node:assert/strict";
import { test } from "node:test";
import { loadExtension, useEnv } from "./helpers.ts";

const ALL_MOTION = "\x1b[?1000h\x1b[?1002h\x1b[?1003h\x1b[?1004h\x1b[?1006h";

useEnv({ HERDR_ENV: "1" });

async function start(written: string[] = [], terminal = { write: (data: string) => void written.push(data) }) {
	const ext = await loadExtension("herdr-mouse");
	const ctx = ext.makeCtx({ ui: { ...ext.ctx.ui, setWidget: (_key: string, content: unknown) => void (typeof content === "function" && content({ terminal }, {})) } } as never);
	await ext.fire("session_start", { reason: "startup" }, ctx);
	return { written, terminal };
}

test("under Herdr, pi's all-motion mouse tracking becomes button motion", async () => {
	const { written, terminal } = await start();
	assert.deepEqual(written, ["\x1b[?1003l"]);
	terminal.write(`\x1b[?1049h${ALL_MOTION}\x1b[2J`);
	assert.equal(written.at(-1), "\x1b[?1049h\x1b[?1000h\x1b[?1002h\x1b[?1004h\x1b[?1006h\x1b[2J");
});

test("after a reload on the same terminal, pi's all-motion tracking stays off", async () => {
	const { written, terminal } = await start();
	await start(written, terminal);
	assert.deepEqual(written, ["\x1b[?1003l"]);
	terminal.write(ALL_MOTION);
	assert.equal(written.at(-1), "\x1b[?1000h\x1b[?1002h\x1b[?1004h\x1b[?1006h");
});
