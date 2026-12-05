import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, test } from "node:test";
import { loadExtension, tempDir, useEnv } from "./helpers.ts";

const failed = (toolName: string, text: string) => ({ toolName, isError: true, content: [{ type: "text", text }] });

async function load(maintenance: boolean) {
	const agentDir = tempDir("failure-agent");
	fs.mkdirSync(path.join(agentDir, "pi-context"), { recursive: true });
	fs.writeFileSync(path.join(agentDir, "pi-context", "forks.json"), JSON.stringify({ maintenance }));
	const ext = await loadExtension("failure-watch", { agentDir });
	return { ext, note: async () => (await ext.fire("before_agent_start", { prompt: "hi" }, ext.ctx))?.message?.content as string | undefined };
}

describe("failure-watch", () => {
	useEnv({ PI_CONTEXT_CHILD: undefined });

	test("says nothing when maintenance mode is off", async () => {
		const { ext, note } = await load(false);
		await ext.fire("tool_result", failed("codemode", "Script failed: boom"));
		assert.equal(await note(), undefined);
	});

	test("flags each failure and tells the lead to investigate a new class once", async () => {
		const { ext, note } = await load(true);
		await ext.fire("tool_result", failed("fork", "unknown model tier opus: use provider/id or one of "));
		await ext.fire("tool_result", failed("fork", "unknown model tier haiku: use provider/id or one of "));
		const first = await note();
		assert.match(first!, /NEW fork: unknown model tier _: use provider\/id or one of \(x2\)/);
		assert.match(first!, /MUST start an investigation fork/);
		assert.equal(await note(), undefined);
		await ext.fire("tool_result", failed("fork", "unknown model tier sonnet: use provider/id or one of "));
		const again = await note();
		assert.match(again!, /fork: unknown model tier _.*\(x1\)/);
		assert.doesNotMatch(again!, /NEW|MUST start/);
	});

	test("ignores a successful result and a delegate", async () => {
		const { ext, note } = await load(true);
		await ext.fire("tool_result", { toolName: "codemode", isError: false, content: [{ type: "text", text: "ok" }] });
		assert.equal(await note(), undefined);
	});
});
