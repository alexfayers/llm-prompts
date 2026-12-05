// Defines the roles of delegated pi sessions, the tool_call guard that enforces them, and the rule set a cold worker loads.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { getAgentDir, type ExtensionAPI, type ExtensionContext, type ToolCallEvent } from "@earendil-works/pi-coding-agent";

export type Role = {
	name: "reader" | "writer" | "team" | "orchestrator";
	/** What the role does, without the opening and the closing a card adds. */
	duty: string;
	card: string;
	/** Allowed non-MCP tool names, as globs. */
	tools: string[];
	/** Allowed MCP tool names (`mcp__<server>__<tool>`), as globs. */
	mcp: string[];
	readMcp?: ReadMcp[];
	skills: string[];
	/** The role writes in its own worktree. */
	writes: boolean;
};

export type Block = { block: true; reason: string };

export type ReadMcp = { tool: string; argsMatch?: Record<string, string> };

const WARM_OPENING = "You are the delegate that the conversation above asked to fork, so do not call fork.";
const COLD_OPENING = "You are a delegate given one self-contained task, so do not call fork.";
const OUTCOME = "Checkpoint rewind each detour (a test run, a debug loop, a large log or diff) once acted on. End by calling `reply` with your outcome, ref and report. Put any question only the user can answer in its `asks` and do not ask the user directly.";
const READ_TOOLS = ["checkpoint", "read", "grep", "find", "ls", "bash", "codemode", "web_search", "fetch_content", "get_search_content", "result_fetch", "result_query", "transcript", "reply", "compact_now", "consult", "sleep"];
const FORK_TOOLS = ["fork", "fork_resume", "fork_cancel", "fork_steer"];
const ASK_TOOLS = ["ask_user", "asks"];
/** Every tool main has but the fork and ask tools. */
const WRITER_TOOLS = [...READ_TOOLS, "edit", "write", "process", "*"];
const READ_MCP = [
	"mcp__semble__*",
	"mcp__memory__read_*",
	"mcp__memory__search_*",
	"mcp__memory__get_*",
	"mcp__memory__list_*",
];
const ALL_MCP = ["mcp__*"];

/** A role's duty, and its card for a warm fork. */
const cards = (duty: string) => ({ duty, card: `${WARM_OPENING} ${duty} ${OUTCOME}` });

/** Whether this session is a team coordinator, which forks members and waits for them. */
export const isTeam = (): boolean => process.env.PI_CONTEXT_ROLE === "team";

export const ROLES: Record<Exclude<Role["name"], "orchestrator">, Role> = {
	reader: {
		name: "reader",
		...cards("You are read-only. Investigate and report. Do not change files, git state or memory."),
		tools: READ_TOOLS,
		mcp: READ_MCP,
		skills: [],
		writes: false,
	},
	writer: {
		name: "writer",
		...cards("You work in your own git worktree. Commit your work there. Do not touch other paths or memory."),
		tools: WRITER_TOOLS,
		mcp: ALL_MCP,
		skills: [],
		writes: true,
	},
	team: {
		name: "team",
		...cards("You are the team coordinator that was asked for, so do not fork a team. Fork each member with the fork tool as a reader or writer, and give each branch its own writer. A member cannot fork. You work in your own git worktree, and your writers' commits land there. A writer given branch, and optionally base and target (another checkout), instead starts on that new branch and lands by pushing it. After you fork them, end your turn without polling or sleeping: each result arrives as a message when its member finishes. Then put any ask of theirs in the asks of your own reply, and report once."),
		tools: [...WRITER_TOOLS, ...FORK_TOOLS],
		mcp: ALL_MCP,
		skills: [],
		writes: true,
	},
};

/** The top-level session under `--orchestrate`: it delegates the work and reads only rules, skills and its handoff. */
const ORCHESTRATOR: Role = {
	name: "orchestrator",
	duty: "",
	card: "",
	tools: [...FORK_TOOLS, "asks", "ask_user", "checkpoint", "result_fetch", "result_query", "transcript", "compact_now", "reload_now", "codemode", "sleep", "read"],
	mcp: ["mcp__memory__*"],
	skills: [],
	writes: false,
};

