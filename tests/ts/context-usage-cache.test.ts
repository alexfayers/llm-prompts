import assert from "node:assert/strict";
import { test } from "node:test";
import { loadExtension } from "./helpers.ts";

function fakeSession() {
	const state = { sessionId: "s1", leafId: "e1", count: 1, calls: 0, routedWindow: 500 };
	const response = { type: "message", message: { role: "assistant", provider: "q", model: "physical", stopReason: "stop" } };
	const sessionManager = { getSessionId: () => state.sessionId, getLeafId: () => state.leafId, getEntryCount: () => state.count, getBranch: () => [response] };
	const modelRegistry = { find: (provider: string, id: string) => (provider === "q" && id === "physical" ? { contextWindow: state.routedWindow } : undefined) };
	const ctx = {
		sessionManager,
		modelRegistry,
		model: { provider: "p", id: "m", contextWindow: 1000 },
		getContextUsage: () => ({ tokens: ++state.calls, contextWindow: 1000, percent: null }),
	};
	return { state, ctx };
}

async function load() {
	const { state, ctx } = fakeSession();
	const ext = await loadExtension("context-usage-cache", { ctx: ctx as any });
	return { state, ext };
}

test("repeated reads on an unchanged session compute the usage once", async () => {
	const { state, ext } = await load();
	await ext.fire("message_update");
	ext.ctx.getContextUsage();
	ext.ctx.getContextUsage();
	assert.equal(state.calls, 1);
});

test("a ctx from another event reuses the cached usage", async () => {
	const { state, ext } = await load();
	const second = { ...ext.ctx, getContextUsage: () => ({ tokens: ++state.calls, contextWindow: 1000, percent: null }) };
	await ext.fire("turn_start");
	ext.ctx.getContextUsage();
	await ext.fire("agent_end", {}, second as any);
	assert.equal(second.getContextUsage().tokens, 1);
});

test("a new entry, leaf, session, model or routed context window recomputes the usage", async () => {
	const { state, ext } = await load();
	await ext.fire("message_end");
	ext.ctx.getContextUsage();
	const changes = [() => state.count++, () => (state.leafId = "e0"), () => (state.sessionId = "s2"), () => ((ext.ctx as any).model = { provider: "p", id: "other", contextWindow: 2000 }), () => (state.routedWindow = 800)];
	for (const [index, change] of changes.entries()) {
		change();
		assert.equal(ext.ctx.getContextUsage()?.tokens, index + 2);
	}
});

test("the session name is read once per entry count", async () => {
	const { state, ctx } = fakeSession();
	let reads = 0;
	(ctx.sessionManager as any).getSessionName = () => `n${++reads}`;
	const ext = await loadExtension("context-usage-cache", { ctx: ctx as any });
	await ext.fire("message_end");
	await ext.fire("turn_start", {}, { ...ext.ctx } as any);
	const manager = ext.ctx.sessionManager as any;
	assert.equal(manager.getSessionName(), manager.getSessionName());
	assert.equal(reads, 1);
	state.count++;
	assert.equal(manager.getSessionName(), "n2");
});
