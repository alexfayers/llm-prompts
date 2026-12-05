import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import net from "node:net";
import { after, describe, mock, test } from "node:test";
import { loadExtension, useEnv } from "./helpers.ts";
import { makeSocketDir, connectBridge, describeMain, serveBridge, trackPrefix, writeLeadPrefix } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/bridge.ts";
import { ROLES, withReadMcp } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/roles.ts";

const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-bridge-"));
after(() => fs.rmSync(dir, { recursive: true }));

const reply = (text: string) => ({ content: [{ type: "text", text }], details: { text }, isError: false });

describe("bridge", () => {
	test("the socket path stays under 104 bytes", async () => {
		const long = path.join(dir, "x".repeat(300));
		const tmp = mock.method(os, "tmpdir", () => long);
		const socketDir = makeSocketDir();
		tmp.mock.restore();
		assert.ok(Buffer.byteLength(path.join(socketDir, "b.sock")) < 104);
		fs.rmSync(socketDir, { recursive: true });
	});

	test("closing a second listener leaves the first reachable", async () => {
		const first = await serveBridge({ role: ROLES.reader, execute: async () => reply("x") });
		const second = await serveBridge({ role: ROLES.reader, execute: async () => reply("x") });
		await second.close();
		const client = await connectBridge(first.socket);
		assert.equal((await client.call("mcp__semble__search", {})).content[0].text, "x");
		client.close();
		await first.close();
	});

	test("a call in the child runs the tool in main and returns its result", async () => {
		const calls: unknown[][] = [];
		const server = await serveBridge({ role: ROLES.reader, execute: async (tool, args) => (calls.push([tool, args]), reply("found")) });
		const client = await connectBridge(server.socket);
		const result = await client.call("mcp__semble__search", { query: "q" });
		client.close();
		await server.close();
		assert.deepEqual(calls, [["mcp__semble__search", { query: "q" }]]);
		assert.equal(result.content[0].text, "found");
		assert.equal(fs.existsSync(server.socket), false);
	});

	test("a tool the role may not use is refused without running", async () => {
		let ran = 0;
		const server = await serveBridge({ role: ROLES.reader, execute: async () => (ran++, reply("x")) });
		const client = await connectBridge(server.socket);
		await assert.rejects(client.call("mcp__memory__create_entities", {}), /role reader may not use mcp__memory__create_entities/);
		await assert.rejects(client.call("bash", { command: "true" }), /bash is not an MCP tool/);
		client.close();
		await server.close();
		assert.equal(ran, 0);
	});

	test("a readMcp tool runs only with matching arguments", async () => {
		const calls: unknown[] = [];
		const server = await serveBridge({ role: withReadMcp(ROLES.reader, [{ tool: "mcp__demo__exec", argsMatch: { command: "read .*" } }]), execute: async (_tool, args) => (calls.push(args), reply("x")) });
		const client = await connectBridge(server.socket);
		await client.call("mcp__demo__exec", { command: "read x" });
		await assert.rejects(client.call("mcp__demo__exec", { command: "write x" }), /llmPrompts\.forks\.readMcp/);
		client.close();
		await server.close();
		assert.deepEqual(calls, [{ command: "read x" }]);
	});

	test("concurrent calls each get their own reply and a failure reaches only its caller", async () => {
		const server = await serveBridge({
			role: ROLES.reader,
			execute: async (tool, args) => {
				const { n } = args as { n: number };
				await new Promise((resolve) => setTimeout(resolve, (4 - n) * 10));
				if (n === 2) throw new Error("server down");
				return reply(`${tool}:${n}`);
			},
		});
		const client = await connectBridge(server.socket);
		const settled = await Promise.allSettled([0, 1, 2, 3].map((n) => client.call("mcp__semble__search", { n })));
		client.close();
		await server.close();
		assert.deepEqual(settled.map((outcome) => (outcome.status === "fulfilled" ? outcome.value.content[0].text : (outcome.reason as Error).message)), ["mcp__semble__search:0", "mcp__semble__search:1", "server down", "mcp__semble__search:3"]);
	});

	test("a server error after listening does not crash the process", async () => {
		const created = mock.method(net, "createServer");
		const server = await serveBridge({ role: ROLES.reader, execute: async () => reply("x") });
		const listening = created.mock.calls[0].result as net.Server;
		created.mock.restore();
		assert.doesNotThrow(() => listening.emit("error", new Error("EMFILE")));
		await server.close();
	});
});