/** The system prompt card of a cold worker of any role. Its first message names its role. */
export const COLD_CARD = `${COLD_OPENING} ${OUTCOME}`;

/** The role whose tools a cold worker declares: a team its own, a reader or writer the writer's, so both send one prompt prefix. Its own role still limits what it may call. */
export const declaredRole = (role: Role): Role => (role.name === "team" ? role : ROLES.writer);

const globRegExp = (pattern: string) => new RegExp(`^${pattern.replace(/[.+?^${}()|[\]\\]/g, "\\$&").replace(/\*/g, ".*")}$`);
const matches = (globs: string[], name: string) => globs.some((glob) => globRegExp(glob).test(name));

const MCP_RESOURCE_TOOLS = new Set(["list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"]);
/** Whether a delegate's call of the tool runs in main, over the bridge. */
export const isProxied = (name: string) => name.startsWith("mcp__") || MCP_RESOURCE_TOOLS.has(name);

const FORWARDED = Symbol.for("llm-prompts.pi-context.forwarded");
/** Counts of the pending one-shot tokens of a delegate's MCP calls that main runs for it, by `forwardKey`. */
const forwarded = (): Map<string, number> => ((globalThis as any)[FORWARDED] ??= new Map());
const forwardKey = (parentId: string, tool: string, args: unknown) => JSON.stringify([parentId, tool, args ?? {}]);

/** Runs `call`, a delegate's MCP call that main runs as a nested call of its tool call `parentId`, with a one-shot token that lets that call alone past the orchestrate guard. */
export async function forwardCall<T>(parentId: string, tool: string, args: unknown, call: () => Promise<T>): Promise<T> {
	const key = forwardKey(parentId, tool, args);
	const tokens = forwarded();
	tokens.set(key, (tokens.get(key) ?? 0) + 1);
	try {
		return await call();
	} finally {
		takeToken(key);
	}
}

/** Whether a delegate's MCP call that main runs for it, as a nested call of `parentId`, holds a token. */
const isForwarded = (parentId: string, tool: string, args: unknown) => (forwarded().get(forwardKey(parentId, tool, args)) ?? 0) > 0;

/** Uses up one token of `key`, and returns whether there was one. */
function takeToken(key: string): boolean {
	const tokens = forwarded();
	const count = tokens.get(key) ?? 0;
	if (count > 1) tokens.set(key, count - 1);
	else tokens.delete(key);
	return count > 0;
}

const WRITE_TOOLS = ["edit", "write"];
const SHELL_TOOLS = ["bash", "process"];
const PATH_KEYS = ["path", "file_path"];
const PATH_ARGS = [...PATH_KEYS, "cwd"];
const startsProcess = (toolName: string, input: Record<string, unknown>) => toolName === "process" && input.action === "start";

const inside = (root: string, target: string) => target === root || target.startsWith(root + path.sep);
const realOr = (target: string) => {
	try {
		return fs.realpathSync(target);
	} catch {
		return target;
	}
};
const escapeRegExp = (text: string) => text.replace(/[.+?^${}()|[\]\\]/g, "\\$&");

/** Every absolute spelling of `target`: itself, its real path, and each of those through the home directory's real path or symlink. */
function aliasesOf(target: string): string[] {
	const homes = [...new Set([os.homedir(), realOr(os.homedir())])];
	const known = [...new Set([target, realOr(target)])];
	return [...new Set(known.flatMap((alias) => [alias, ...homes.filter((home) => inside(home, alias)).flatMap((from) => homes.map((to) => to + alias.slice(from.length)))]))];
}

/** The ways a shell command can name `dir`: its aliases, and the aliases under the home directory spelled `~`, `$HOME` and `${HOME}`. */
const shellSpellings = (dir: string) => aliasesOf(dir).flatMap((alias) => [alias, ...(inside(os.homedir(), alias) ? ["~", "$HOME", "${HOME}"].map((home) => home + alias.slice(os.homedir().length)) : [])]);

export const expandHome = (target: string) => (target === "~" || target.startsWith("~/") ? path.join(os.homedir(), target.slice(1)) : target);

