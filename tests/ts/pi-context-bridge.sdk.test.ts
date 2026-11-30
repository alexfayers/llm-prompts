import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fauxAssistantMessage, fauxProvider } from "@earendil-works/pi-ai";
import { createAgentSession, DefaultResourceLoader, type ExtensionAPI, ModelRuntime, SessionManager, SettingsManager } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import hideTools from "../../src/llm_prompts/prompts/pi/extensions/hide-tools.ts";
import { registerChildBridge } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/bridge.ts";
import { useEnv } from "./helpers.ts";

useEnv({ PI_CONTEXT_CHILD: "/tmp/handshake.json" });

const ACTIVE = ["read", "bash", "tower_do_status", "process", "grep"];

const tools = (pi: ExtensionAPI) => {
	for (const name of ["tower_do_status", "process"])
		pi.registerTool({ name, label: name, description: name, promptSnippet: `${name} snippet`, parameters: Type.Object({}), async execute() { return { content: [], details: {} }; } });
};
const bridge = (pi: ExtensionAPI) => registerChildBridge(pi, { activeTools: ACTIVE, tools: [], socket: "/nonexistent.sock" });

async function run(dir: string, sessionManager: SessionManager) {
	const faux = fauxProvider();
	const modelRuntime = await ModelRuntime.create({ authPath: join(dir, "auth.json"), modelsPath: null, refreshOnCreate: false });
	modelRuntime.registerNativeProvider(faux.provider);
	const resourceLoader = new DefaultResourceLoader({ cwd: dir, agentDir: dir, noExtensions: true, noSkills: true, noPromptTemplates: true, noThemes: true, noContextFiles: true, extensionFactories: [hideTools, tools, bridge] });
	await resourceLoader.reload();
	const { session } = await createAgentSession({ cwd: dir, agentDir: dir, model: faux.getModel(), modelRuntime, resourceLoader, sessionManager, settingsManager: SettingsManager.inMemory({}), tools: ACTIVE });
	await session.bindExtensions({});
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
