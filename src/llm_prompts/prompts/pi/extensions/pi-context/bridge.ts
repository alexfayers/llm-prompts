// Lets a delegate call main's MCP tools over a unix socket, so a fork starts no MCP servers of its own.
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import net from "node:net";
import path from "node:path";
import type { ExtensionAPI, ExtensionToolContext } from "@earendil-works/pi-coding-agent";
import { decide, isProxied, mayUse, type Role } from "./roles.ts";

export type BridgeResult = { content: { type: string; text?: string }[]; details?: unknown; structuredContent?: unknown; isError: boolean };
type Request = { id: number; tool: string; args: unknown };
type Reply = { id: number; result?: BridgeResult; error?: string };

export type BridgeOptions = {
	role: Role;
	/** Runs the call in main, through its hooks. */
	execute: (tool: string, args: unknown, signal?: AbortSignal) => Promise<BridgeResult>;
};

/** The smallest unix socket path limit across platforms (macOS 104 bytes, Linux 108). */
const MAX_SOCKET_PATH_BYTES = 104;
const SOCKET_NAME = "b.sock";

/** Creates a private directory whose socket path stays under 104 bytes on every OS. */
export function makeSocketDir(): string {
	const tmp = os.tmpdir();
	const base = Buffer.byteLength(path.join(tmp, "pi-XXXXXX", SOCKET_NAME)) < MAX_SOCKET_PATH_BYTES ? tmp : "/tmp";
	return fs.mkdtempSync(path.join(base, "pi-"));
}


/** Calls `onRecord` for every complete LF-terminated JSON record on the socket. */
function readRecords(socket: net.Socket, onRecord: (record: Record<string, unknown>) => void): void {
	let buffer = "";
	socket.setEncoding("utf8");
	socket.on("data", (chunk: string) => {
		buffer += chunk;
		for (let end = buffer.indexOf("\n"); end >= 0; end = buffer.indexOf("\n")) {
			const line = buffer.slice(0, end);
			buffer = buffer.slice(end + 1);
			try {
				onRecord(JSON.parse(line));
			} catch {
				socket.destroy();
			}
		}
	});
	socket.on("error", () => undefined);
}

const send = (socket: net.Socket, record: Reply | Request) => void (!socket.destroyed && socket.write(`${JSON.stringify(record)}\n`));

/** Serves the role's MCP calls on a socket in a fresh private directory, removed on close. */
export async function serveBridge({ role, execute }: BridgeOptions): Promise<{ socket: string; close(): Promise<void> }> {
	const socketDir = makeSocketDir();
	const socketPath = path.join(socketDir, SOCKET_NAME);
	const connections = new Set<net.Socket>();
	const server = net.createServer((connection) => {
		connections.add(connection);
		connection.once("close", () => connections.delete(connection));
		readRecords(connection, (record) => {
			const { id, tool, args } = record as Request;
			if (!isProxied(tool)) return send(connection, { id, error: `${tool} is not an MCP tool` });
			const blocked = decide(role, tool, (args ?? {}) as Record<string, unknown>);
			if (blocked) return send(connection, { id, error: blocked.reason });
			execute(tool, args).then(
				(result) => send(connection, { id, result }),
				(error: Error) => send(connection, { id, error: error.message }),
			);
		});
	});
	await new Promise<void>((resolve, reject) => {
		server.once("error", reject);
		server.listen(socketPath, () => resolve());
	});
	server.on("error", () => undefined);
	fs.chmodSync(socketPath, 0o600);
	return {
		socket: socketPath,
		close: () =>
			new Promise<void>((resolve) => {
				for (const connection of connections) connection.destroy();
				server.close(() => (fs.rmSync(socketDir, { recursive: true, force: true }), resolve()));
			}),
	};
}

export type BridgeClient = {
	call(tool: string, args: unknown): Promise<BridgeResult>;
	close(): void;
};

/** Connects to a bridge. A call rejects with the refusal or failure text. */
export async function connectBridge(socketPath: string): Promise<BridgeClient> {
	const socket = net.connect(socketPath);
	await new Promise<void>((resolve, reject) => {
		socket.once("error", reject);
		socket.once("connect", () => resolve());
	});
	const pending = new Map<number, { resolve: (result: BridgeResult) => void; reject: (error: Error) => void }>();
	let nextId = 0;
	readRecords(socket, (record) => {
		const { id, result, error } = record as Reply;
		const waiting = pending.get(id);
		pending.delete(id);
		if (!waiting) return;
		if (result) waiting.resolve(result);
		else waiting.reject(new Error(error ?? "empty bridge reply"));
	});
	socket.once("close", () => {
		for (const waiting of pending.values()) waiting.reject(new Error("the MCP bridge to the parent session closed"));
		pending.clear();
	});
	return {
		call: (tool, args) =>
			new Promise<BridgeResult>((resolve, reject) => {
				const id = nextId++;
				pending.set(id, { resolve, reject });
				send(socket, { id, tool, args });
			}),
		close: () => void socket.destroy(),
	};
}