/** Matches any shell spelling of the given directories as a whole path or path prefix. */
const shellPathPattern = (dirs: string[]) => new RegExp(`(?<![\\w.~/$])(?:${dirs.flatMap(shellSpellings).sort((a, b) => b.length - a.length).map(escapeRegExp).join("|")})(?![\\w.-])`, "g");

/** Whether the shell command names `repo` other than as part of `worktree` or as an `ln` target. */
function namesMainCheckout(command: string, worktree: string, repo: string): boolean {
	const worktreePath = shellPathPattern([worktree]);
	const inWorktree = (offset: number) => [...command.matchAll(worktreePath)].some((match) => match.index === offset);
	return [...command.matchAll(shellPathPattern([repo]))].some(({ index, 0: spelling }) => !inWorktree(index) && !isLinkTarget(command, index, spelling.length));
}

/** Returns a block when the role may not make this call. A role with `writes` may write only inside its worktree, and may not name its main checkout `repo` in a shell command. */
/** Whether `role` may use the tool at all, before any check of its input. A glob never grants a fork or ask tool, which a role must name. */
export const mayUse = (role: Role, toolName: string): boolean => toolName.startsWith("mcp__") ? mayUseMcpByGlob(role, toolName) || matches((role.readMcp ?? []).map(({ tool }) => tool), toolName) : role.tools.includes(toolName) || (matches(role.tools, toolName) && ![...FORK_TOOLS, ...ASK_TOOLS].includes(toolName));