describe("a cold worker continuing a copied session", () => {
	const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-cold-copy-"));
	after(() => fs.rmSync(scratch, { recursive: true }));
	const handshake = path.join(scratch, "handshake.json");
	useEnv(() => ({ PI_CONTEXT_CHILD: handshake, PI_CODING_AGENT_DIR: scratch }));
	const request = async (payload: Record<string, unknown>) => {
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", billedFrom: "e9", cacheKey: "source-session" }));
		return (await loadExtension("pi-context/index")).fire("before_provider_request", { payload });
	};

	test("sends its source's prompt cache key in place of its own", async () => {
		assert.equal((await request({ messages: [], prompt_cache_key: "copy-session" })).prompt_cache_key, "source-session");
	});

	test("adds no prompt cache key to a request without one", async () => {
		assert.equal("prompt_cache_key" in ((await request({ messages: [] })) ?? {}), false);
	});

	test("loads the delegate rules, like any cold worker", async () => {
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", billedFrom: "e9", cacheKey: "source-session" }));
		fs.writeFileSync(path.join(scratch, "AGENTS.delegate.md"), "delegate rules");
		const file = { path: path.join(scratch, "AGENTS.md"), content: "main rules" };
		await (await loadExtension("pi-context/index")).fire("before_agent_start", { systemPromptOptions: { contextFiles: [file] } });
		assert.equal(file.content, "delegate rules");
	});
});

describe("a cold reader's rules", () => {
	const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-reader-rules-"));
	after(() => fs.rmSync(scratch, { recursive: true }));
	const handshake = path.join(scratch, "handshake.json");
	useEnv(() => ({ PI_CONTEXT_CHILD: handshake, PI_CODING_AGENT_DIR: scratch }));
	const rulesOf = async (role: string) => {
		fs.writeFileSync(handshake, JSON.stringify({ role, billedFrom: "e9", cacheKey: "source-session" }));
		const file = { path: path.join(scratch, "AGENTS.md"), content: "main rules" };
		await (await loadExtension("pi-context/index")).fire("before_agent_start", { systemPromptOptions: { contextFiles: [file] } });
		return file.content;
	};

	test("a reader and a writer load the reader rules and a team the delegate rules", async () => {
		fs.writeFileSync(path.join(scratch, "AGENTS.delegate.md"), "delegate rules");
		fs.writeFileSync(path.join(scratch, "AGENTS.reader.md"), "reader rules");
		fs.writeFileSync(path.join(scratch, "AGENTS.writer.md"), "writer rules");
		assert.equal(await rulesOf("reader"), "reader rules");
		assert.equal(await rulesOf("writer"), "reader rules");
		assert.equal(await rulesOf("team"), "delegate rules");
	});

	test("a reader falls back to the delegate rules without a reader file", async () => {
		fs.rmSync(path.join(scratch, "AGENTS.reader.md"));
		assert.equal(await rulesOf("reader"), "delegate rules");
	});
});

