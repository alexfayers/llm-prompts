import assert from "node:assert/strict";
import { afterEach, describe, mock, test } from "node:test";
import { loadExtension } from "./helpers.ts";

const REGISTRY = Symbol.for("pi-context.registry");
afterEach(() => {
	delete (globalThis as any)[REGISTRY];
	mock.timers.reset();
});

const HOUR = 60 * 60 * 1000;

async function decide({ idleHours = 0, idle = true } = {}) {
	mock.timers.enable({ apis: ["Date"], now: 0 });
	const ext = await loadExtension("cache-warming");
	const ctx = ext.makeCtx({ isIdle: () => idle });
	await ext.fire("session_start", {}, ctx);
	mock.timers.setTime(idleHours * HOUR);
	return ext.fire("cache_warming_decision", { action: "stop" }, ctx);
}

describe("cache warming", () => {
	test("keeps pi's decision mid-run, but stops when idle with no fork run live", async () => {
		assert.equal(await decide({ idle: false }), undefined);
		mock.timers.reset();
		assert.deepEqual(await decide(), { action: "stop" });
	});

	test("warms while a fork run is live, but not 2 hours after the last request", async () => {
		(globalThis as any)[REGISTRY] = { live: () => [{ name: "scan", state: "running" }] };
		assert.deepEqual(await decide(), { action: "warm" });
		mock.timers.reset();
		assert.deepEqual(await decide({ idleHours: 2 }), { action: "stop" });
	});
});
