import assert from "node:assert/strict";
import { test } from "node:test";
import { loadMod } from "./mod-helpers.ts";

const PORCELAIN = "## main...origin/main [ahead 2]\n M a.ts\n?? b.ts\n";
const ROOT = "/work/repo";

function fakeSession() {
	const registered: string[] = [];
	const run = async (_argv: string[], options?: { cwd?: string }) => (options?.cwd === ROOT ? { exitCode: 0, stdout: PORCELAIN, stderr: "" } : { exitCode: 128, stdout: "", stderr: "not a git repository" });
	const $ = { tool: { register: async () => {} }, command: { register: async ({ name }: { name: string }) => registered.push(name) }, ui: { invalidate: () => {} }, process: { run }, session: { root: async () => ROOT } };
	return { $, registered };
}

test("the asks command lists the pinned asks", async () => {
	const mod = await loadMod("index.js");
	const { $, registered } = fakeSession();
	await Promise.all(mod.fire("session.start", $, {}));
	assert.deepEqual(registered, ["asks", "state"]);
	const run = async () => (await Promise.all(mod.fire("command.run", $, { command: "asks", args: "" })))[0].text;
	assert.equal(await run(), "no pending asks");
	await Promise.all(mod.fire("tool.call", $, { action: "add", text: "ok to push?" }));
	assert.equal(await run(), "a1: ok to push?");
});

test("the state command shows git and the pinned asks without a model turn", async () => {
	const mod = await loadMod("index.js");
	const { $ } = fakeSession();
	const run = async () => (await Promise.all(mod.fire("command.run", $, { command: "state", args: "" })))[0].text;
	assert.equal(await run(), "git: main [ahead 2], 2 dirty\nwaiting on you: none");
	await Promise.all(mod.fire("tool.call", $, { action: "add", text: "ok to push?" }));
	assert.equal(await run(), "git: main [ahead 2], 2 dirty\nwaiting on you:\n  ask a1: ok to push?");
});
