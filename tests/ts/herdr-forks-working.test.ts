import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { beforeEach, test } from "node:test";
import { loadExtension } from "./helpers.ts";
import { registryOf } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";

const agentDir = fs.mkdtempSync(path.join(os.tmpdir(), "herdr-forks-"));
const reports: string[] = [];
(globalThis as { herdrReports?: string[] }).herdrReports = reports;
fs.mkdirSync(path.join(agentDir, "extensions"));
fs.writeFileSync(
	path.join(agentDir, "extensions", "herdr-agent-state.ts"),
	`// HERDR_INTEGRATION_VERSION=9
export default function (pi) {
	let active = false;
	const report = () => globalThis.herdrReports.push(active ? "working" : "idle");
	pi.on("session_start", (_event, ctx) => { active = ctx.isIdle() === false; report(); });
	pi.on("agent_start", () => { active = true; report(); });
	pi.on("agent_settled", (_event, ctx) => { if (ctx.isIdle() !== true) return; active = false; report(); });
}
`,
);

const registry = registryOf();
const fork = (id: string) => registry.start({ id, name: id, role: "reader", state: "running", task: "t", startedAt: 1 });
const end = (id: string) => registry.update(id, { state: "done" });

let shutdown: (() => Promise<unknown>) | undefined;

async function load(extensions = ["-extensions/herdr-agent-state.ts"], dir = agentDir) {
	let idle = true;
	let started = false;
	const getSettings = () => {
		if (!started) throw new Error("Extension runtime not initialized");
		return { extensions };
	};
	const ext = await loadExtension("herdr-forks-working", { agentDir: dir, pi: { getSettings } as any });
	started = true;
	const ctx = ext.makeCtx({ isIdle: () => idle } as any);
	await ext.fire("session_start", {}, ctx);
	shutdown = () => ext.fire("session_shutdown", {}, ctx);
	return {
		run: async () => ((idle = false), await ext.fire("agent_start", {}, ctx)),
		settle: async () => ((idle = true), await ext.fire("agent_settled", {}, ctx)),
		ctx,
	};
}

beforeEach(async () => {
	await shutdown?.();
	registry.restore([]);
	reports.length = 0;
});

test("forks that run while main is idle show working until the last one ends", async () => {
	await load();
	fork("a");
	fork("b");
	end("a");
	end("b");
	assert.deepEqual(reports, ["idle", "working", "idle"]);
});

test("main settling while a fork runs keeps working, and the fork's end shows idle", async () => {
	const main = await load();
	await main.run();
	fork("a");
	await main.settle();
	end("a");
	assert.deepEqual(reports, ["idle", "working", "idle"]);
});

test("a fork that ends while main runs leaves idle to main's own settle", async () => {
	const main = await load();
	fork("a");
	await main.run();
	end("a");
	await main.settle();
	assert.deepEqual(reports, ["idle", "working", "working", "idle"]);
});

test("the wrapped integration stays silent while pi still loads it itself", async () => {
	await load([]);
	fork("a");
	assert.deepEqual(reports, []);
});

test("a fork after earlier forks were lost without notice shows working", async () => {
	const main = await load();
	await main.run();
	fork("a");
	registry.restore([]);
	await main.settle();
	fork("b");
	end("b");
	assert.deepEqual(reports, ["idle", "working", "idle", "working", "idle"]);
});

test("forks lost at session start after a reload are rechecked, so the pane shows idle", async () => {
	fork("a");
	await load();
	registry.restore([]);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.deepEqual(reports, ["working", "idle"]);
});

test("a missing Herdr integration leaves the extension inert", async () => {
	const { ctx } = await load(undefined, fs.mkdtempSync(path.join(os.tmpdir(), "herdr-none-")));
	fork("a");
	assert.deepEqual(reports, []);
	assert.deepEqual(ctx.notices, []);
});

test("an untested Herdr integration version warns once at session start", async () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), "herdr-v10-"));
	fs.mkdirSync(path.join(dir, "extensions"));
	fs.writeFileSync(path.join(dir, "extensions", "herdr-agent-state.ts"), "// HERDR_INTEGRATION_VERSION=10\nexport default function () {}\n");
	const { ctx } = await load(undefined, dir);
	assert.equal(ctx.notices.length, 1);
	assert.match(ctx.notices[0][0], /found v10/);
});