describe("a warm fork's first request", () => {
	const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-lead-prefix-"));
	after(() => fs.rmSync(scratch, { recursive: true }));
	const handshake = path.join(scratch, "handshake.json");
	useEnv(() => ({ PI_CONTEXT_CHILD: handshake }));
	const lead = { system: [{ type: "text", text: "rules as main loaded them" }], tools: [{ name: "read", description: "Read a file" }, { name: "bash", description: "Run" }], messages: [1] };

	async function forkRequest(payload: Record<string, unknown>, ...mainLater: Record<string, unknown>[]) {
		let track: any;
		trackPrefix({ on: (_event: string, listener: unknown) => (track = listener) } as any);
		for (const main of [lead, ...mainLater]) track({ payload: main });
		fs.rmSync(path.join(scratch, "lead-prefix.json"), { force: true });
		writeLeadPrefix(scratch);
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", inherited: "r1" }));
		return (await loadExtension("pi-context/index")).fire("before_provider_request", { payload });
	}
	const reinstalled = { system: [{ type: "text", text: "rules reinstalled since" }], tools: [{ name: "bash", description: "Run a command" }, { name: "read", description: "Read" }], messages: [1, 2] };

	test("sends main's system prompt and tools byte for byte, with its own messages", async () => {
		const sent = await forkRequest({ system: [{ type: "text", text: "rules reinstalled since" }], tools: [{ name: "bash", description: "Run a command" }, { name: "read", description: "Read" }], messages: [1, 2] });
		assert.deepEqual([sent.system, sent.tools], [lead.system, lead.tools]);
		assert.deepEqual(sent.messages, [1, 2]);
	});

	test("sends main's prompt cache key in place of its own", async () => {
		let track: any;
		trackPrefix({ on: (_event: string, listener: unknown) => (track = listener) } as any);
		track({ payload: { ...lead, prompt_cache_key: "main-session" } });
		fs.rmSync(path.join(scratch, "lead-prefix.json"), { force: true });
		writeLeadPrefix(scratch);
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", inherited: "r1" }));
		const sent = await (await loadExtension("pi-context/index")).fire("before_provider_request", { payload: { ...reinstalled, prompt_cache_key: "fork-session" } });
		assert.equal(sent.prompt_cache_key, "main-session");
		assert.deepEqual(sent.messages, [1, 2]);
	});

	test("adds no prompt cache key to a request without one", async () => {
		assert.equal("prompt_cache_key" in (await forkRequest(reinstalled)), false);
	});

	test("sends main's prefix when it lacks some of main's tools, such as the work tool a delegate does not register", async () => {
		const sent = await forkRequest({ system: "s", tools: [{ name: "read" }], messages: [1, 2] });
		assert.deepEqual([sent.system, sent.tools, sent.messages], [lead.system, lead.tools, [1, 2]]);
	});

	test("keeps its own prefix when it declares a tool main lacks", async () => {
		const own = { system: "s", tools: [{ name: "read" }, { name: "reply" }], messages: [] };
		assert.equal(await forkRequest(own), undefined);
	});

	test("keeps its own prefix when a tool of the same name takes other parameters", async () => {
		const own = { ...reinstalled, tools: [{ name: "bash", input_schema: { type: "object", properties: { cmd: {} } } }, { name: "read" }] };
		assert.equal(await forkRequest(own), undefined);
	});

	test("keeps its own prefix on a request without tools, such as its compaction summary", async () => {
		assert.equal(await forkRequest({ system: "Summarize the conversation", messages: [] }), undefined);
	});

	test("ignores main's requests without tools, such as a compaction summary", async () => {
		const sent = await forkRequest(reinstalled, { system: "Summarize the conversation", messages: [] });
		assert.deepEqual([sent.system, sent.tools], [lead.system, lead.tools]);
	});

	test("without main's prefix file, sends its own payload unchanged", async () => {
		fs.rmSync(path.join(scratch, "lead-prefix.json"), { force: true });
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", inherited: "r1" }));
		assert.equal(await (await loadExtension("pi-context/index")).fire("before_provider_request", { payload: reinstalled }), undefined);
	});
});

describe("a cold worker's requests", () => {
	const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-stub-prefix-"));
	after(() => fs.rmSync(scratch, { recursive: true }));
	const handshake = path.join(scratch, "handshake.json");
	useEnv(() => ({ PI_CONTEXT_CHILD: handshake }));
	const stub = { system: [{ type: "text", text: "prompt the stub signed its thinking with" }], tools: [{ name: "read", description: "Read a file" }], messages: [1] };
	const child = { system: [{ type: "text", text: "prompt with another MCP servers section" }], tools: [{ name: "read", description: "Read" }], messages: [1, 2] };

	async function coldRequest(payload: Record<string, unknown>, stubPrefix?: Record<string, unknown>) {
		fs.rmSync(path.join(scratch, "stub-prefix.json"), { force: true });
		if (stubPrefix) fs.writeFileSync(path.join(scratch, "stub-prefix.json"), JSON.stringify(stubPrefix));
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader" }));
		return (await loadExtension("pi-context/index")).fire("before_provider_request", { payload });
	}

	test("records its first prefix with tools, so its copies send the same system prompt", async () => {
		assert.equal(await coldRequest(stub), undefined);
		assert.deepEqual(JSON.parse(fs.readFileSync(path.join(scratch, "stub-prefix.json"), "utf8")), { system: stub.system, tools: stub.tools });
	});

	test("sends the stub's system prompt and tools when it declares the same tools", async () => {
		const sent = await coldRequest(child, { system: stub.system, tools: stub.tools });
		assert.deepEqual([sent.system, sent.tools, sent.messages], [stub.system, stub.tools, [1, 2]]);
	});

	test("sends the stub's system prompt with its own tools when the tools differ", async () => {
		const own = { ...child, tools: [{ name: "bash" }] };
		const sent = await coldRequest(own, { system: stub.system, tools: stub.tools });
		assert.deepEqual([sent.system, sent.tools], [stub.system, own.tools]);
	});

	test("sends the stub's Bedrock tool config when it declares the same tools", async () => {
		const toolConfig = { tools: [{ toolSpec: { name: "read", inputSchema: { json: {} } } }] };
		const sent = await coldRequest({ system: child.system, toolConfig, messages: [1, 2] }, { system: stub.system, toolConfig: { ...toolConfig, toolChoice: { auto: {} } } });
		assert.deepEqual([sent.system, sent.toolConfig, sent.messages], [stub.system, { ...toolConfig, toolChoice: { auto: {} } }, [1, 2]]);
	});

	test("keeps its own request when the saved prefix is corrupt", async () => {
		fs.writeFileSync(path.join(scratch, "stub-prefix.json"), "{");
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader" }));
		assert.equal(await (await loadExtension("pi-context/index")).fire("before_provider_request", { payload: child }), undefined);
	});
});

