import assert from "node:assert/strict";
import { test } from "node:test";
import fs from "node:fs";
import path from "node:path";
import { tempDir } from "./helpers.ts";
import { afkActive, registerAfkState, writeAfkState } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/afk-state.ts";
import { maxLive, maxWork } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/fork.ts";

const setup = (limits = '{"maxLive":4,"maxWork":3,"afkFactor":2}') => {
	const dir = tempDir("afk");
	fs.mkdirSync(path.join(dir, "pi-context", "afk"), { recursive: true });
	fs.writeFileSync(path.join(dir, "pi-context", "forks.json"), limits);
	return { dir, file: (name: string) => path.join(dir, "pi-context", "afk", name) };
};

test("a session's AFK state file raises the fork limit by afkFactor, not the work limit, until it is cleared", () => {
	const { dir } = setup();
	assert.equal(maxLive(dir), 4);
	writeAfkState(dir, "s1", true);
	assert.equal(afkActive(dir), true);
	assert.equal(maxLive(dir), 8);
	assert.equal(maxWork(dir), 3);
	writeAfkState(dir, "s1", false);
	assert.equal(maxLive(dir), 4);
});

test("afkFactor below 1 lowers the fork limit, to at least 1", () => {
	const { dir } = setup('{"maxLive":5,"afkFactor":0.5}');
	writeAfkState(dir, "s1", true);
	assert.equal(maxLive(dir), 2);
	fs.writeFileSync(path.join(dir, "pi-context", "forks.json"), '{"maxLive":1,"afkFactor":0.1}');
	assert.equal(maxLive(dir), 1);
});

test("without afkFactor in forks.json the fork limit stays", () => {
	const { dir } = setup('{"maxLive":4}');
	writeAfkState(dir, "s1", true);
	assert.equal(maxLive(dir), 4);
});

test("a pid whose start time differs is not AFK", { skip: !fs.existsSync("/proc/self/stat") }, () => {
	const { dir, file } = setup();
	writeAfkState(dir, "s", true);
	const [pid, start] = fs.readFileSync(file("s.pid"), "utf8").split(" ");
	fs.writeFileSync(file("s.pid"), `${pid} ${Number(start) + 1}`);
	assert.equal(afkActive(dir), false);
});

test("registerAfkState writes the file at turn end, keeps the answer, and removes the file at shutdown", () => {
	const { dir, file } = setup();
	const handlers = new Map<string, (event: unknown, ctx: unknown) => void>();
	const ctx = { sessionManager: { getSessionId: () => "s1" } };
	let on = false;
	const afk = registerAfkState({ on: (name: string, handler: any) => handlers.set(name, handler) } as any, dir, () => on);
	handlers.get("session_start")!({}, ctx);
	assert.equal(afk(), false);
	assert.equal(fs.existsSync(file("s1.pid")), false);
	on = true;
	handlers.get("turn_end")!({}, ctx);
	assert.equal(afk(), true);
	assert.equal(fs.existsSync(file("s1.pid")), true);
	on = false;
	handlers.get("turn_end")!({}, ctx);
	assert.equal(fs.existsSync(file("s1.pid")), false);
	on = true;
	handlers.get("turn_end")!({}, ctx);
	handlers.get("session_shutdown")!({}, ctx);
	assert.equal(afk(), false);
	assert.equal(fs.existsSync(file("s1.pid")), false);
});
