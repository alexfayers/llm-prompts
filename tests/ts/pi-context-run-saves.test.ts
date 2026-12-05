import assert from "node:assert/strict";
import { test } from "node:test";
import { registerBackgroundHooks, Background } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";
import { Registry, type Run } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";

const run = (id: string): Run => ({ id, name: id, role: "reader", state: "running", task: "a long task", startedAt: 1 });

function boot() {
	const handlers: Record<string, (event: any, ctx: any) => any> = {};
	const appended: Record<string, any>[] = [];
	const pi = { on: (event: string, handler: any) => (handlers[event] = handler), sendMessage: () => undefined, appendEntry: (_type: string, data: any) => appended.push(data) };
	const registry = new Registry();
	registerBackgroundHooks(pi as any, new Background(pi as any, registry), registry);
	const session = (...records: Record<string, any>[]) => ({ hasUI: true, isIdle: () => true, sessionManager: { getEntries: () => records.map((data) => ({ type: "custom", customType: "pi-context-run", data })) } });
	return { handlers, appended, registry, session };
}

test("a later save holds only the changed fields and none where nothing changed", () => {
	const { handlers, appended, registry, session } = boot();
	handlers.session_start({ reason: "startup" }, session());
	registry.start(run("a"));
	registry.update("a", { state: "landing" });
	registry.update("a", { state: "landing" });
	assert.deepEqual(appended.map((data) => Object.keys(data).length > 2), [true, false]);
	assert.deepEqual(appended[1], { id: "a", state: "landing" });
});

test("restore merges partial records into the full one, and old full records still restore", () => {
	const { handlers, registry, session } = boot();
	handlers.session_start({ reason: "startup" }, session({ ...run("a"), state: "done", files: "f" }, { id: "a", unread: true }, { ...run("b"), unread: true }));
	assert.equal(registry.get("a")?.unread, true);
	assert.equal(registry.get("a")?.task, "a long task");
	assert.equal(registry.get("b")?.unread, true);
});

test("a cleared field survives the JSON round trip of the session file", () => {
	const { handlers, appended, registry, session } = boot();
	handlers.session_start({ reason: "startup" }, session());
	registry.start({ ...run("a"), unread: "digest" });
	registry.update("a", { unread: undefined });
	const stored = JSON.parse(JSON.stringify(appended));
	handlers.session_start({ reason: "startup" }, session(...stored));
	assert.equal(registry.get("a")?.unread, undefined);
});