describe("describeMain", () => {
	test("lists main's active tools, its MCP tools and the rendered MCP servers section", () => {
		const mcp = { name: "mcp__semble__search", description: "d", parameters: { type: "object" }, exposure: "codemode", namespace: { name: "mcp__semble" }, annotations: { readOnlyHint: true }, sourceInfo: {}, reachesTools: undefined };
		const other = { name: "read", description: "r", parameters: {}, exposure: "direct", sourceInfo: {} };
		const resource = { ...mcp, name: "read_mcp_resource" };
		const pi = { getActiveTools: () => ["read", "codemode"], getAllTools: () => [other, mcp, resource] } as any;
		const ctx = { tools: [{ name: "mcp__semble__search", outputSchema: { type: "object" } }], getSystemPrompt: () => "intro\n<mcp_servers>\nMCP servers whose tools are not declared to you.\n- semble (codemode)\n</mcp_servers>\n<other>x</other>" } as any;
		assert.deepEqual(describeMain(pi, ctx), {
			activeTools: ["read", "codemode"],
			tools: [
				{ name: "mcp__semble__search", description: "d", parameters: { type: "object" }, exposure: "codemode", namespace: { name: "mcp__semble" }, annotations: { readOnlyHint: true }, outputSchema: { type: "object" } },
				{ name: "read_mcp_resource", description: "d", parameters: { type: "object" }, exposure: "codemode", namespace: { name: "mcp__semble" }, annotations: { readOnlyHint: true }, outputSchema: undefined },
			],
			section: "MCP servers whose tools are not declared to you.\n- semble (codemode)",
		});
		assert.equal(describeMain(pi, { tools: [], getSystemPrompt: () => "no section" } as any).section, undefined);
	});

	test("takes output schemas from the earlier handshake when the context has no tools, as after a reload", () => {
		const pi = { getActiveTools: () => [], getAllTools: () => [{ name: "mcp__semble__search", description: "d", parameters: {}, exposure: "codemode", sourceInfo: {} }] } as any;
		const earlier = [{ name: "mcp__semble__search", outputSchema: { type: "object" } }];
		assert.deepEqual(describeMain(pi, { getSystemPrompt: () => "" } as any, undefined, earlier).tools[0].outputSchema, { type: "object" });
	});

	test("gives a role its own tools even when main turned them off", () => {
		const tool = (name: string) => ({ name, description: name, parameters: {}, exposure: "direct", sourceInfo: {} });
		const pi = { getActiveTools: () => ["read", "codemode"], getAllTools: () => ["read", "bash", "edit", "write", "codemode"].map(tool) } as any;
		const ctx = { tools: [], getSystemPrompt: () => "" } as any;
		assert.deepEqual(describeMain(pi, ctx, ROLES.writer).activeTools.sort(), ["bash", "codemode", "edit", "read", "write"]);
		assert.deepEqual(describeMain(pi, ctx, ROLES.reader).activeTools.sort(), ["bash", "codemode", "read"]);
	});
});