export type ProxyTool = { name: string; description: string; parameters: unknown; exposure: string; namespace?: unknown; annotations?: unknown; outputSchema?: unknown };
/** What a delegate needs to declare the same tools and MCP servers section as main. */
export type MainDescription = { activeTools: string[]; tools: ProxyTool[]; section?: string };
export type BridgeConfig = MainDescription & { socket: string };

const SERVERS_SECTION = "mcp_servers";
const SECTION_PATTERN = new RegExp(`<${SERVERS_SECTION}>\\n([\\s\\S]*?)\\n</${SERVERS_SECTION}>`);

/** Describes main's tools and servers section, cut to the tools `role` may use when given. Output schemas come from `ctx.tools`, else from `earlier`, as a context outside a tool call has no `tools`. */
export function describeMain(pi: ExtensionAPI, ctx: Pick<ExtensionToolContext, "getSystemPrompt"> & Partial<Pick<ExtensionToolContext, "tools">>, role?: Role, earlier: { name: string; outputSchema?: unknown }[] = []): MainDescription {
	const schemas: readonly { name: string; outputSchema?: unknown }[] = ctx.tools ?? earlier;
	const allowed = (name: string) => !role || mayUse(role, name);
	const tools = pi.getAllTools().filter(({ name }) => isProxied(name) && allowed(name));
	return {
		activeTools: [...new Set([...pi.getActiveTools(), ...(role?.tools ?? []).filter((name) => pi.getAllTools().some((tool) => tool.name === name))])].filter(allowed),
		tools: tools.map(({ name, description, parameters, exposure, namespace, annotations }) => ({ name, description, parameters, exposure, namespace, annotations, outputSchema: schemas.find((tool) => tool.name === name)?.outputSchema })),
		section: SECTION_PATTERN.exec(ctx.getSystemPrompt())?.[1],
	};
}

/** The bridge config cut to the tools `role` may use. */
export const narrowBridge = (config: BridgeConfig, role: Role): BridgeConfig => ({ ...config, activeTools: config.activeTools.filter((name) => mayUse(role, name)), tools: config.tools.filter(({ name }) => mayUse(role, name)) });

/** The bridge the handshake file describes, or undefined for a delegate that runs its own MCP servers. */
export function readBridgeConfig(handshakeFile: string): BridgeConfig | undefined {
	try {
		return (JSON.parse(fs.readFileSync(handshakeFile, "utf8")) as { bridge?: BridgeConfig }).bridge;
	} catch {
		return undefined;
	}
}

type Prefix = { system?: unknown; tools?: unknown; toolConfig?: { tools?: unknown[] }; prompt_cache_key?: unknown };
const prefixOf = ({ system, tools, toolConfig, prompt_cache_key }: Prefix): Prefix => ({
	system,
	...(tools !== undefined && { tools }),
	...(toolConfig !== undefined && { toolConfig }),
	...(prompt_cache_key !== undefined && { prompt_cache_key }),
});
type Tool = { name?: string; input_schema?: unknown; toolSpec?: { name?: string; inputSchema?: unknown } };
const toolsOf = ({ tools, toolConfig }: Prefix): Tool[] => (tools ?? toolConfig?.tools ?? []) as Tool[];
const signaturesOf = (prefix: Prefix): string[] => toolsOf(prefix).map((tool) => JSON.stringify([tool.name ?? tool.toolSpec?.name, tool.input_schema ?? tool.toolSpec?.inputSchema]));
const toolSignatures = (prefix: Prefix): string => JSON.stringify(signaturesOf(prefix).sort());

let lastPrefix: Prefix | undefined;
/** Remembers the system prompt and tools of main's latest provider request that declares tools, which a compaction summary does not. */
export function trackPrefix(pi: ExtensionAPI): void {
	pi.on("before_provider_request", ({ payload }) => {
		if (toolsOf(payload as Prefix).length) lastPrefix = prefixOf(payload as Prefix);
	});
}

export const LEAD_PREFIX_FILE = "lead-prefix.json";

/** Writes the system prompt and tools of main's latest provider request into a warm fork's run directory. */
export function writeLeadPrefix(dir: string): void {
	if (lastPrefix) fs.writeFileSync(path.join(dir, LEAD_PREFIX_FILE), JSON.stringify(lastPrefix), { mode: 0o600 });
}

/** Sends `cacheKey` as the prompt cache key of each request that has one, so a cold worker continuing a copied session reuses its source's cache. */
export function useCacheKey(pi: ExtensionAPI, cacheKey: string): void {
	pi.on("before_provider_request", ({ payload }) => ((payload as Prefix).prompt_cache_key === undefined ? undefined : { ...(payload as object), prompt_cache_key: cacheKey }));
}
/** In a warm fork: sends main's system prompt (cwd included), tools and prompt cache key verbatim in place of its own when main declares each of its tools, so its requests read main's prompt cache. The fork's own task carries any worktree line. A call to a tool of main's that the fork lacks or its role blocks fails at execution. */
export function useLeadPrefix(pi: ExtensionAPI, handshakeFile: string): void {
	let lead: Prefix;
	try {
		lead = JSON.parse(fs.readFileSync(path.join(path.dirname(handshakeFile), LEAD_PREFIX_FILE), "utf8")) as Prefix;
	} catch {
		return;
	}
	const leads = new Set(signaturesOf(lead));
	pi.on("before_provider_request", ({ payload }) => {
		const own = payload as Prefix;
		if (!toolsOf(own).length || !signaturesOf(own).every((signature) => leads.has(signature))) return undefined;
		const { system: _system, tools: _tools, toolConfig: _toolConfig, ...rest } = own as Record<string, unknown>;
		const { prompt_cache_key, ...prefix } = lead;
		return { ...rest, ...prefix, ...(own.prompt_cache_key !== undefined && prompt_cache_key !== undefined && { prompt_cache_key }) };
	});
}

