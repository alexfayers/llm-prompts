import assert from "node:assert/strict";
import { test } from "node:test";
import { loadExtension } from "./helpers.ts";

async function load() {
	const ext = await loadExtension("no-yap");
	const sent: object[] = [];
	const branch = () => [...ext.pi.appended.map(([customType, data]) => ({ type: "custom", customType, data })), ...sent];
	const ctx = ext.makeCtx({ sessionManager: { getBranch: branch } as any });
	const turn = async () => {
		const result = await ext.fire("before_agent_start", { systemPrompt: "base" }, ctx);
		if (result?.message) sent.push({ type: "custom_message", ...result.message });
		return result;
	};
	const state = async () => (await turn())?.message?.content;
	return { ext, ctx, turn, state };
}

test("the session is unchanged until the user toggles no-yap", async () => {
	const { ext, ctx, turn } = await load();
	await ext.fire("input", { text: "fix the bug", source: "interactive" }, ctx);
	assert.equal(await turn(), undefined);
});

test("turning no-yap on leaves the system prompt unchanged and adds the state once", async () => {
	const { ext, ctx, turn } = await load();
	await ext.fire("input", { text: "/skill:no-yap", source: "interactive" }, ctx);
	assert.deepEqual(await turn(), { message: { customType: "no-yap", content: "No-yap mode is on. MUST apply the `no-yap` skill.", display: false } });
	assert.equal(await turn(), undefined);
});

test("a plain-language request at the start of a message turns it on", async () => {
	for (const text of ["use no-yap", "Please turn on no-yap for this session", "enable no-yap"]) {
		const { ext, ctx, state } = await load();
		await ext.fire("input", { text, source: "interactive" }, ctx);
		assert.match(await state(), /No-yap mode is on/, text);
	}
});

test("quoted or negated mentions do not toggle it", async () => {
	for (const text of ["the docs say 'use no-yap'", "don't stop no-yap"]) {
		const { ext, ctx, turn } = await load();
		await ext.fire("input", { text, source: "interactive" }, ctx);
		assert.equal(await turn(), undefined, text);
	}
});

test("stop no-yap turns it off, overriding a rule that applies it", async () => {
	const { ext, ctx, state } = await load();
	await ext.fire("input", { text: "/skill:no-yap", source: "interactive" }, ctx);
	await state();
	await ext.fire("input", { text: "Please stop no-yap now", source: "interactive" }, ctx);
	assert.match(await state(), /No-yap mode is off\. MUST NOT apply the `no-yap` skill, whatever a rule says\./);
});

test("extension messages do not toggle it", async () => {
	const { ext, ctx, turn } = await load();
	await ext.fire("input", { text: "/skill:no-yap", source: "extension" }, ctx);
	assert.equal(await turn(), undefined);
});