describe("a delegate started with the bridge", () => {
	const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-bridge-child-"));
	after(() => fs.rmSync(scratch, { recursive: true }));
	const handshake = path.join(scratch, "handshake.json");
	useEnv(() => ({ PI_CONTEXT_CHILD: handshake }));

	async function child(execute: (tool: string, args: unknown) => Promise<ReturnType<typeof reply>>) {
		const server = await serveBridge({ role: ROLES.reader, execute });
		const tool = { name: "mcp__semble__search", description: "Search code", parameters: { type: "object" }, exposure: "codemode", namespace: { name: "mcp__semble" }, annotations: { readOnlyHint: true } };
		const bridge = { socket: server.socket, activeTools: ["read", "codemode"], tools: [tool], section: "MCP servers: semble" };
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", bridge }));
		return { loaded: await loadExtension("pi-context/index"), server, tool };
	}

	test("registers main's MCP tools as proxies that run in main, and fails like the tool did", async () => {
		const { loaded, server, tool } = await child(async (name, args) => reply(`${name} ${JSON.stringify(args)}`));
		const proxy = loaded.tools[tool.name];
		assert.deepEqual({ exposure: proxy.exposure, namespace: proxy.namespace, description: proxy.description, annotations: proxy.annotations }, { exposure: "codemode", namespace: tool.namespace, description: "Search code", annotations: tool.annotations });
		const result = await proxy.execute("id", { query: "q" });
		assert.equal(result.content[0].text, 'mcp__semble__search {"query":"q"}');
		await server.close();
	});

	test("an error result of the tool in main throws in the proxy", async () => {
		const { loaded, server, tool } = await child(async () => ({ ...reply("boom"), isError: true }));
		await assert.rejects(loaded.tools[tool.name].execute("id", {}), /boom/);
		await server.close();
	});

	test("declares main's tools and MCP servers section", async () => {
		const { loaded, server } = await child(async () => reply("x"));
		await loaded.fire("session_start", { reason: "startup" });
		assert.deepEqual(loaded.pi.activeTools, ["read", "codemode"]);
		const sections: Record<string, string> = {};
		await loaded.fire("before_agent_start", { systemPromptOptions: { sections, contextFiles: [] } });
		assert.equal(sections.mcp_servers, "MCP servers: semble");
		await server.close();
	});
});

describe("a delegate's MCP servers section", () => {
	const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-section-"));
	after(() => fs.rmSync(scratch, { recursive: true }));
	const handshake = path.join(scratch, "handshake.json");
	useEnv(() => ({ PI_CONTEXT_CHILD: handshake }));
	const user = { role: "user", content: "hi" };
	const first = "intro\n- mcp__a (codemode): first run";
	const servers = (patch: string | null) => [{ role: "system", content: "p", sections: { rules: "r", mcp_servers: "intro\n- mcp__a (codemode): own" } }, user, { role: "system", sections: { mcp_servers: patch } }, user];

	const sent = async (written: Record<string, unknown>, messages = servers("intro\n- mcp__a (codemode): own, connected")) => {
		fs.writeFileSync(handshake, JSON.stringify({ role: "reader", ...written }));
		return (await loadExtension("pi-context/index")).fire("context_with_system", { messages });
	};

	test("sends the section of the handshake in place of its own and of each later change with the same servers", async () => {
		assert.deepEqual((await sent({ section: first })).messages, [{ role: "system", content: "p", sections: { rules: "r", mcp_servers: first } }, user, user]);
	});

	test("lets a change that adds, removes or moves a server through", async () => {
		for (const patch of ["intro\n- mcp__a (codemode)\n- mcp__b (codemode)", "intro\n- mcp__a (tool_search)", "intro\n- mcp__a (codemode)\n- \u2026 2 more servers; find their tools with searchTools()", null]) {
			assert.deepEqual((await sent({ section: first }, servers(patch))).messages, [{ role: "system", content: "p", sections: { rules: "r", mcp_servers: first } }, user, { role: "system", sections: { mcp_servers: patch } }, user]);
		}
	});

	test("keeps its own section when its servers differ from the handshake's", async () => {
		const messages = servers("intro\n- mcp__a (codemode): own, connected");
		assert.deepEqual((await sent({ section: "intro\n- mcp__b (codemode)" }, messages)).messages, messages);
	});

	test("keeps its own section when the handshake names none", async () => {
		assert.equal(await sent({}), undefined);
	});
});
