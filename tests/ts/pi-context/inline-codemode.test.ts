import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { loadExtension, useEnv } from "../helpers.ts";
import { forwardCall } from "../../../src/llm_prompts/prompts/pi/extensions/pi-context/roles.ts";

describe("inline-work guard in codemode", () => {
	useEnv({ PI_CONTEXT_CHILD: undefined });

	test("checks a codemode script's own calls, not the codemode call, and does not count a delegate's forwarded call", async () => {
		const ext = await loadExtension("pi-context/index", { pi: { getSettings: () => ({}) }, ctx: { cwd: "/repo" } });
		const blocked = async (toolName: string, input: Record<string, unknown> = {}, extra: object = {}) => Boolean(((await ext.fire("tool_call", { toolName, input, ...extra })) as { block?: boolean } | undefined)?.block);
		const nested = (toolName: string, n: number, input: Record<string, unknown> = {}) => blocked(toolName, input, { toolCallId: `cm1/${n}`, parentToolCallId: "cm1" });
		for (let n = 0; n < 3; n++) assert.equal(await blocked("bash", { command: "ls" }), false);
		assert.equal(await blocked("codemode", { code: "" }, { toolCallId: "cm1" }), false);
		assert.equal(await nested("mcp__memory__search_nodes", 1), false);
		assert.equal(await nested("bash", 2, { command: "ls" }), true);
		assert.equal(await nested("fork", 3), false);
		for (let n = 4; n < 7; n++) assert.equal(await nested("bash", n, { command: "ls" }), false);
		assert.equal(await forwardCall("cm1", "mcp__semble__search", { q: 1 }, () => nested("mcp__semble__search", 7, { q: 1 })), false);
		assert.equal(await nested("mcp__semble__search", 8), true);
		await ext.fire("tool_result", { toolName: "codemode", toolCallId: "cm1", content: [], isError: false });
		assert.equal(await blocked("mcp__semble__search", {}, { parentToolCallId: "cm1" }), false);
		assert.equal(await blocked("bash", { command: "ls" }), true);
	});
});
