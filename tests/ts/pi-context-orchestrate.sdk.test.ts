import assert from "node:assert/strict";
import { existsSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { createAgentSession, DefaultResourceLoader, type ExtensionAPI, ModelRuntime, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { useEnv } from "./helpers.ts";
import { Background } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";
import { registerFork } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/fork.ts";
import { registryOf } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";
import { registerOrchestrator, UPGRADE_HINT } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/roles.ts";

const FORK_STUB = join(import.meta.dirname, "fixtures/fork-stub.mjs");
const dir = mkdtempSync(join(tmpdir(), "pi-context-orchestrate-sdk-"));
const marker = join(dir, "marker");

useEnv({ PI_CONTEXT_CHILD: undefined, PI_CODING_AGENT_DIR: dir, STUB_PREFIX: "prefix" });

let background: Background;

/** The orchestrate guard, the fork tool backed by the stub child instead of pi, stand-in MCP tools, and a stand-in `codemode` that runs its `tool` and `args` through ctx.executeTool. */
const extension = (pi: ExtensionAPI) => {
	pi.registerFlag("orchestrate", { type: "boolean", default: false });
	registerOrchestrator(pi);
	background = new Background(pi);
	registerFork(pi, [process.execPath, FORK_STUB], background);
	for (const name of ["mcp__semble__search", "mcp__memory__create_entities"]) {
		pi.registerTool({ name, label: name, description: name, parameters: Type.Object({}, { additionalProperties: true }), execute: async () => ({ content: [{ type: "text", text: `${name} ran` }], details: {} }) });
	}
	pi.registerTool({
		name: "codemode",
		label: "codemode",
		description: "Runs one nested tool call",
		parameters: Type.Object({ tool: Type.String(), args: Type.Any() }),
		execute: async (_id, { tool, args }, _signal, _update, ctx) => {
			const { result, isError } = await ctx.executeTool(tool, args);
			return { content: [{ type: "text", text: `${isError ? "nested error" : "nested ok"}: ${JSON.stringify(result.content)}` }], details: {} };
		},
	});
};

/** Runs one prompt under --orchestrate with the model's tool calls in `steps`, one assistant message each, and returns each tool result as [tool, isError, text], with a background fork's text replaced by its result digest. */
async function run(settings: object, ...steps: ReturnType<typeof fauxToolCall>[][]) {
	const faux = fauxProvider();
	const modelRuntime = await ModelRuntime.create({ authPath: join(dir, "auth.json"), modelsPath: null, refreshOnCreate: false });
	modelRuntime.registerNativeProvider(faux.provider);
	const resourceLoader = new DefaultResourceLoader({ cwd: dir, agentDir: dir, noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true, extensionFactories: [extension] });
	await resourceLoader.reload();
	const { session } = await createAgentSession({ cwd: dir, agentDir: dir, model: faux.getModel(), modelRuntime, resourceLoader, sessionManager: SessionManager.inMemory(dir), settingsManager: SettingsManager.inMemory(settings as any), tools: ["bash", "codemode", "fork", "mcp__semble__search", "mcp__memory__create_entities"] });
	await session.bindExtensions({});
	session.extensionRunner.setFlagValue("orchestrate", true);
	faux.setResponses([...steps.map((calls) => fauxAssistantMessage(calls)), ...Array.from({ length: 4 }, () => fauxAssistantMessage("done"))]);
	await session.prompt("go");
	const toolResults = session.messages.filter((message: any) => message.role === "toolResult");
	const results = await Promise.all(toolResults.map(async (message: any) => {
		const runId = message.toolName === "fork" ? message.details?.runId : undefined;
		if (runId) await background.ended(runId);
		return [message.toolName, message.isError, runId ? registryOf().get(runId)?.unread?.replace(/ ref rc-fork-.*$/, "") : message.content.map((part: any) => part.text).join("").split("\n")[0]];
	}));
	await session.extensionRunner.emit({ type: "session_shutdown", reason: "quit" });
	session.dispose();
	return results;
}

test("under --orchestrate the model's bash calls, direct or nested in codemode, are blocked and fork runs", async () => {
	const touch = { command: `touch ${marker}` };
	const results = await run({}, [fauxToolCall("bash", touch)], [fauxToolCall("codemode", { tool: "bash", args: touch })], [fauxToolCall("fork", { task: "STUB_REPORT", name: "probe" })]);

	assert.equal(existsSync(marker), false);
	assert.deepEqual(results.slice(0, 2), [
		["bash", true, "role orchestrator may not use bash"],
		["codemode", false, 'nested error: [{"type":"text","text":"role orchestrator may not use bash"}]'],
	]);
	assert.deepEqual(results[2].slice(0, 2), ["fork", false]);
	assert.equal(results[2][2], "[fork probe done] body line");
});

test("under --orchestrate a proxied fork reaches the MCP tools of its role, not those of main, while main's own calls stay limited", async () => {
	const semble = { query: "q" };
	const results = await run(
		{ llmPrompts: { forks: { mcpProxy: true } } },
		[fauxToolCall("fork", { task: "STUB_BRIDGE:mcp__semble__search", name: "allowed" }), fauxToolCall("mcp__semble__search", semble), fauxToolCall("codemode", { tool: "mcp__semble__search", args: semble })],
		[fauxToolCall("fork", { task: "STUB_BRIDGE:mcp__memory__create_entities", name: "denied" })],
	);

	assert.deepEqual(results, [
		["fork", false, "[fork allowed failed] echo: mcp__semble__search ran"],
		["mcp__semble__search", true, "role orchestrator may not use mcp__semble__search"],
		["codemode", false, 'nested error: [{"type":"text","text":"role orchestrator may not use mcp__semble__search"}]'],
		["fork", false, `[fork denied failed] echo: error role reader may not use mcp__memory__create_entities ${UPGRADE_HINT}`],
	]);
});

after(() => rmSync(dir, { recursive: true }));
