import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { loadExtension } from "./helpers.ts";

const GIT = "## main...origin/main [ahead 2, behind 1]\n M a.ts\n?? b.ts\n";

async function load({ git = { stdout: GIT, code: 0 }, asks = [] as string[] } = {}) {
	const ext = await loadExtension("status-shortcuts", { pi: { exec: async () => ({ stderr: "", killed: false, truncated: false, ...git }) } });
	const entries = asks.map((text, index) => ({ type: "custom", customType: "pending-asks", data: { action: "add", id: `a${index + 1}`, text } }));
	const ctx = ext.makeCtx({ sessionManager: { getBranch: () => entries } as any });
	return { ext, ctx, shown: () => ctx.notices.at(-1)![0] };
}

describe("status shortcuts", () => {
	test("status shows git and asks without a model call", async () => {
		const { ext, ctx, shown } = await load({ asks: ["ok to push?"] });
		await ext.fire("input", { text: "status", source: "interactive" }, ctx);
		assert.match(shown(), /main.*ahead 2.*behind 1.*2 dirty/s);
		assert.match(shown(), /1 pending ask/);
		assert.deepEqual(ext.pi.sent, []);
	});

	test("status lists the live fork runs with their states", async () => {
		const { ext, ctx, shown } = await load();
		await ext.fire("input", { text: "status", source: "interactive" }, ctx);
		assert.doesNotMatch(shown(), /forks/);
		const registry = Symbol.for("pi-context.registry");
		(globalThis as any)[registry] = { live: () => [{ name: "scan", state: "running" }, { name: "fix", state: "landing" }] };
		await ext.fire("input", { text: "status", source: "interactive" }, ctx);
		delete (globalThis as any)[registry];
		assert.match(shown(), /forks: scan running, fix landing$/);
		assert.deepEqual(ext.pi.sent, []);
	});

	test("the bare word status or asks is answered without starting a turn", async () => {
		const { ext, ctx, shown } = await load({ asks: ["ok to push?"] });
		assert.deepEqual(await ext.fire("input", { text: "Status?", source: "interactive" }, ctx), { action: "handled" });
		assert.match(shown(), /git: main/);
		assert.deepEqual(await ext.fire("input", { text: "asks", source: "interactive" }, ctx), { action: "handled" });
		assert.match(shown(), /a1: ok to push\?/);
		assert.equal(await ext.fire("input", { text: "board", source: "interactive" }, ctx), undefined);
		assert.deepEqual(ext.pi.sent, []);
	});
});
