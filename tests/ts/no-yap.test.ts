import assert from "node:assert/strict";
import { test } from "node:test";
import { loadExtension } from "./helpers.ts";

async function load() {
	const ext = await loadExtension("no-yap");
	const ctx = ext.makeCtx({ sessionManager: { getBranch: () => ext.pi.appended.map(([customType, data]) => ({ type: "custom", customType, data })) } as any });
	const prompt = async () => (await ext.fire("before_agent_start", { systemPrompt: "base" }, ctx))?.systemPrompt;
	return { ext, ctx, prompt };
}

test("the system prompt is unchanged until the user toggles no-yap", async () => {
	const { ext, ctx, prompt } = await load();
	await ext.fire("input", { text: "fix the bug", source: "interactive" }, ctx);
	assert.equal(await prompt(), undefined);
});

test("the no-yap skill command turns it on in every later turn, as the state is a session entry", async () => {
	const { ext, ctx, prompt } = await load();
	await ext.fire("input", { text: "/skill:no-yap", source: "interactive" }, ctx);
	assert.match(await prompt(), /^base\n\nNo-yap mode is on\. MUST apply the `no-yap` skill\./);
	assert.match(await prompt(), /No-yap mode is on/);
});

test("a plain-language request at the start of a message turns it on", async () => {
	for (const text of ["use no-yap", "Please turn on no-yap for this session", "enable no-yap"]) {
		const { ext, ctx, prompt } = await load();
		await ext.fire("input", { text, source: "interactive" }, ctx);
		assert.match(await prompt(), /No-yap mode is on/, text);
	}
});

test("quoted or negated mentions do not toggle it", async () => {
	for (const text of ["the docs say 'use no-yap'", "don't stop no-yap"]) {
		const { ext, ctx, prompt } = await load();
		await ext.fire("input", { text, source: "interactive" }, ctx);
		assert.equal(await prompt(), undefined, text);
	}
});

test("stop no-yap turns it off, overriding a rule that applies it", async () => {
	const { ext, ctx, prompt } = await load();
	await ext.fire("input", { text: "/skill:no-yap", source: "interactive" }, ctx);
	await ext.fire("input", { text: "Please stop no-yap now", source: "interactive" }, ctx);
	assert.match(await prompt(), /No-yap mode is off\. MUST NOT apply the `no-yap` skill, whatever a rule says\./);
});

test("extension messages do not toggle it", async () => {
	const { ext, ctx, prompt } = await load();
	await ext.fire("input", { text: "/skill:no-yap", source: "extension" }, ctx);
	assert.equal(await prompt(), undefined);
});
