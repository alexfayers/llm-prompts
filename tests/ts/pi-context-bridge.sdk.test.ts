import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { createAgentSession, createCodemodeExtension, DefaultResourceLoader, type ExtensionAPI, type ExtensionFactory, ModelRuntime, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import hideTools from "../../src/llm_prompts/prompts/pi/extensions/hide-tools.ts";
import { type BridgeConfig, readBridgeConfig, registerChildBridge, serveBridge } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/bridge.ts";
import { ROLES } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/roles.ts";
import { useEnv } from "./helpers.ts";

useEnv({ PI_CONTEXT_CHILD: "/tmp/handshake.json" });

const ACTIVE = ["read", "bash", "tower_do_status", "process", "grep"];

const tools = (pi: ExtensionAPI) => {
	for (const name of ["tower_do_status", "process"])
		pi.registerTool({ name, label: name, description: name, promptSnippet: `${name} snippet`, parameters: Type.Object({}), async execute() { return { content: [], details: {} }; } });
};
async function start(dir: string, sessionManager: SessionManager, config: BridgeConfig, extra: ExtensionFactory[] = []) {
	const faux = fauxProvider();
	const modelRuntime = await ModelRuntime.create({ authPath: join(dir, "auth.json"), modelsPath: null, refreshOnCreate: false });
	modelRuntime.registerNativeProvider(faux.provider);
	const resourceLoader = new DefaultResourceLoader({ cwd: dir, agentDir: dir, noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true, extensionFactories: [hideTools, tools, (pi) => registerChildBridge(pi, config), ...extra] });
	await resourceLoader.reload();
	const { session } = await createAgentSession({ cwd: dir, agentDir: dir, model: faux.getModel(), modelRuntime, resourceLoader, sessionManager, settingsManager: SettingsManager.inMemory({}), tools: config.activeTools });
	await session.bindExtensions({});
	return { session, faux };
}

async function run(dir: string, sessionManager: SessionManager) {
	const { session, faux } = await start(dir, sessionManager, { activeTools: ACTIVE, tools: [], socket: "/nonexistent.sock" });
	let listed: string[] = [];
	faux.setResponses([(context: any) => ((listed = context.messages[0].sections.tools.match(/^- [a-z_]+/gm)), fauxAssistantMessage("ok"))]);
	await session.prompt("go");
	session.dispose();
	return listed;
}

test("a delegate lists its tools in main's order, also when resumed", async () => {
	const dir = mkdtempSync(join(tmpdir(), "bridge-sdk-"));
	try {
		const first = SessionManager.create(dir, join(dir, "sessions"));
		const before = await run(dir, first);
		const after = await run(dir, SessionManager.open(first.getSessionFile()!, join(dir, "sessions")));
		assert.deepEqual(before, ["- read", "- bash", "- tower_do_status", "- process", "- grep"]);
		assert.deepEqual(after, before);
	} finally {
		rmSync(dir, { recursive: true });
	}
});

test("a proxied tool with an output schema resolves in a delegate's script to its structured content", async () => {
	const structuredContent = { id: 7 };
	const server = await serveBridge({ role: ROLES.reader, execute: async () => ({ content: [{ type: "text", text: JSON.stringify(structuredContent) }], details: {}, structuredContent, isError: false }) });
	const dir = mkdtempSync(join(tmpdir(), "bridge-sdk-"));
	try {
		const proxied = { name: "mcp__semble__search", description: "d", parameters: Type.Object({}), exposure: "codemode", outputSchema: Type.Object({ id: Type.Number() }) };
		const handshake = join(dir, "handshake.json");
		writeFileSync(handshake, JSON.stringify({ bridge: { activeTools: ["codemode"], tools: [proxied], socket: server.socket } }));
		const { session, faux } = await start(dir, SessionManager.inMemory(dir), readBridgeConfig(handshake)!, [createCodemodeExtension()]);
		faux.setResponses([fauxAssistantMessage([fauxToolCall("codemode", { code: "const r = await tools.mcp__semble__search({}); return `${typeof r} ${r.id}`;" })]), fauxAssistantMessage("done")]);
		await session.prompt("go");
		const result: any = session.messages.find((message: any) => message.role === "toolResult");
		session.dispose();
		assert.match(result.content.map((part: any) => part.text).join(""), /object 7/);
	} finally {
		await server.close();
		rmSync(dir, { recursive: true });
	}
});
