import assert from "node:assert/strict";
import { test } from "node:test";
import { loadMod } from "./mod-helpers.ts";

async function load(complete: (request: any) => Promise<any> = async () => ({ isAnswered: true, text: "Use the index." })) {
	const mod = await loadMod("index.js");
	const registered: string[] = [];
	const requests: any[] = [];
	const $ = {
		tool: { register: async ({ name }: { name: string }) => registered.push(name) },
		command: { register: async () => {} },
		ui: { invalidate: () => {} },
		model: { complete: async (request: any) => (requests.push(request), complete(request)) },
	};
	await Promise.all(mod.fire("session.start", $, {}));
	const consult = async (evidence: string[]) => (await Promise.all(mod.fire("tool.call", $, { tool: "mcp__fai__consult", question: "Why is it slow?", evidence }, async () => ({ result: "unhandled" }))))[0];
	return { registered, requests, consult };
}

test("the consult tool is registered next to the other tools of the mod", async () => {
	const { registered } = await load();
	assert.ok(registered.includes("consult"));
});

test("evidence over the byte limit is rejected without calling the model", async () => {
	const { consult, requests } = await load();
	const result = await consult(["x".repeat(16_001)]);
	assert.match(result.result, /evidence is 16001 bytes, over the 16000 limit/);
	assert.equal(requests.length, 0);
});

test("the expert is asked with the question and evidence and its answer is returned", async () => {
	const { consult, requests } = await load();
	const result = await consult(["log line", "query"]);
	assert.equal(result.result, "Use the index.");
	assert.equal(requests[0].model, "opus");
	assert.match(requests[0].prompt, /Why is it slow\?[\s\S]*Evidence 1:\nlog line[\s\S]*Evidence 2:\nquery/);
});

test("an unanswered call reports the reason", async () => {
	const { consult } = await load(async () => ({ isAnswered: false, reason: "overloaded" }));
	assert.match((await consult(["a"])).result, /overloaded/);
});