export const STUB_PREFIX_FILE = "stub-prefix.json";

/** In a cold worker: records the system prompt and tools of its first request that declares tools, and once a copy of its session holds that record, sends that system prompt in place of its own, with those tools too when it declares the same ones. A thinking block is signed against the system prompt it was made with, so a copy that sent another one would be rejected. */
export function useStubPrefix(pi: ExtensionAPI, handshakeFile: string): void {
	const file = path.join(path.dirname(handshakeFile), STUB_PREFIX_FILE);
	pi.on("before_provider_request", ({ payload }) => {
		const own = payload as Prefix;
		if (!toolsOf(own).length) return undefined;
		if (!fs.existsSync(file)) {
			const temp = `${file}.${randomUUID()}.tmp`;
			fs.writeFileSync(temp, JSON.stringify(prefixOf({ system: own.system, tools: own.tools, toolConfig: own.toolConfig })), { mode: 0o600 });
			return void fs.renameSync(temp, file);
		}
		let stub: Prefix;
		try {
			stub = JSON.parse(fs.readFileSync(file, "utf8")) as Prefix;
		} catch {
			return undefined;
		}
		if (toolSignatures(own) !== toolSignatures(stub)) return { ...(own as object), system: stub.system };
		const { system: _system, tools: _tools, toolConfig: _toolConfig, ...rest } = own as Record<string, unknown>;
		return { ...rest, ...stub };
	});
}

type SystemMessage = { role: string; content?: string | unknown[]; toolsAdded?: unknown[]; toolsRemoved?: unknown[]; sections?: Record<string, string | null> };
/** The `- <namespace> (<reach>)` head of each server line, and the omitted-servers line. */
const serverHeads = (section: string | null | undefined) => [...(section ?? "").matchAll(/^- (?:\S+ \(\w+\)|.* more servers?;.*)/gm)].map(([head]) => head).join("\n");

/** In a delegate: sends `section` as the MCP servers section of each request in place of its own and of each later change to it while they list the same servers, so its prompt stays the one its first run sent. */
export function useServersSection(pi: ExtensionAPI, section: string): void {
	pi.on("context_with_system", ({ messages }) => {
		let pinned = false;
		return {
			messages: (messages as SystemMessage[]).flatMap((message, index) => {
				if (message.role !== "system" || !message.sections || (index > 0 && !(SERVERS_SECTION in message.sections))) return [message];
				const { [SERVERS_SECTION]: own, ...sections } = message.sections;
				const sameServers = serverHeads(own) === serverHeads(section);
				if (index === 0) pinned = sameServers;
				if (!pinned || !sameServers) {
					pinned = false;
					return [message];
				}
				if (index === 0) return [{ ...message, sections: { ...sections, [SERVERS_SECTION]: section } }];
				return Object.keys(sections).length || message.content?.length || message.toolsAdded?.length || message.toolsRemoved?.length ? [{ ...message, sections }] : [];
			}) as never,
		};
	});
}

/** In a delegate without MCP servers: registers main's MCP tools as proxies and declares main's tools and servers section. */
export function registerChildBridge(pi: ExtensionAPI, config: BridgeConfig): void {
	let connection: Promise<BridgeClient> | undefined;
	const connected = () =>
		(connection ??= connectBridge(config.socket).catch((error: Error) => {
			connection = undefined;
			throw error;
		}));
	for (const { name, description, parameters, exposure, namespace, annotations, outputSchema } of config.tools) {
		pi.registerTool({
			name,
			label: name,
			description,
			parameters: parameters as never,
			exposure: exposure as never,
			namespace: namespace as never,
			annotations: annotations as never,
			outputSchema: outputSchema as never,
			async execute(_id, params) {
				const { content, details, structuredContent, isError } = await (await connected()).call(name, params);
				if (isError) throw new Error(content.map((block) => block.text ?? "").join("\n"));
				return { content, details, structuredContent } as never;
			},
		});
	}
	pi.on("session_start", () => {
		// pi keeps active tools in place and appends the rest, so clearing first gives main's order.
		pi.setActiveTools([]);
		pi.setActiveTools(config.activeTools);
	});
	pi.on("before_agent_start", ({ systemPromptOptions: { sections } }) => {
		if (config.section) sections[SERVERS_SECTION] = config.section;
		else delete sections[SERVERS_SECTION];
	});
}
