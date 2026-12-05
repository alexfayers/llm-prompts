import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, test } from "node:test";
import { loadExtension, tempDir, useEnv } from "./helpers.ts";

const GIT = "## main...origin/main [ahead 2, behind 1]\n M a.ts\n?? b.ts\n";

async function load({ git = { stdout: GIT, code: 0 }, asks = [] as string[] } = {}) {
	const agentDir = tempDir("status-agent");
	fs.mkdirSync(path.join(agentDir, "pi-context"));
	fs.writeFileSync(path.join(agentDir, "pi-context", "forks.json"), JSON.stringify({ maxWork: 2 }));
	const ext = await loadExtension("status-shortcuts", { agentDir, pi: { exec: async () => ({ stderr: "", killed: false, truncated: false, ...git }) } });
	const work = await loadExtension("work", { agentDir });
	const entries = asks.map((text, index) => ({ type: "custom", customType: "pending-asks", data: { action: "add", id: `a${index + 1}`, text } }));
	const ctx = ext.makeCtx({ cwd: tempDir("status-repo"), sessionManager: { getBranch: () => entries, getSessionId: () => "s1" } as any });
	const track = (params: object) => work.callTool("work", params, ctx);
	return { ext, ctx, track, shown: () => ctx.notices.at(-1)![0] };
}

const withForks = async (forks: object[], run: () => Promise<unknown>) => {
	const registry = Symbol.for("pi-context.registry");
	(globalThis as any)[registry] = { live: () => forks, all: () => forks };
	try {
		await run();
	} finally {
		delete (globalThis as any)[registry];
	}
};

describe("status shortcuts", () => {
	useEnv({ PI_CONTEXT_CHILD: undefined });

	test("status shows git, the work count, and the doing, queued and waiting asks, with only the asks that wait on the user beside the pinned asks", async () => {
		const { ext, ctx, track, shown } = await load({ asks: ["ok to push?"] });
		await track({ action: "add", key: "a", text: "fix a" });
		await track({ action: "add", key: "d", text: "pick d" });
		await track({ action: "wait", key: "d" });
		await track({ action: "add", key: "e", text: "ship e" });
		await track({ action: "wait", key: "e", on: "pr" });
		await track({ action: "add", key: "b", text: "fix b" });
		await track({ action: "add", key: "c", text: "fix c" });
		await ext.fire("input", { text: "status", source: "interactive" }, ctx);
		assert.equal(shown(), "git: main [ahead 2, behind 1], 2 dirty\nwork 2/2\ndoing:\n  a: fix a\n  b: fix b\nqueued:\n  c: fix c\nwaiting on you:\n  d: pick d\n  ask a1: ok to push?\nwaiting on CI, review or merge:\n  e: ship e");
		assert.deepEqual(ext.pi.sent, []);
	});

	test("status lists each live fork under the ask it is named after, else under the ask its task names, else on its own", async () => {
		const { ext, ctx, track, shown } = await load();
		await track({ action: "add", key: "fix-x", text: "fix x" });
		await track({ action: "add", key: "scan", text: "scan" });
		const forks = [
			{ name: "scan", state: "running", task: "fix-x too" },
			{ name: "helper", state: "landing", task: "help with fix-x." },
			{ name: "other", state: "running", task: "fix-x-2 only" },
		];
		await withForks(forks, () => ext.fire("input", { text: "status", source: "interactive" }, ctx));
		assert.match(shown(), /doing:\n  fix-x: fix x \(forks: helper landing\)\n  scan: scan \(forks: scan running\)\n  fork other running\n/);
		assert.deepEqual(ext.pi.sent, []);
	});

	test("with no asks, status says none in each group", async () => {
		const { ext, ctx, shown } = await load();
		await ext.fire("input", { text: "status", source: "interactive" }, ctx);
		assert.match(shown(), /work 0\/2\ndoing: none\nqueued: none\nwaiting on you: none$/);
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
