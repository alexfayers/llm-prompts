import assert from "node:assert/strict";
import { test } from "node:test";
import { loadMod } from "./mod-helpers.ts";

test("the asks command lists the pinned asks", async () => {
	const mod = await loadMod("status.js");
	const registered: string[] = [];
	const $ = { tool: { register: async () => {} }, command: { register: async ({ name }: { name: string }) => registered.push(name) }, ui: { invalidate: () => {} } };
	await Promise.all(mod.fire("session.start", $, {}));
	assert.deepEqual(registered, ["asks"]);
	const run = async () => (await Promise.all(mod.fire("command.run", $, { command: "asks", args: "" })))[0].text;
	assert.equal(await run(), "no pending asks");
	await Promise.all(mod.fire("tool.call", $, { action: "add", text: "ok to push?" }));
	assert.equal(await run(), "a1: ok to push?");
});
