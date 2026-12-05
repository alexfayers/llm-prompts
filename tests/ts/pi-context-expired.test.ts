import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { after, afterEach, test } from "node:test";
import { tempDir, useEnv } from "./helpers.ts";
import { registryOf } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";
import { Background } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";
import { registerFork } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/fork.ts";

const STUB = path.join(import.meta.dirname, "fixtures/fork-stub.mjs");
const agentDir = fs.realpathSync(tempDir("pi-context-expired"));
after(() => fs.rmSync(agentDir, { recursive: true }));
useEnv({ PI_CODING_AGENT_DIR: agentDir, PI_CONTEXT_CHILD: undefined, PI_CONTEXT_SLOTS_DIR: undefined, PI_CACHE_RETENTION: undefined });
const forksFile = path.join(agentDir, "pi-context", "forks.json");
afterEach(() => fs.rmSync(forksFile, { force: true }));

const message = (id: string, role: string, content: unknown, timestamp?: string) => ({ type: "message", id, timestamp, message: { role, content } });
const hour = 60 * 60_000;

for (const [title, leadAge, mode, note, reload] of [["re-seeds from the lead", 0, "warm", "re-seeded from the lead", false], ["starts cold when the lead's cache expired too", 2 * hour, "cold", "started cold on a summary", false], ["after a reload, using its original queue time", 0, "warm", "re-seeded from the lead", true]] as const) {
	test(`a queued warm fork whose cache expired ${title}, and says so in its result line`, async () => {
		fs.mkdirSync(path.dirname(forksFile), { recursive: true });
		fs.writeFileSync(forksFile, JSON.stringify({ maxLive: 1 }));
		const modes = path.join(agentDir, `${mode}${reload}.log`);
		const gate = path.join(agentDir, `gate-${mode}${reload}`);
		process.env.STUB_MODES = modes;
		const sent: any[][] = [];
		const handlers: Record<string, (...args: any[]) => unknown> = {};
		const tools: Record<string, any> = {};
		const pi = { on: (event: string, handler: (...args: any[]) => unknown) => (handlers[event] = handler), registerTool: (tool: any) => (tools[tool.name] = tool), appendEntry: () => undefined, sendMessage: (...args: unknown[]) => sent.push(args), getThinkingLevel: () => "high", getSettings: () => ({}), getActiveTools: () => ["read"], getAllTools: () => [{ name: "read", description: "r", parameters: {}, exposure: "direct" }] } as any;
		const background = new Background(pi);
		registerFork(pi, [process.execPath, STUB], background, async () => "SUMMARY");
		const branch = [message("u1", "user", "u1"), message("a1", "assistant", [{ type: "toolCall", id: "c1" }], new Date(Date.now() - leadAge).toISOString()), message("r1", "toolResult", "r1"), message("a2", "assistant", [{ type: "toolCall", id: "call-id" }], new Date(Date.now() - leadAge).toISOString())];
		const ctx = { cwd: process.cwd(), isIdle: () => true, tools: [], getSystemPrompt: () => "", executeTool: async () => ({ result: { content: [], details: {} }, isError: false }), model: { provider: "prov", id: "mod", cost: { input: 3, cacheRead: 0.3, cacheWrite: 3.75 } }, modelRegistry: { find: () => ({ contextWindow: 200_000, cost: { input: 3, cacheRead: 0.3, cacheWrite: 3.75 } }) }, getContextUsage: () => ({ tokens: 1000, contextWindow: 200_000, percent: 0 }), sessionManager: { getBranch: () => branch, getHeader: () => ({ type: "session", version: 3, id: "main-id", timestamp: "t", cwd: process.cwd() }), getSessionId: () => "main-id" } };
		try {
			registryOf().restore([]);
			await tools.fork.execute("c1", { task: `STUB_GATE:${gate}`, name: "holder" }, undefined, undefined, ctx);
			await tools.fork.execute("c2", { task: "STUB_REPORT", name: "late" }, undefined, undefined, ctx);
			const late = registryOf().all().find((run) => run.name === "late")!;
			registryOf().update(late.id, { queuedAt: Date.now() - 2 * hour });
			fs.writeFileSync(gate, "");
			if (reload) {
				await background.shutdown();
				sent.length = 0;
				registryOf().restore(registryOf().all().map((run) => (run.state === "lost" ? { ...run, state: "running" as const } : run)));
				registerFork(pi, [process.execPath, STUB], new Background(pi), async () => "SUMMARY");
				await handlers.session_start({ reason: "reload" }, ctx);
			}
			for (let i = 0; registryOf().all().find((run) => run.name === "late")?.state !== "done" && i < 500; i++) await new Promise((resolve) => setTimeout(resolve, 10));
			assert.ok(fs.readFileSync(modes, "utf8").split("\n").includes(`${late.id} ${mode}`));
			assert.match(sent.at(-1)![0].content, new RegExp(`\\[queued 120m: cache expired, ${note}\\]`));
		} finally {
			delete process.env.STUB_MODES;
		}
	});
}