const toolOf = (name: string) => name.split("__").slice(2).join("__");
/** Whether a glob of `role.mcp` allows the tool. A role without `writes` never gets a tool with "write" in its name this way. */
const mayUseMcpByGlob = (role: Role, toolName: string) => matches(role.mcp, toolName) && (role.writes || !/write/i.test(toolOf(toolName)));
const STATE_WORDS = ["mark", "set", "write", "create", "delete", "update", "add", "remove", "send", "post", "put", "move", "archive", "clear", "reset", "toggle", "save", "upsert", "patch", "modify", "submit", "start", "stop", "approve", "merge", "execute", "invoke", "apply", "accept", "reply", "edit", "rotate", "cancel", "revise", "request", "upload", "confirm", "rate", "install", "deploy", "trigger"];
const READ_WORDS = ["get", "list", "search", "describe", "read"];
const wordsOf = (tool: string) => tool.split(/[_.-]|(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/).map((word) => word.toLowerCase());
/** Whether the tool's name reads as read-only: it has a word of `READ_WORDS`, does not start with "run", and has no word of `STATE_WORDS`, a best-effort deny list of state-changing verbs. */
const readNamed = (tool: string) => {
	const words = wordsOf(tool);
	return words[0] !== "run" && words.some((word) => READ_WORDS.includes(word)) && !words.some((word) => STATE_WORDS.includes(word));
};

export const withReadMcp = (role: Role, readMcp: ReadMcp[] = []): Role => ({ ...role, readMcp });

const serverOf = (name: string) => name.split("__")[1] ?? "";

/** The `readMcp` entries for read-only tools of MCP servers that no MCP glob of `role` names, other than tools a `readMcp` entry of `role` names: those without "write" in their name whose `readOnlyHint` is true or, without one, whose name reads as read-only. */
export function readOnlyMcp(role: Role, tools: { name: string; annotations?: { readOnlyHint?: boolean } }[]): ReadMcp[] {
	const servers = role.mcp.map(serverOf);
	const named = (role.readMcp ?? []).map(({ tool }) => tool);
	return tools
		.filter(({ name, annotations }) => {
			const tool = toolOf(name);
			return name.startsWith("mcp__") && !servers.some((server) => globRegExp(server).test(serverOf(name))) && !matches(named, name) && !/write/i.test(tool) && (annotations?.readOnlyHint ?? readNamed(tool));
		})
		.map(({ name }) => ({ tool: name }));
}

const anchored = (pattern: string) => new RegExp(`^(?:${pattern})(?![\\s\\S])`);
const argsMatch = ({ argsMatch = {} }: ReadMcp, input: Record<string, unknown>) => Object.entries(argsMatch).every(([key, pattern]) => typeof input[key] === "string" && anchored(pattern).test(input[key]));

const compiles = (pattern: unknown) => {
	try {
		return typeof pattern === "string" && Boolean(anchored(pattern));
	} catch {
		return false;
	}
};
const isReadMcp = (entry: unknown): entry is ReadMcp => {
	const { tool, argsMatch } = (entry ?? {}) as { tool?: unknown; argsMatch?: unknown };
	return typeof tool === "string" && (argsMatch === undefined || (typeof argsMatch === "object" && argsMatch !== null && !Array.isArray(argsMatch) && Object.values(argsMatch).every(compiles)));
};

export function checkReadMcp(value: unknown): { valid: ReadMcp[]; dropped: unknown[] } {
	if (value === undefined) return { valid: [], dropped: [] };
	if (!Array.isArray(value)) return { valid: [], dropped: [value] };
	return { valid: value.filter(isReadMcp), dropped: value.filter((entry) => !isReadMcp(entry)) };
}

/** The note a reader's block gets when a writer may make the call: its lead can upgrade it on the same session. */
export const UPGRADE_HINT = 'If the task needs this call, reply blocked so your lead can make you a writer with fork_resume({name, task, role: "writer"}).';

export function decide(role: Role, toolName: string, input: Record<string, unknown>, worktree?: string, repo?: string): Block | undefined {
	const hint = role.name === "reader" && mayUse(ROLES.writer, toolName) ? ` ${UPGRADE_HINT}` : "";
	if (!mayUse(role, toolName)) return { block: true, reason: `role ${role.name} may not use ${toolName}${hint}` };
	if (toolName.startsWith("mcp__") && !mayUseMcpByGlob(role, toolName) && !role.readMcp?.some((entry) => globRegExp(entry.tool).test(toolName) && argsMatch(entry, input))) {
		return { block: true, reason: `role ${role.name} may call ${toolName} only with arguments the llmPrompts.forks.readMcp setting allows${hint}` };
	}
	if (!role.writes) return undefined;
	if (worktree && repo && SHELL_TOOLS.includes(toolName) && typeof input.command === "string" && namesMainCheckout(input.command, worktree, repo)) {
		return { block: true, reason: `role ${role.name} may not name the main checkout ${repo} in a command, even to read it. Use your worktree ${worktree} instead` };
	}
	if (!(WRITE_TOOLS.includes(toolName) || startsProcess(toolName, input))) return undefined;
	if (!worktree) return { block: true, reason: `role ${role.name} has no worktree to write in` };
	const target = PATH_ARGS.map((key) => input[key]).find((value) => typeof value === "string");
	const resolved = typeof target === "string" ? path.resolve(worktree, expandHome(target)) : undefined;
	if (resolved && aliasesOf(worktree).some((root) => inside(root, resolved))) return undefined;
	const main = resolved && repo ? aliasesOf(repo).find((root) => inside(root, resolved)) : undefined;
	if (main !== undefined && resolved) return { block: true, reason: `role ${role.name} may not change the main checkout ${repo}. Use ${worktree + resolved.slice(main.length)} in your worktree instead` };
	return { block: true, reason: `role ${role.name} may write only inside ${worktree}` };
}

const shellQuote = (text: string) => `'${text.replaceAll("'", "'\\''")}'`;

const SEPARATOR = /[;&|\n]/;

/** Whether the text at `offset` is an operand of an `ln` command other than its last, which names what the link points at, not a path it writes. */
function isLinkTarget(command: string, offset: number, length: number): boolean {
	const start = Math.max(...[";", "&", "|", "\n"].map((separator) => command.lastIndexOf(separator, offset - 1))) + 1;
	const rest = command.slice(offset + length).replace(/^\S*/, "");
	const end = rest.search(SEPARATOR);
	return /^\s*ln\s/.test(command.slice(start, offset)) && /\S/.test(end === -1 ? rest : rest.slice(0, end));
}

/** Points main-directory paths in the call at the worktree, in place. Bash and started processes also run in the worktree. */
export function rewriteForWorktree(toolName: string, input: Record<string, unknown>, worktree: string, mainCwd: string): void {
	if ((toolName === "bash" || toolName === "process") && typeof input.command === "string") {
		const command = input.command.replace(shellPathPattern([worktree, mainCwd]), (spelling, offset: number, whole: string) => (aliasesOf(worktree).includes(spelling) || isLinkTarget(whole, offset, spelling.length) ? spelling : worktree));
		const prefix = `cd ${shellQuote(worktree)} && `;
		input.command = toolName === "process" || command.startsWith(prefix) ? command : prefix + command;
	}
	if (toolName === "bash") return;
	for (const key of PATH_ARGS) {
		const value = typeof input[key] === "string" ? expandHome(input[key]) : undefined;
		if (value === undefined || aliasesOf(worktree).some((root) => inside(root, value))) continue;
		const main = aliasesOf(mainCwd).find((root) => inside(root, value));
		input[key] = main === undefined ? path.resolve(worktree, value) : worktree + value.slice(main.length);
	}
	if (startsProcess(toolName, input) && !(typeof input.cwd === "string" && aliasesOf(worktree).some((root) => inside(root, input.cwd as string)))) input.cwd = worktree;
}

const optionalString = (value: unknown) => (typeof value === "string" ? value : undefined);

/** Reads a delegate's handshake. `inherited` is the last entry a warm fork copied from main's session. A cold worker continuing a copied session has `billedFrom`, the last copied entry, and `cacheKey`, its source's prompt cache key. */
export function readHandshake(file: string): { role: Role; worktree?: string; repo?: string; inherited?: string | null; billedFrom?: string | null; cacheKey?: string; readMcp: ReadMcp[]; model?: string; thinking?: string; section?: string; stub?: boolean } | undefined {
	try {
		const { role, worktree, repo, inherited, billedFrom, cacheKey, readMcp, model, thinking, section, stub } = JSON.parse(fs.readFileSync(file, "utf8")) as { role?: string; worktree?: unknown; repo?: unknown; inherited?: unknown; billedFrom?: unknown; cacheKey?: unknown; readMcp?: unknown; model?: unknown; thinking?: unknown; section?: unknown; stub?: unknown };
		if (role === undefined || !Object.hasOwn(ROLES, role)) return undefined;
		return { role: ROLES[role as keyof typeof ROLES], worktree: optionalString(worktree), repo: optionalString(repo), inherited: inherited === null ? null : optionalString(inherited), billedFrom: billedFrom === null ? null : optionalString(billedFrom), cacheKey: optionalString(cacheKey), readMcp: checkReadMcp(readMcp).valid, model: optionalString(model), thinking: optionalString(thinking), section: optionalString(section), stub: stub === true };
	} catch {
		return undefined;
	}
}

/** Builds the tool_call handler of a delegated session from its handshake file. A bad handshake blocks every call. */
export function childGuard(handshakeFile: string): (event: ToolCallEvent, ctx: ExtensionContext) => Block | undefined {
	const child = readHandshake(handshakeFile);
	return ({ toolName, input }, { cwd }) => {
		if (!child) return { block: true, reason: `pi-context handshake ${handshakeFile} is unreadable or names an unknown role` };
		const worktree = child.role.writes ? child.worktree : undefined;
		if (worktree) rewriteForWorktree(toolName, input, worktree, cwd);
		return decide(withReadMcp(child.role, child.readMcp), toolName, input, worktree, child.repo);
	};
}

/** Under the `orchestrate` flag, blocks every tool call of the top-level session that the orchestrator role may not make, and every read of a file `mayReadDoc` does not allow. */
export function registerOrchestrator(pi: ExtensionAPI, agentDir = getAgentDir()): void {
	const mayRead = docReader(pi, agentDir);
	pi.on("tool_call", ({ toolName, parentToolCallId, input }, { cwd }) => {
		if (pi.getFlag("orchestrate") !== true) return undefined;
		// The bridge already checked a delegate's forwarded MCP call against the delegate's role.
		if (parentToolCallId !== undefined && isProxied(toolName) && takeToken(forwardKey(parentToolCallId, toolName, input))) return undefined;
		const extra = (pi.getSettings?.() as { llmPrompts?: { orchestrate?: { mcp?: unknown } } } | undefined)?.llmPrompts?.orchestrate?.mcp;
		const mcp = Array.isArray(extra) ? extra.filter((glob): glob is string => typeof glob === "string") : [];
		const block = decide({ ...ORCHESTRATOR, mcp: [...ORCHESTRATOR.mcp, ...mcp] }, toolName, input);
		if (block || toolName !== "read") return block;
		const target = (input as { path?: unknown }).path;
		if (typeof target === "string" && mayRead(target, cwd)) return undefined;
		return { block: true, reason: `role orchestrator may read only ${path.join(agentDir, "AGENTS.md")}, the Markdown files of its rules and skills, the loaded skills and HANDOFF.md` };
	});
}

export const INLINE_WORK_LIMIT = 3;
const INLINE_WORK_TOOLS = ["bash", "read", "grep", "find", "ls", "web_search", "fetch_content", "get_search_content", "result_fetch", "result_query", "transcript", "mcp__*"];
const INLINE_RESET_TOOLS = ["fork", "fork_resume", "fork_steer", "ask_user"];
const INLINE_EXEMPT_COMMANDS = ["git push", "gh pr", "llm-prompts contribute"];
const INLINE_EXEMPT_MCP = ["mcp__memory__*"];
type InlineGuardSettings = { limit?: unknown; commands?: unknown; mcp?: unknown };
const stringsOr = (value: unknown, fallback: string[]) => (Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : fallback);

/** Whether every part of the shell command, other than a `cd`, starts with one of `prefixes`. Heredoc bodies and quoted text do not split it. */
const onlyRuns = (command: string, prefixes: string[]) =>
	command
		.replace(/<<-?\s*(['"]?)(\w+)\1[^\n]*\n[^]*?\n\s*\2(?=[\s)]|$)/g, "<<$2")
		.replace(/'[^']*'|"(?:\\.|[^"\\])*"/g, "''")
		.split(/&&|\|\||[;|\n]/).map((part) => part.trim()).filter((part) => part && !/^cd(\s|$)/.test(part)).every((part) => prefixes.some((prefix) => part === prefix || part.startsWith(`${prefix} `))) && /\S/.test(command);

/**
 * In the top-level session, blocks a work call once `llmPrompts.inlineGuard.limit` work calls ran since the last fork, fork_resume, fork_steer or ask_user call or checkpoint rewind, across user messages.
 * A codemode call is not counted itself: the calls its script makes are, by the same rules. A delegate's MCP call that main runs for it is not counted.
 * Exempt: shell commands of `commands` alone, MCP tools of `mcp`, and a read of a file the latest user message names by path or `mayReadDoc` allows.
 */
export function registerInlineGuard(pi: ExtensionAPI, agentDir = getAgentDir()): void {
	const mayRead = docReader(pi, agentDir);
	let calls = 0;
	let userText = "";
	pi.on("input", ({ text, source }) => {
		if (source === "extension") return;
		userText = text;
	});
	const scripts = new Set<string>();
	pi.on("tool_result", ({ toolName, toolCallId, parentToolCallId, details, isError }) => {
		if (toolName === "codemode" && parentToolCallId === undefined) scripts.delete(toolCallId);
		if (toolName === "checkpoint" && !isError && (details as { action?: string } | undefined)?.action === "rewind") calls = 0;
	});
	pi.on("tool_call", ({ toolName, toolCallId, parentToolCallId, input }, { cwd }) => {
		const scripted = parentToolCallId !== undefined && scripts.has(parentToolCallId) && !(isProxied(toolName) && isForwarded(parentToolCallId, toolName, input));
		if (parentToolCallId !== undefined && !scripted) return undefined;
		if (toolName === "codemode") return void scripts.add(toolCallId);
		if (INLINE_RESET_TOOLS.includes(toolName)) return void (calls = 0);
		if (pi.getFlag("orchestrate") === true || !matches(INLINE_WORK_TOOLS, toolName)) return undefined;
		const settings = ((pi.getSettings?.() as { llmPrompts?: { inlineGuard?: InlineGuardSettings } } | undefined)?.llmPrompts?.inlineGuard ?? {}) as InlineGuardSettings;
		if (toolName === "bash" && typeof input.command === "string" && onlyRuns(input.command, stringsOr(settings.commands, INLINE_EXEMPT_COMMANDS))) return undefined;
		if (toolName.startsWith("mcp__") && matches(stringsOr(settings.mcp, INLINE_EXEMPT_MCP), toolName)) return undefined;
		const target = (input as { path?: unknown }).path;
		if (toolName === "read" && typeof target === "string" && target && (mayRead(target, cwd) || namesPath(userText, target, cwd))) return undefined;
		const limit = typeof settings.limit === "number" ? settings.limit : INLINE_WORK_LIMIT;
		if (calls < limit) return void calls++;
		return { block: true, reason: `${calls} work calls ran inline since the last fork or checkpoint rewind. Delegate this work to a fork, or checkpoint rewind the finished detour, then retry.` };
	});
}

/** Whether a word of `text`, stripped of quotes and trailing punctuation, resolves from `cwd` to the same path as `target`. */
const namesPath = (text: string, target: string, cwd: string) => {
	const resolved = path.resolve(cwd, expandHome(target.replace(/^@/, "")));
	return text.split(/\s+/).some((word) => {
		const named = word.replace(/^[`'"(<\[@]+|[`'")>\],.:;!?]+$/g, "");
		return named !== "" && path.resolve(cwd, expandHome(named)) === resolved;
	});
};

/** Tracks the loaded skills and returns whether `mayReadDoc` allows a read of `target` from `cwd`, counting HANDOFF.md in `cwd` and the loaded skill files. */
function docReader(pi: ExtensionAPI, agentDir: string): (target: string, cwd: string) => boolean {
	let skillFiles: string[] = [];
	pi.on("before_agent_start", ({ systemPromptOptions: { skills } }) => void (skillFiles = skills.map(({ filePath }) => filePath)));
	return (target, cwd) => mayReadDoc(realOr(path.resolve(cwd, expandHome(target))), realOr(cwd), path.resolve(agentDir), [path.join(cwd, "HANDOFF.md"), ...skillFiles]);
}

/** Whether `real` is the agent dir's AGENTS.md or one of `files`, or a Markdown file inside the agent dir's real skills or rules directory when that directory does not hold `realCwd`. */
function mayReadDoc(real: string, realCwd: string, agentDir: string, files: string[]): boolean {
	if ([path.join(agentDir, "AGENTS.md"), ...files].some((file) => realOr(file) === real)) return true;
	return real.endsWith(".md") && ["skills", "rules"].map((dir) => realOr(path.join(agentDir, dir))).some((root) => !inside(root, realCwd) && inside(root, real));
}

/** The file a writer's first message reads its writer-only rules from. */
export const WRITER_RULES = "AGENTS.writer.md";

/** The rules file a cold worker of `role` loads in place of AGENTS.md: AGENTS.reader.md, without the main-session-only and writer-only rules, for a reader or writer where it exists, else AGENTS.delegate.md, without the main-session-only rules. */
export const delegateRulesFile = (role: Role["name"], agentDir = getAgentDir()): string | undefined =>
	[...(role === "team" ? [] : ["AGENTS.reader.md"]), "AGENTS.delegate.md"].map((name) => path.resolve(agentDir, name)).find((candidate) => fs.existsSync(candidate));

/** Puts the agent dir's `delegateRulesFile` in place of its AGENTS.md. */
export function registerDelegateRules(pi: ExtensionAPI, role: Role["name"], agentDir = getAgentDir()): void {
	const rules = path.resolve(agentDir, "AGENTS.md");
	const delegateRules = delegateRulesFile(role, agentDir);
	pi.on("before_agent_start", ({ systemPromptOptions: { contextFiles } }) => {
		const file = contextFiles.find((candidate) => path.resolve(candidate.path) === rules);
		if (file && delegateRules) file.content = fs.readFileSync(delegateRules, "utf8");
	});
}
