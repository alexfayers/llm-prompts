import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { Registry, registryOf, type Run } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";

const run = (id: string, patch: Partial<Run> = {}): Run => ({ id, name: id, role: "reader", state: "running", task: "t", startedAt: 1, ...patch });

describe("Registry", () => {
	test("tracks runs, lists the live ones and tells listeners about each change", () => {
		const registry = new Registry();
		const seen: string[] = [];
		const off = registry.onChange((changed) => seen.push(`${changed.id}:${changed.state}`));
		registry.start(run("a"));
		registry.start(run("b"));
		registry.update("a", { state: "landing" });
		registry.update("a", { state: "done", endedAt: 2 });
		assert.deepEqual(registry.live().map((r) => r.id), ["b"]);
		assert.deepEqual(registry.all().map((r) => [r.id, r.state]), [["a", "done"], ["b", "running"]]);
		off();
		registry.update("b", { state: "failed" });
		assert.deepEqual(seen, ["a:running", "b:running", "a:landing", "a:done"]);
		assert.equal(registry.update("nope", { state: "done" }), undefined);
	});

	test("unarchive leaves an archived run behind a kept run of the same name", () => {
		const registry = new Registry();
		registry.restore([run("old", { name: "w", state: "done" }), run("new", { name: "w", state: "done" })], (r) => r.id === "new");
		registry.unarchive("w");
		assert.deepEqual(registry.all().map((r) => r.id), ["new"]);
	});

	test("restores saved records: the last record per run wins and a run that was running or landing is lost", () => {
		const restored = new Registry();
		const lost = restored.restore([run("a"), run("b"), run("a", { state: "done" }), run("c", { state: "landing" }), run("d", { state: "blocked" })]);
		assert.deepEqual(lost.map((r) => r.id), ["b", "c"]);
		assert.deepEqual(restored.all().map((r) => [r.id, r.state]), [["a", "done"], ["b", "lost"], ["c", "lost"], ["d", "blocked"]]);
		assert.deepEqual(restored.live(), []);
	});

	test("registryOf gives every caller the same registry", () => {
		assert.equal(registryOf(), registryOf());
	});

	test("registryOf keeps the runs of a registry an older class left behind and gives it the current methods", () => {
		const holder = globalThis as { [key: symbol]: unknown };
		const key = Symbol.for("pi-context.registry");
		const current = holder[key];
		class OldRegistry {
			readonly version = 1;
			readonly runs = new Map([["a", run("a")]]);
			readonly listeners = new Set();
		}
		const old = new OldRegistry();
		holder[key] = old;
		try {
			const registry = registryOf();
			assert.equal<object>(registry, old);
			assert.ok(registry instanceof Registry);
			assert.equal(registryOf(), registry);
			assert.deepEqual(registry.all().map((r) => r.id), ["a"]);
			registry.unarchive("b");
		} finally {
			holder[key] = current;
		}
	});
});
