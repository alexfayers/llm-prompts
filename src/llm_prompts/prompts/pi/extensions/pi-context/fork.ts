// Adds the fork tool, which runs a delegate on a copy of this session that shares its prompt cache, or a cold worker on a cheaper model. A writer works in a git worktree and lands its commits through the merge queue.
// Config: llmPrompts.forks in pi settings: mcpProxy (unset: a fork uses main's MCP servers, except a warm fork a reload resumed, which starts its own; true: always main's; false: a warm fork starts its own), privateNames (regex of names a writer's commits may not land with), memoryMax and cpuQuota (systemd limits of one fork and its processes, defaulting to a quarter of the host's memory and half its cores), readMcp (array of {tool, argsMatch?}: extra MCP tools, as globs, a delegate may call when each argsMatch regex matches the whole of that string argument), checkInMinutes (see background.ts)
// Config: pi-context/forks.json in the pi agent directory, written by llm-prompts install from `max_live` under `[forks]` in config.toml (most forks that run at once, default 10: more wait in a queue)
// Env: PI_CONTEXT_CHILD (set in a delegate, which cannot fork unless its role is team), PI_CONTEXT_ROLE, PI_CONTEXT_RUN_ID and PI_CONTEXT_FORK_MODE (set for a delegate: warm, cold, from or resume), PI_CONTEXT_WORKTREE (set for a writer: its worktree, for hooks that resolve the session repo), PI_CONTEXT_SHARED (off: the fork tool has no shared, sharedFiles and tasks)
import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { buildSessionContext, defineTool, formatSkillsForPrompt, generateSummary, getAgentDir, loadProjectContextFiles, loadSkills, type AgentToolResult, type ExtensionAPI, type ExtensionContext, type ExtensionToolContext, type SessionEntry } from "@earendil-works/pi-coding-agent";
import { Type, type Static } from "typebox";
import { parseOutcome, projectResult } from "./outcome.ts";
import { replyText } from "./reply.ts";
import { Background, RESULTS_TYPE, Slots } from "./background.ts";
import { describeMain, LEAD_PREFIX_FILE, narrowBridge, readBridgeConfig, serveBridge, STUB_PREFIX_FILE, writeLeadPrefix, type BridgeConfig, type BridgeOptions, type MainDescription } from "./bridge.ts";
import { createWorktree, dropIfClean, gitOut, land, restoreWorktree, resumeWorktree, type Event, type Landing, type Worktree } from "./merge.ts";
import { checkReadMcp, coldCard, expandHome, forwardCall, isTeam, readHandshake, readOnlyMcp, ROLES, withReadMcp, type ReadMcp, type Role } from "./roles.ts";
import { findModel, tokens } from "./live-view.ts";
import { cacheLeftMs, cacheText, canResume, FINISHED, isLive, isOwnRun, mainToolsContext, recordMainTools, registryOf, reloadRequested, sessionFileOf, type ForkMode, type Run, type RunState } from "./registry.ts";
import type { ForkLimits } from "./cap.ts";
import { RpcChild, type Turn, type UiAnswer, type UiRequest } from "./runner.ts";
import { retainSession } from "./usage-sessions.ts";

const holdsCall = (entry: SessionEntry, toolCallId: string) =>
	entry.type === "message" && entry.message.role === "assistant" && entry.message.content.some((block) => block.type === "toolCall" && block.id === toolCallId);

const SAVED_STATE = new Set(["hide-tools", "pending-asks"]);

/** The entries before the assistant message holding the call, from the last compaction's first kept entry: what the lead's model saw in the last request. The saved state pi and the extensions read from before it stays, chained ahead of them: the system messages that record the tool loadout, tool visibility, pending asks, and each capped result a kept entry names. */
export function seedEntries(branch: SessionEntry[], toolCallId: string): SessionEntry[] {
	const at = branch.findIndex((entry) => holdsCall(entry, toolCallId.split("/")[0]));
	const sent = at < 0 ? branch : branch.slice(0, at);
	const compaction = [...sent].reverse().find((entry) => entry.type === "compaction");
	if (!compaction) return sent;
	const firstKept = Math.max(0, sent.findIndex((entry) => entry.id === compaction.firstKeptEntryId));
	const kept = sent.slice(firstKept);
	const keptText = JSON.stringify(kept);
	const isSaved = (entry: SessionEntry) =>
		(entry.type === "message" && entry.message.role === "system") ||
		(entry.type === "custom" && (SAVED_STATE.has(entry.customType) || (entry.customType === "result-cap" && keptText.includes((entry.data as { ref: string }).ref))));
	const chained = [...sent.slice(0, firstKept).filter(isSaved), ...kept];
	return chained.map((entry, index) => ({ ...entry, parentId: chained[index - 1]?.id ?? null }));
}

type CappedEntry = SessionEntry & { type: "custom"; customType: string; data?: { ref: string; text: string } };
const cappedText = (entries: SessionEntry[], ref: string) => (entries as CappedEntry[]).filter((entry) => entry.type === "custom" && entry.customType === "result-cap" && entry.data?.ref === ref).at(-1)?.data?.text;

export const NAMED_REF_MAX_CHARS = 20_000;

/** `text` with the text of each of the lead's result refs it names appended, up to `NAMED_REF_MAX_CHARS` each, so the fork can read them. Refs the fork's copied session `seen` already holds stay out. */
export function withNamedRefs(branch: SessionEntry[], text: string, seen: SessionEntry[] = []): string {
	const named = [...new Set(text.match(/\b(?:rc|fold)-[\w-]+(?:\/\d+)?/g) ?? [])];
	const appended = named.flatMap((ref) => {
		const full = cappedText(seen, ref) === undefined ? cappedText(branch, ref) : undefined;
		if (full === undefined) return [];
		const cut = full.length > NAMED_REF_MAX_CHARS ? `\n[cut at ${NAMED_REF_MAX_CHARS} of ${full.length} chars]` : "";
		return [`Text of ref ${ref}:\n${full.slice(0, NAMED_REF_MAX_CHARS)}${cut}`];
	});
	return [text, ...appended].join("\n\n");
}

/** The model a fork's `model` names: a provider/id as given, or a tier alias from the installed `pi-context/models.json`. */
export function resolveModel(model: string, agentDir = getAgentDir()): string {
	if (model.includes("/")) return model;
	let tiers: Record<string, string> = {};
	try {
		tiers = JSON.parse(fs.readFileSync(path.join(agentDir, "pi-context", "models.json"), "utf8"));
	} catch {}
	const [tier, effort] = model.split(":", 2);
	const resolved = tiers[tier];
	if (!resolved) throw new Error(`unknown model tier ${tier}: use provider/id or one of ${Object.keys(tiers).sort().join(", ")}`);
	return effort ? `${resolved}:${effort}` : resolved;
}

/** A warm fork copies the session, so one over this many tokens of context starts cold with a summary instead. */
export const WARM_FORK_MAX_TOKENS = 150_000;

/** A fork given a new task past this many tokens of context is asked to rewind its earlier tasks first. */
const RESUME_REWIND_TOKENS = 80_000;

const thousands = (count: number) => `${Math.round(count / 1000)}K`;

export type Summarize = (ctx: ExtensionContext, entries: SessionEntry[]) => Promise<string>;

/** Summarises the session entries with main's model. */
export const summarizeSession: Summarize = async (ctx, entries) => {
	const { model } = ctx;
	if (!model) throw new Error("Cannot summarize without a model.");
	return generateSummary(buildSessionContext(entries).messages, model, undefined, undefined, undefined, undefined, undefined, undefined, undefined, (model, context, options) => ctx.modelRegistry.streamSimple(model, context, options));
};

export function coldLabel(name: string, model: string, resolved: string): string {
	return `cold worker ${name} on ${model === resolved ? model : `${model} = ${resolved}`} (no shared context)`;
}

export type ColdOptions = { model: string; sessionDir: string; cardFile: string; skillsDir: string; session?: string };

/** The arguments of a cold worker: a fresh session, or `session` to continue, on its own model with only the role's skills, the role card in its system prompt and no MCP servers of its own. */
export function coldArgs(role: Role, { model, sessionDir, cardFile, skillsDir, session }: ColdOptions): string[] {
	const skills = role.skills.flatMap((skill) => ["--skill", path.join(skillsDir, skill)]);
	return ["--mode", "rpc", ...(session ? ["--session", session] : ["--session-dir", sessionDir]), "--model", model, "--no-skills", ...skills, "--append-system-prompt", cardFile, "--no-mcp"];
}

const FINISHED_MARK = "finished";
/** The most children of a shared fan-out that start over the live limit. */
export const FANOUT_EXTRA = 2;
/** The longest file `sharedFiles` inlines into the stub's prompt: what one read of pi's read tool returns at most. */
export const SHARED_FILE_MAX_CHARS = 50 * 1024;
const READ_CONTINUES = /\n\n\[[^\]]*Use offset=(\d+) to continue\.\]$/;

/** The text of `file` read in pages through the read tool, so its permission rules apply. Fails on an unreadable, non-text, capped, truncated or over-long file. */
async function readShared(ctx: ExtensionToolContext, name: string, file: string, signal?: AbortSignal): Promise<string> {
	let text = "";
	for (let offset: number | undefined = 1; offset !== undefined; ) {
		const { result, isError } = await ctx.executeTool("read", { path: file, offset }, { signal }).catch((error: unknown) => ({ result: { content: [{ type: "text" as const, text: error instanceof Error ? error.message : String(error) }] }, isError: true }));
		if (result.content.some((block) => block.type !== "text")) throw new Error(`shared file ${name} is not text`);
		const page = result.content.map((block) => (block.type === "text" ? block.text : "")).join("\n");
		if (isError) throw new Error(`cannot read shared file ${name}: ${page}`);
		if (page.startsWith("[capped:")) throw new Error(`shared file ${name} was capped by the result cap`);
		if (/^\[Line \d+ is .*exceeds/.test(page)) throw new Error(`shared file ${name} has a line too long to read`);
		const next = READ_CONTINUES.exec(page);
		text += `${offset === 1 ? "" : "\n"}${next ? page.slice(0, next.index) : page}`;
		if (text.length > SHARED_FILE_MAX_CHARS) throw new Error(`shared file ${name} is over ${SHARED_FILE_MAX_CHARS} characters`);
		offset = next ? Number(next[1]) : undefined;
	}
	return text.trimEnd();
}
const STUB_SUFFIX = 'That is all the shared context. Once you have read it, call reply with {"outcome":"done","ref":""} and stop. Your specific task arrives next.';
/** The conversation a queued fork was called with, kept in its files so a resume starts it from that point. */
const QUEUED_ENTRIES = "queued-entries.json";

const DEFAULT_MAX_LIVE = 10;

/** Whether a warm fork runs its MCP calls in main: unless `mcpProxy` is false, and, when it is unset, not after a reload, because main runs no MCP call until it next runs a tool. */
const proxiesMcp = (mcpProxy: boolean | undefined, reloaded = false) => mcpProxy ?? !reloaded;

type ForkSettings = { mcpProxy?: boolean; privateNames?: string; readMcp?: unknown } & ForkLimits;

/** The `llmPrompts.forks` object of pi's settings. */
const rawForkSettings = (pi: ExtensionAPI) => ((pi.getSettings?.() as { llmPrompts?: { forks?: object } } | undefined)?.llmPrompts?.forks ?? {}) as ForkSettings;

/** The most forks that run at once: `maxLive` of the installed `pi-context/forks.json` when it is a positive integer, else the default. */
export const maxLive = (agentDir = getAgentDir()) => {
	let limit: unknown;
	try {
		limit = JSON.parse(fs.readFileSync(path.join(agentDir, "pi-context", "forks.json"), "utf8")).maxLive;
	} catch {}
	return Number.isInteger(limit) && (limit as number) > 0 ? (limit as number) : DEFAULT_MAX_LIVE;
};

function forkSettings(pi: ExtensionAPI, ctx?: ExtensionContext): { mcpProxy?: boolean; privateNames?: string; readMcp: ReadMcp[] } & ForkLimits {
	const forks = rawForkSettings(pi);
	const { valid, dropped } = checkReadMcp(forks.readMcp);
	const warning = `pi-context: dropped invalid llmPrompts.forks.readMcp entries: ${JSON.stringify(dropped)}`;
	if (dropped.length && ctx?.hasUI) ctx.ui.notify(warning, "warning");
	else if (dropped.length) process.stderr.write(`${warning}\n`);
	return { ...forks, readMcp: valid };
}

/** Archives the full session outside the usage store and retains only the delegate's entries for accounting. */
export async function keepSession(files: string, cold: boolean, name: string, runId: string, agentDir = getAgentDir()): Promise<void> {
	const session = sessionFileOf(files, cold);
	if (!session) return;
	const handshake = readHandshake(path.join(files, "handshake.json"));
	if (!cold && handshake?.inherited === undefined) throw new Error("Cannot retain a warm session without its inherited boundary");
	await retainSession(session, `${name}-${runId}.jsonl`, (cold ? handshake?.billedFrom : handshake?.inherited) ?? undefined, agentDir);
}

/** How long a finished fork's files stay, so its session and cost can still be read. */
export const KEEP_FINISHED_MS = 24 * 60 * 60_000;

/** Removes the files of forks that finished more than `KEEP_FINISHED_MS` ago. */
export function sweepFinished(root = path.join(getAgentDir(), "pi-context"), now = Date.now()): void {
	if (!fs.existsSync(root)) return;
	for (const dir of fs.readdirSync(root)) {
		const mark = path.join(root, dir, FINISHED_MARK);
		const stat = fs.statSync(mark, { throwIfNoEntry: false });
		if (stat && now - stat.mtimeMs > KEEP_FINISHED_MS) fs.rmSync(path.join(root, dir), { recursive: true, force: true });
	}
	const stubs = path.join(root, STUBS);
	for (const entry of fs.existsSync(stubs) ? fs.readdirSync(stubs) : []) if (now - fs.statSync(path.join(stubs, entry)).mtimeMs > KEEP_FINISHED_MS) fs.rmSync(path.join(stubs, entry), { recursive: true, force: true });
}

const stubTask = (shared: string) => `${shared}\n\n${STUB_SUFFIX}`;
const COLD_STUB_TEXT = "You hold the system prompt, rules and context that the cold workers on your model share.";

const STUBS = "stubs";
const STUB_LOCK_STALE_MS = 5 * 60_000;
const STUB_POLL_MS = 100;
const stubsDir = () => path.join(getAgentDir(), "pi-context", STUBS);
/** Names the published stub a child copies, which no `from` can name. */
const STUB_SOURCE = Symbol("stubSource");
/** Marks the run that builds a stub, which no public fork control reaches. */
const STUB_BUILD = Symbol("stubBuild");

/** The files a cold worker in `dir` reads into its prompt: the context files pi loads for `dir`, with the agent dir's AGENTS.md replaced by AGENTS.delegate.md as the worker does, and the SYSTEM.md and APPEND_SYSTEM.md files. */
function promptInputs(dir: string): [string, string | undefined][] {
	const agentDir = getAgentDir();
	const rules = path.resolve(agentDir, "AGENTS.md");
	const delegateRules = readText(path.join(agentDir, "AGENTS.delegate.md"));
	const context = loadProjectContextFiles({ cwd: dir, agentDir }).map(({ path: file, content }): [string, string | undefined] => [file, path.resolve(file) === rules ? (delegateRules ?? content) : content]);
	const system = ["SYSTEM.md", "APPEND_SYSTEM.md"].flatMap((name) => [path.join(dir, ".pi", name), path.join(agentDir, name)]).map((file): [string, string | undefined] => [file, readText(file)]);
	return [...context, ...system];
}

/** The name, description and path of the role's skills, as pi puts them into the worker's prompt. */
const skillPrompt = (role: Role, dir: string): string => {
	const agentDir = getAgentDir();
	return formatSkillsForPrompt(loadSkills({ cwd: dir, agentDir, skillPaths: role.skills.map((skill) => path.join(agentDir, "skills", skill)), includeDefaults: false }).skills);
};

/** The hash that names the stub for a cold worker: it changes with the model and effort, role card, skills, directory and the prompt files, so a changed prompt builds a new stub. */
const coldStubHash = (role: Role, model: string, dir: string, mcp: MainDescription): string =>
	createHash("sha256").update(JSON.stringify([model, role.name, coldCard(role), role.skills, dir, promptInputs(dir), skillPrompt(role, dir), mcp.tools.map(({ name }) => name), mcp.section])).digest("hex").slice(0, 16);

/** Takes the lock file, or says another build holds it. Shortcut: two processes that both find a stale lock may both build, and the atomic publish keeps one stub, upgrade when builds run long enough to matter. */
function lockStub(lock: string): boolean {
	fs.mkdirSync(path.dirname(lock), { recursive: true });
	for (let attempt = 0; attempt < 2; attempt++) {
		try {
			fs.closeSync(fs.openSync(lock, "wx"));
			return true;
		} catch (error) {
			if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
			const taken = fs.statSync(lock, { throwIfNoEntry: false });
			if (taken && Date.now() - taken.mtimeMs <= STUB_LOCK_STALE_MS) return false;
			fs.rmSync(lock, { force: true });
		}
	}
	return false;
}

/** Waits until the stub is published, or false once its lock is gone or stale without it. */
async function awaitStub(dir: string, lock: string): Promise<boolean> {
	while (!fs.existsSync(dir)) {
		const taken = fs.statSync(lock, { throwIfNoEntry: false });
		if (!taken || Date.now() - taken.mtimeMs > STUB_LOCK_STALE_MS) return false;
		await new Promise((resolve) => setTimeout(resolve, STUB_POLL_MS));
	}
	return true;
}

/** The files that hold the system prompt and tools a copied session must keep sending. */
const PREFIX_FILES = [LEAD_PREFIX_FILE, STUB_PREFIX_FILE];

/** Copies what a child needs of the stub run's files to `dir` in one rename, so no reader sees half a stub. */
function publishStub(files: string, dir: string): void {
	const temp = `${dir}.${randomUUID()}.tmp`;
	fs.mkdirSync(temp, { recursive: true });
	fs.cpSync(path.join(files, "session"), path.join(temp, "session"), { recursive: true });
	for (const name of ["handshake.json", ...PREFIX_FILES]) if (fs.existsSync(path.join(files, name))) fs.copyFileSync(path.join(files, name), path.join(temp, name));
	try {
		fs.renameSync(temp, dir);
	} catch (error) {
		fs.rmSync(temp, { recursive: true, force: true });
		if (!fs.existsSync(dir)) throw error;
	}
}

const WARMUP_MS = 60_000;
const warming = new Map<string, Promise<void>>();

/** Waits up to `WARMUP_MS` for the cold worker with the same prompt prefix `key` that is still on its first request, so this one reads its cache. Without one, this worker leads: the returned function ends its first request. */
export async function warmUp(key: string, onWait?: (waiting: boolean) => void, signal?: AbortSignal): Promise<() => void> {
	const leader = warming.get(key);
	if (!leader) {
		let release!: () => void;
		const first = new Promise<void>((resolve) => (release = resolve));
		warming.set(key, first);
		return () => {
			if (warming.get(key) === first) warming.delete(key);
			release();
		};
	}
	onWait?.(true);
	let timer: ReturnType<typeof setTimeout> | undefined;
	await Promise.race([leader, new Promise<void>((resolve) => {
		timer = setTimeout(resolve, WARMUP_MS);
		signal?.addEventListener("abort", () => resolve(), { once: true });
	})]);
	clearTimeout(timer);
	if (warming.get(key) === leader) warming.delete(key);
	onWait?.(false);
	return () => undefined;
}

const jsonl = (records: unknown[]) => records.map((record) => `${JSON.stringify(record)}\n`).join("");

function relayDialog(name: string, ctx: ExtensionContext) {
	return async (request: UiRequest): Promise<UiAnswer | undefined> => {
		if (!ctx.hasUI) return undefined;
		const title = `[fork ${name}] ${request.title}`;
		if (request.method === "confirm") return { confirmed: await ctx.ui.confirm(title, String(request.message ?? "")) };
		if (request.method === "select") return { value: await ctx.ui.select(title, request.options as string[]) };
		if (request.method === "input") return { value: await ctx.ui.input(title, request.placeholder as string | undefined) };
		return undefined;
	};
}

/** The session that answers the delegate's permission asks: main, which a team passes on to its members. */
const permissionParent = (ctx: ExtensionContext) => (process.env.PI_CONTEXT_CHILD && process.env.PI_SUBAGENT_PARENT_SESSION) || ctx.sessionManager.getSessionId();

export const newRunId = () => randomUUID().slice(0, 8);

export type DelegateOptions = {
	role: Role;
	/** How the delegate starts. */
	mode: ForkMode;
	name: string;
	entries?: SessionEntry[];
	message: string;
	signal?: AbortSignal;
	command?: string[];
	/** Names the run in the delegate's environment (PI_CONTEXT_RUN_ID). */
	runId?: string;
	/** Runs the delegate as a cold worker on this model: an empty session, and only the role's skills and MCP tools. */
	model?: string;
	/** Runs the delegate's MCP calls in main, so the delegate starts no MCP servers of its own. */
	mcp?: BridgeOptions["execute"];
	/** Main's bridge, which a team passes to its member in place of serving one. */
	forward?: BridgeConfig;
	/** The worktree a writer works in. */
	worktree?: string;
	/** The main checkout the writer's worktree belongs to. */
	repo?: string;
	/** The directory the delegate works in instead of main's. */
	cwd?: string;
	/** The run's file directory. A new one is made when it is not given. */
	files?: string;
	/** Continue the session already in `files` instead of seeding a new one. */
	resume?: boolean;
	/** Keeps the run's files when the delegate ends, so a lost run can resume. */
	keep?: () => boolean;
	/** Keeps the run's files for `sweepFinished` to remove after `KEEP_FINISHED_MS`, so the finished run can continue. */
	continuable?: boolean;
	/** Receives the child once it has started. */
	onChild?: (child: RpcChild) => void;
	/** Runs while a cold worker waits for another to write the prompt cache it shares, and with false once it stops waiting. */
	onWarmup?: (waiting: boolean) => void;
	/** Runs after the first turn while the session is still open; `resume` prompts it again. */
	onTurn?: (turn: Turn) => Promise<void>;
};

/** Runs the role's session on a copy of the given entries with main's model, thinking level and directory, or as a cold worker with `model`, and returns its first turn. */
export async function runDelegate(pi: ExtensionAPI, ctx: ExtensionContext, { role, mode, name, entries = [], message, signal, command, runId = newRunId(), model, mcp, forward, worktree, repo, cwd, files = path.join(getAgentDir(), "pi-context", randomUUID()), resume, keep, continuable, onChild, onWarmup, onTurn }: DelegateOptions): Promise<Turn & Pick<Run, "lastRequestAt" | "context">> {
	if (!ctx.model) throw new Error("Cannot start a delegate without a model.");
	const session = resume && model ? sessionFileOf(files, true) : undefined;
	if (resume && model && !session) throw new Error("The cold worker's session is gone.");
	const agentDir = getAgentDir();
	registryOf().update(runId, { files, model });
	const seed = path.join(files, "seed.jsonl");
	const handshake = path.join(files, "handshake.json");
	const cardFile = path.join(files, "card.md");
	const sessionDir = path.join(files, "session");
	const started = resume ? readHandshake(handshake) : undefined;
	const inherited = resume ? started?.inherited : model ? undefined : (entries.at(-1)?.id ?? null);
	const warm = { model: started?.model ?? `${ctx.model.provider}/${ctx.model.id}`, thinking: started?.thinking ?? pi.getThinkingLevel() };
	if (!model && inherited === undefined) throw new Error("Cannot resume a warm fork without its inherited boundary");
	let bridge: Awaited<ReturnType<typeof serveBridge>> | undefined;
	let child: RpcChild | undefined;
	let warmed: (() => void) | undefined;
	try {
		fs.mkdirSync(files, { recursive: true, mode: 0o700 });
		fs.rmSync(path.join(files, FINISHED_MARK), { force: true });
		const settings = forkSettings(pi, ctx);
		const { memoryMax, cpuQuota } = settings;
		const readMcp = [...settings.readMcp, ...readOnlyMcp(withReadMcp(role, settings.readMcp), pi.getAllTools())];
		const allowed = withReadMcp(role, readMcp);
		bridge = mcp && (await serveBridge({ role: allowed, execute: mcp }));
		const main = bridge && describeMain(pi, ctx, model ? allowed : undefined);
		const route = main && bridge ? { ...main, socket: bridge.socket } : forward && narrowBridge(forward, allowed);
		fs.writeFileSync(handshake, JSON.stringify({ role: role.name, worktree, repo, inherited, ...(!model && warm), ...(model && started && { billedFrom: started.billedFrom, cacheKey: started.cacheKey }), readMcp, bridge: route }), { mode: 0o600 });
		if (model) fs.writeFileSync(cardFile, coldCard(role), { mode: 0o600 });
		else if (!resume) {
			writeLeadPrefix(files);
			fs.writeFileSync(seed, jsonl([{ ...ctx.sessionManager.getHeader(), id: randomUUID(), ...(cwd && { cwd }), piContextFork: { parentSessionId: ctx.sessionManager.getHeader()?.id, inherited } }, ...entries]), { mode: 0o600 });
		}
		const childCwd = (model && worktree) || cwd || ctx.cwd;
		if (session) rehomeSession(session, childCwd);
		child = RpcChild.start({
			command,
			limits: { memoryMax, cpuQuota },
			cwd: childCwd,
			args: model
				? coldArgs(role, { model, sessionDir, cardFile, skillsDir: path.join(agentDir, "skills"), session })
				: ["--mode", "rpc", "--session", seed, "--model", warm.model, "--thinking", warm.thinking, ...(route ? ["--no-mcp"] : [])],
			env: { ...process.env, PI_CONTEXT_CHILD: handshake, PI_CONTEXT_ROLE: role.name, PI_CONTEXT_RUN_ID: runId, PI_CONTEXT_FORK_MODE: mode, PI_CONTEXT_WORKTREE: worktree, PI_SUBAGENT_PARENT_SESSION: permissionParent(ctx) },
			signal,
			onUi: relayDialog(name, ctx),
		});
		onChild?.(child);
		const last: Pick<Run, "lastRequestAt" | "context"> = {};
		child.watch((record) => {
			if (record.type !== "message_end" || record.message?.role !== "assistant") return;
			const { input = 0, output = 0, cacheRead = 0, cacheWrite = 0 } = record.message.usage ?? {};
			Object.assign(last, { lastRequestAt: Date.now(), context: input + output + cacheRead + cacheWrite });
			warmed?.();
		});
		if (model && !session) warmed = await warmUp(JSON.stringify([model, role.name, coldCard(role), role.skills, childCwd, main ?? route]), onWarmup, signal);
		const turn = await child.prompt(model || resume ? message : `${role.card}\n\n${message}`);
		await onTurn?.(turn);
		return { ...turn, ...last };
	} finally {
		warmed?.();
		await child?.close();
		await bridge?.close();
		let retained = true;
		try { if (child) await keepSession(files, Boolean(model), name, runId, agentDir); } catch (error) {
			retained = false;
			console.warn(`pi-context: could not retain session in ${files}; keeping the full run for recovery: ${String(error)}`);
		}
		const kept = keep?.();
		if (retained && !kept && continuable && child) fs.writeFileSync(path.join(files, FINISHED_MARK), "");
		else if (retained && !kept) fs.rmSync(files, { recursive: true, force: true });
	}
}

const WORKTREES = "worktrees";

/** Throws when a delegate starts a team, so a team's members cannot fork. */
function assertMayStart(role: Role) {
	if (role.name === "team" && process.env.PI_CONTEXT_CHILD) throw new Error("A team cannot start a team.");
}

/** The directory a fork of this session works in by default: a team's own worktree, which a warm team's process does not start in. */
const homeOf = (ctx: Pick<ExtensionContext, "cwd">) => (isTeam() && process.env.PI_CONTEXT_WORKTREE) || ctx.cwd;

/** Throws when a team's writer would work outside the team's worktree. */
function assertInside(base: string, dir: string) {
	const relative = path.relative(fs.realpathSync(base), fs.realpathSync(dir));
	if (relative.startsWith("..") || path.isAbsolute(relative)) throw new Error(`a team's writer may work only inside the team's worktree ${base}, not in ${dir}`);
}

/** Throws in a delegate that is not a team, so a team's members cannot fork. */
function assertMayFork() {
	if (process.env.PI_CONTEXT_CHILD && !isTeam()) throw new Error("Only the top-level session or a team can fork.");
}

/** The toplevel of the git checkout at `dir`, or undefined when it is not one. */
const checkoutOf = (dir: string) => gitOut(dir, "rev-parse", "--show-toplevel").catch(() => undefined);

const sameDir = (a: string, b: string) => fs.realpathSync(a) === fs.realpathSync(b);

/** Whether a finished run's session is still there to continue with a new task. */
export const canContinue = (run: Run): boolean => !run.stub && [...FINISHED, "cancelled"].includes(run.state) && Boolean(run.files && sessionFileOf(run.files, Boolean(run.model)));

/** The latest finished run named `name` whose session is still there. */
export function finishedRun(runs: Run[], name: string): Run & { files: string } {
	const finished = runs.filter(canContinue);
	const run = finished.filter((candidate) => candidate.name === name).at(-1);
	if (!run?.files) throw new Error(`no finished fork ${name}. Finished: ${finished.map((candidate) => candidate.name).join(", ") || "none"}`);
	return { ...run, files: run.files };
}

/** Copies the session of the finished run in `source` into the new run directory `files`, for a child to continue: a warm seed or a cold worker's newest session, under a new header id with the source as its parent, with the source's handshake and lead prefix. The last copied entry becomes the warm handshake's `inherited` or the cold one's `billedFrom`, so the child is billed only for its own turns, and a cold copy sends its source's prompt cache key. */
export function copySession(source: string, files: string, cold: boolean): void {
	const session = sessionFileOf(source, cold);
	if (!session) throw new Error(`the session in ${source} is gone`);
	const copy = cold ? path.join(files, "session", path.basename(session)) : path.join(files, "seed.jsonl");
	fs.mkdirSync(path.dirname(copy), { recursive: true, mode: 0o700 });
	const [header, ...rest] = fs.readFileSync(session, "utf8").split("\n").filter(Boolean);
	const parent = JSON.parse(header);
	const inherited = rest.length ? (JSON.parse(rest.at(-1)!).id as string) : null;
	const forked = { ...parent.piContextFork, parentSessionId: parent.id, ...(!cold && { inherited }) };
	fs.writeFileSync(copy, `${[JSON.stringify({ ...parent, id: randomUUID(), piContextFork: forked }), ...rest].join("\n")}\n`, { mode: 0o600 });
	const handshake = readText(path.join(source, "handshake.json"));
	const sourceHandshake = handshake ? JSON.parse(handshake) : undefined;
	const boundary = cold ? { billedFrom: inherited, cacheKey: sourceHandshake?.cacheKey ?? parent.id } : { inherited };
	if (sourceHandshake) fs.writeFileSync(path.join(files, "handshake.json"), JSON.stringify({ ...sourceHandshake, ...boundary }), { mode: 0o600 });
	for (const name of PREFIX_FILES) if (fs.existsSync(path.join(source, name))) fs.copyFileSync(path.join(source, name), path.join(files, name));
}

/** Points the session's header at `cwd`, where the child continues it: pi refuses a session whose stored directory is gone, such as a stub's removed worktree. */
export function rehomeSession(session: string, cwd: string): void {
	const [header, ...rest] = fs.readFileSync(session, "utf8").split("\n").filter(Boolean);
	fs.writeFileSync(session, `${[JSON.stringify({ ...JSON.parse(header), cwd }), ...rest].join("\n")}\n`, { mode: 0o600 });
}

const PER_MILLION_TOKENS = 1_000_000;
const CHARS_PER_TOKEN = 4;

type Price = { input: number; cacheRead: number };
/** The prices of a cold worker's model, or of the session's model for a warm fork. Undefined where the registry does not know them. */
const priceOf = (ctx: ExtensionContext, model?: string): Price | undefined => (model ? findModel(model, ctx.modelRegistry)?.cost : ctx.model?.cost);

/** The prices of the model a finished run resumes on: a cold worker's, or the one a warm fork's handshake saved. */
const savedPrice = (ctx: ExtensionContext, run: Run): Price | undefined => {
	const model = run.model ?? (run.files ? readHandshake(path.join(run.files, "handshake.json"))?.model : undefined);
	return model ? priceOf(ctx, model) : undefined;
};

/** What a fresh fork on `model` would pay for its starting context, in dollars: a warm fork reads main's cached context, a cold worker writes its card and task uncached. Undefined without the model's prices. */
function freshStartCost(ctx: ExtensionContext, role: Role, task: string, model?: string): number | undefined {
	const price = priceOf(ctx, model);
	if (!price) return undefined;
	const tokensRead = model ? Math.ceil((coldCard(role).length + task.length) / CHARS_PER_TOKEN) : (ctx.getContextUsage()?.tokens ?? 0);
	return (tokensRead * (model ? price.input : price.cacheRead)) / PER_MILLION_TOKENS;
}

/** Lines naming every finished fork `fork_resume` would pick by name, of `role` in `dir`, with at most `WARM_FORK_MAX_TOKENS` of context, whose prompt cache is still warm and whose context costs less to read from the cache, at its own model's price, than `freshCost`, newest first, each with its context size and cache time left, or undefined. */
function cachedHint(runs: Run[], role: string, dir: string, priceOfRun: (run: Run) => Price | undefined, freshCost: number | undefined, now = Date.now()): string | undefined {
	if (freshCost === undefined) return undefined;
	const picked = new Map(runs.filter(canContinue).map((run) => [run.name, run]));
	const cached = [...picked.values()].filter((run) => {
		const price = priceOfRun(run);
		return run.role === role && (run.target ?? run.cwd) === dir && (run.context ?? 0) <= WARM_FORK_MAX_TOKENS && (cacheLeftMs(run, now) ?? 0) > 0 && price !== undefined && ((run.context ?? 0) * price.cacheRead) / PER_MILLION_TOKENS < freshCost;
	});
	if (!cached.length) return undefined;
	const lines = cached.sort((a, b) => (b.lastRequestAt ?? 0) - (a.lastRequestAt ?? 0)).map((run) => `fork ${run.name}: ${tokens(run.context ?? 0)} ctx, ${cacheText(cacheLeftMs(run, now) ?? 0)} left`);
	return [...lines, "fork_resume({name, task}) is cheaper than a fresh fork"].join("\n");
}

/** The prompt cache key the session in run directory `files` sends: a cold worker's own, else main's from its lead prefix. */
const cacheKeyOf = (files: string): string | undefined => {
	const key = (name: string, field: string): string | undefined => {
		const text = readText(path.join(files, name));
		return text ? JSON.parse(text)[field] : undefined;
	};
	return key("handshake.json", "cacheKey") ?? key(LEAD_PREFIX_FILE, "prompt_cache_key");
};

const readText = (file: string) => {
	try {
		return fs.readFileSync(file, "utf8");
	} catch {
		return undefined;
	}
};

const BRIEF_CHARS = 40;

/** A landing's escalation reason in a few whole words without paths, such as `fork switched branch`. */
export const briefReason = (reason = ""): string => {
	if (/^the worktree left /.test(reason)) return "fork switched branch";
	const words = reason.split(/[:;]/)[0].split(/\s+/).filter((word) => word && !word.includes("/"));
	let text = "";
	for (const word of words) {
		if (`${text} ${word}`.trim().length > BRIEF_CHARS) break;
		text = `${text} ${word}`.trim();
	}
	return text;
};

/** A landing as one short phrase, or with the worktree path and the full reason when `full`. */
function describeLanding(landing: Landing, tree: Worktree, full = false): string {
	if (landing.state === "escalated") {
		if (landing.removed) return full ? `escalated: ${landing.reason}\nworktree removed: clean` : "worktree removed: clean";
		return full ? `escalated: ${landing.reason}\nworktree kept at ${tree.path} on branch ${tree.branch}` : `kept worktree: ${briefReason(landing.reason)}`;
	}
	return [landing.sha ? `landed ${landing.sha.slice(0, 9)}` : "nothing to land", landing.note].filter(Boolean).join("; ");
}

/** Removes a clean worktree of a fork that ended without landing, and says what happened to it. */
const treeNote = async (tree?: Worktree) => (!tree ? "" : (await dropIfClean(tree)) ? " (worktree removed: clean)" : ` (worktree ${tree.path} kept)`);

/** Tells a writer where its commits land and that it must not name its own checkout or other worktrees, or that it writes in place in `dir`, which is not a git checkout. Empty for a reader. */
const worktreeLine = (tree?: Worktree, dir?: string) =>
	tree ? `Your worktree: ${tree.path}. ${tree.own ? `Your branch is ${tree.branch}, from ${tree.base}. Push it with git push when you finish: that is the landing.` : `Your commits land on ${tree.branch} in ${tree.repo} when you finish.`} Do not name ${tree.repo} or other worktrees in commands.\n` : dir ? `${dir} is not a git checkout, so you have no worktree: write in place there. Nothing lands.\n` : "";

/** The delegate's reply: its reply call's arguments in the OUTCOME format, or else its last text. */
const replyOf = (turn: Turn): string => (turn.reply ? replyText(turn.reply) : turn.text);

/** The code and notify flag of the delegate's reply call, or else of its OUTCOME line. */
const outcomeOf = (turn: Turn): { code: string; notify: boolean } | undefined => (turn.reply ? { code: turn.reply.outcome, notify: Boolean(turn.reply.notify) } : parseOutcome(turn.text));

/** What a delegate's reply says about its work: done, or an outcome that stops the landing. A reply without a reply call or a valid OUTCOME line counts as failed. */
function replyEvent(turn: Turn): Extract<Event, { type: "fork-done" | "fork-failed" | "fork-blocked" }> {
	const reason = turn.error ?? projectResult(replyOf(turn));
	const code = outcomeOf(turn)?.code;
	if (turn.error || code === "failed") return { type: "fork-failed", reason };
	if (code === "blocked-on-user") return { type: "fork-blocked", reason };
	return code === "done" || code === "found-it" ? { type: "fork-done" } : { type: "fork-failed", reason: `the reply has no valid OUTCOME line\n${reason}` };
}

function finalState(code: string | undefined, landing: Landing | undefined): RunState {
	if (code === "failed") return "failed";
	if (code === "blocked-on-user" || landing?.state === "escalated") return "blocked";
	return code === "found-it" || code === "done" ? code : "failed";
}

/** The run fields a finished delegate's reply decides. */
function endOf(ref: string, turn: Turn, landing: Landing | undefined): Pick<Run, "state" | "outcome" | "notify" | "ref"> {
	const parsed = outcomeOf(turn);
	if (turn.error) return { state: "failed", ref };
	return { state: finalState(parsed?.code, landing), outcome: parsed?.code, notify: parsed?.notify, ref };
}

function report(ctx: ExtensionContext, error: unknown) {
	const message = `fork: ${error instanceof Error ? error.message : String(error)}`;
	try {
		if (ctx.hasUI) ctx.ui.notify(message, "error");
		else process.stderr.write(`${message}\n`);
	} catch {
		process.stderr.write(`${message}\n`);
	}
}

export function registerFork(pi: ExtensionAPI, command?: string[], background = new Background(pi), summarize: Summarize = summarizeSession) {
	const registry = registryOf();
	const summaries = new Map<string, Promise<string>>();

	/** The summary of the session up to `entries`. Forks of the same snapshot share the call that is running. Shortcut: the call has no abort signal, so a cancelled fork lets it finish, upgrade when a call can be shared by refcount. */
	function summaryOf(ctx: ExtensionContext, entries: SessionEntry[]): Promise<string> {
		const key = `${ctx.sessionManager.getHeader()?.id}:${entries.at(-1)?.id}`;
		const running = summaries.get(key) ?? summarize(ctx, entries).finally(() => summaries.delete(key));
		summaries.set(key, running);
		return running;
	}
	const slots = new Slots(maxLive);
	/** Run ids of the stubs whose children are starting: up to `FANOUT_EXTRA` of them start over the live limit so they read the stub's prompt cache before it expires. */
	const fanOut = new Set<string>();
	const skipsQueue = (stubId?: string) => stubId !== undefined && fanOut.has(stubId) && slots.live < maxLive() + FANOUT_EXTRA;

	/** Starts the delegate of a registered run in the background, which reports its end to `background`. */
	function startRun(ctx: ExtensionToolContext, run: { id: string; name: string; ref: string; role: Role; tree?: Worktree; target?: string; model?: string; files: string; reloaded?: boolean; mode: ForkMode }, delegate: Pick<DelegateOptions, "entries" | "message" | "resume">, immediate = false) {
		const { id: runId, name, ref, tree } = run;
		const merged: { landing?: Landing } = {};
		const runSignal = background.track(runId);
		const onTurn = tree && (async (turn: Turn) => {
			if (turn.error) return;
			registry.update(runId, { state: "landing" });
			merged.landing = await land({ tree, first: replyEvent(turn), privateNames: forkSettings(pi).privateNames, signal: runSignal, rebase: isTeam() });
		});
		const forward = process.env.PI_CONTEXT_CHILD ? readBridgeConfig(process.env.PI_CONTEXT_CHILD) : undefined;
		const mcp = !forward && (run.model || run.role.name === "team" || proxiesMcp(forkSettings(pi).mcpProxy, run.reloaded)) ? async (tool: string, args: unknown) => {
			const mainTools = await mainToolsContext();
			if (!mainTools) return { content: [{ type: "text" as const, text: "Main has not run a tool since its reload, so it cannot run this MCP call yet, so retry in a minute." }], isError: true };
			const { result, isError } = await forwardCall(mainTools.callId, tool, args, () => mainTools.ctx.executeTool(tool, args, { signal: runSignal }));
			return { content: result.content, details: result.details, structuredContent: result.structuredContent, isError };
		} : undefined;
		const keep = () => registry.get(runId)?.state === "lost";
		if (slots.full && !immediate) {
			fs.mkdirSync(run.files, { recursive: true, mode: 0o700 });
			fs.writeFileSync(path.join(run.files, QUEUED_ENTRIES), JSON.stringify(delegate.entries ?? []), { mode: 0o600 });
			registry.update(runId, { files: run.files, queued: { message: delegate.message, resume: Boolean(delegate.resume), mode: run.mode } });
		}
		const running = slots.run(() => (registry.get(runId)?.queued && (registry.update(runId, { queued: undefined }), fs.rmSync(path.join(run.files, QUEUED_ENTRIES), { force: true })), runDelegate(pi, ctx, { role: run.role, mode: run.mode, name, ...delegate, signal: runSignal, command, runId, model: run.model, mcp, forward, worktree: tree?.path ?? (run.role.writes ? (run.target ?? homeOf(ctx)) : undefined), repo: tree?.repo, cwd: run.target, files: run.files, keep, continuable: true, onChild: (child) => background.attach(runId, child), onWarmup: (waiting) => background.view?.note(runId, waiting ? "waiting for cache" : undefined), onTurn })), runSignal, immediate);
		background.follow(runId, running);
		const onEnd = async (turn: Awaited<typeof running>) => {
			const current = registry.get(runId);
			if (!current || !isLive(current) || runSignal.aborted) return;
			const end = { ...endOf(ref, turn, merged.landing), lastRequestAt: turn.lastRequestAt, context: turn.context };
			const text = turn.error ?? replyOf(turn);
			const { next } = current;
			const proceeds = end.state === "done" || end.state === "found-it";
			const merge = merged.landing && tree ? `[merge: ${describeLanding(merged.landing, tree)}]` : tree && (await dropIfClean(tree)) ? "[merge: worktree removed: clean]" : undefined;
			const tooLarge = (end.context ?? 0) > WARM_FORK_MAX_TOKENS;
			const kept = next !== undefined && (!proceeds ? `[queued task kept: ${next}]` : tooLarge ? `[queued task kept: ${next}: fork holds ~${thousands(end.context ?? 0)} tokens, over ${thousands(WARM_FORK_MAX_TOKENS)}]` : undefined);
			const note = [merge, kept].filter(Boolean).join(" ") || undefined;
			background.finish(ctx, runId, end, turn.error ?? turn.reply ?? text, note);
			const ended = registry.get(runId);
			if (!(ended?.stub && ended.state === "done")) pi.appendEntry("result-cap", { ref: end.ref, text: merged.landing?.state === "escalated" && tree ? `${text}\n[merge: ${describeLanding(merged.landing, tree, true)}]` : text });
			if (next !== undefined && proceeds && !tooLarge) await continueRun(ctx, name, next, `next-${newRunId()}`);
		};
		const onFail = async (error: unknown) => {
			if (registry.get(runId)?.state === "cancelled") fs.rmSync(path.join(run.files, QUEUED_ENTRIES), { force: true });
			if (registry.get(runId)?.state === "lost" || runSignal.aborted) return;
			const removed = tree && (await dropIfClean(tree));
			background.finish(ctx, runId, { state: "failed" }, error instanceof Error ? error.message : String(error), removed ? "[merge: worktree removed: clean]" : undefined);
		};
		void running.then(onEnd, onFail).catch((error) => report(ctx, error));
	}

	type ForkTask = { name: string; task: string };
	const failTask = (ctx: ExtensionContext, role: string | undefined, { name, task }: ForkTask, error: unknown) => {
		const id = newRunId();
		registry.start({ id, name, role: role ?? "reader", state: "running", task, cwd: ctx.cwd, startedAt: Date.now() });
		background.finish(ctx, id, { state: "failed" }, error instanceof Error ? error.message : String(error));
	};

	/** Starts each task once the stub run `stubId` named `stub` has ended done, or fails each when it did not. */
	function afterStub(stub: string, stubId: string, tasks: ForkTask[], start: (task: ForkTask) => Promise<unknown>, fail: (task: ForkTask, error: unknown) => void) {
		const startTasks = async () => {
			const source = finishedRun(registry.all(), stub);
			if (source.state !== "done") throw new Error(`stub ${stub} ended ${source.state}: its task did not start`);
			const mark = path.join(source.files, FINISHED_MARK);
			const held = fs.existsSync(mark) && (fs.rmSync(mark), true);
			fanOut.add(source.id);
			try {
				const children = await Promise.allSettled(tasks.map(start));
				children.forEach((child, at) => child.status === "rejected" && fail(tasks[at], child.reason));
			} finally {
				fanOut.delete(source.id);
				if (held) fs.writeFileSync(mark, "");
			}
		};
		const stopWatching = registry.onChange((run) => {
			if (run.id !== stubId || isLive(run)) return;
			stopWatching();
			void startTasks().catch((error) => tasks.forEach((task) => fail(task, error)));
		});
	}

	const textOf = (result: AgentToolResult<unknown>) => result.content.map((block) => (block.type === "text" ? block.text : "")).join("\n");
	const sharedTasks = process.env.PI_CONTEXT_SHARED !== "off";
	const sharedParameters = {
		shared: Type.Optional(Type.String({ description: "Text a cold stub on model reads once before the tasks start from copies of its session" })),
		sharedFiles: Type.Optional(Type.Array(Type.String(), { description: "With shared: paths of files, relative to this session's directory or target, whose contents go into the stub's prompt after the shared text" })),
		tasks: Type.Optional(Type.Array(Type.Object({ name: Type.String({ pattern: "^[a-z0-9-]{1,24}$" }), task: Type.String() }), { description: "With shared: one child per task, each on a copy of the stub's session" })),
	};
	const forkParams = Type.Object({
		task: Type.Optional(Type.String({ description: "What the delegate should find out or check" })),
		role: Type.Optional(Type.Union([Type.Literal("reader"), Type.Literal("writer"), Type.Literal("team")], { description: "reader (default) reads only, writer commits in its own worktree, team forks readers and writers as its members and reports their results once" })),
		name: Type.Optional(Type.String({ pattern: "^[a-z0-9-]{1,24}$", description: "Short name for the delegate" })),
		target: Type.Optional(Type.String({ description: "Path of another directory, git checkout or worktree to read or land in, instead of this session's" })),
		base: Type.Optional(Type.String({ description: "Writer only, with branch: the ref its new branch starts from, such as origin/main. Default: the current branch" })),
		branch: Type.Optional(Type.String({ description: "Writer only: a new branch for its worktree to start on, which it pushes instead of landing on the current branch" })),
		...(sharedTasks ? sharedParameters : ({} as typeof sharedParameters)),
		from: Type.Optional(Type.String({ pattern: "^[a-z0-9-]{1,24}$", description: "Name of a finished fork: run on a new copy of its session, at its model and effort, instead of on this session" })),
		model: Type.Optional(Type.String({ pattern: "^[A-Za-z0-9][\\w./:@-]*$", description: "Run as a cold worker on this model: provider/id (optionally :thinking) or a tier name such as sol or opus. Any model starts an empty session with no context and no prompt cache from you, so the task must be self-contained" })),
	});
	const forkTool = defineTool({
		name: "fork",
		label: "Fork",
		description:
			"Run a delegate on a copy of this session, so it knows everything you know and reuses the prompt cache. Give it one self-contained task. A reader (the default) only reads. A writer works in its own git worktree and its commits are rebased, tested and fast-forwarded onto the current branch. A writer can only work in its own worktree, so give each branch its own writer. With branch, and optionally base (a ref, default the current branch), the writer starts on that new branch from the base. It pushes the branch with git push, and the landing is that push: unpushed work escalates and nothing lands on the current branch. Use it for one PR per writer. target points either role at another directory. A writer whose directory is not a git checkout writes in place, and nothing lands. It returns at once and the result arrives as a message when the delegate calls reply and the work has landed. from runs on a copy of a finished fork's session instead. A session over 150000 tokens of context starts the fork cold on the same model with a summary instead of a copy. A cold worker (model, no from) starts on a copy of a stub kept for its model, effort and role, which the first one builds." + (sharedTasks ? " shared with tasks and model runs one cold stub that reads shared and the contents of the files in sharedFiles (read with the read tool, at most 51200 characters each) in a single request, then starts one child per task from that stub when it finishes, so they share its prompt cache. Up to 2 children start over the live limit and the rest queue." : ""),
		promptSnippet: "Run a read-only or worktree-writing delegate on a copy of this session in the background",
		parameters: forkParams,
		async execute(toolCallId, params, signal, onUpdate, ctx): Promise<AgentToolResult<unknown>> {
			recordMainTools(ctx, toolCallId);
			assertMayFork();
			if (!ctx.model) throw new Error("Cannot fork without a model.");
			if (isTeam() && (params.branch !== undefined || params.base !== undefined)) throw new Error("branch and base are not allowed in a team: its writers land in the team's worktree.");
			if (sharedTasks && (params.shared !== undefined || params.sharedFiles !== undefined || params.tasks !== undefined)) {
				if (params.shared === undefined || !params.tasks?.length || params.model === undefined || params.task !== undefined || params.from !== undefined) throw new Error("shared needs tasks and model, without task or from");
				const stub = params.name ?? `stub-${randomUUID().slice(0, 6)}`;
				const names = [stub, ...params.tasks.map(({ name }) => name)];
				const repeated = names.find((name, at) => names.indexOf(name) !== at);
				if (repeated) throw new Error(`task names must be unique and differ from the stub's: ${repeated}`);
				const common = { role: params.role, target: params.target };
				const sharedDir = path.resolve(ctx.cwd, expandHome(params.target ?? "."));
				const files = await Promise.all((params.sharedFiles ?? []).map(async (file) => `File ${file}:\n${await readShared(ctx, file, path.resolve(sharedDir, expandHome(file)), signal)}`));
				const task = [params.shared, ...files, STUB_SUFFIX].join("\n\n");
				const started = await forkTool.execute(toolCallId, { ...common, name: stub, model: params.model, task }, signal, onUpdate, ctx);
				const stubId = (started.details as { runId: string }).runId;
				const startChild = (child: ForkTask) => forkTool.execute(toolCallId, { ...common, ...child, from: stub }, signal, onUpdate, ctx);
				afterStub(stub, stubId, params.tasks, startChild, (task, error) => failTask(ctx, params.role, task, error));
				return { content: [{ type: "text", text: `${textOf(started)}\ntasks ${params.tasks.map(({ name }) => name).join(", ")} start when ${stub} finishes` }], details: { name: stub, runId: stubId, tasks: params.tasks.map(({ name }) => name) } };
			}
			if (params.task === undefined) throw new Error("fork needs task, or shared with tasks");
			sweepFinished();
			if (params.from !== undefined && params.model !== undefined) throw new Error("from runs at the source's model and effort: drop model");
			const source = (params as { [STUB_SOURCE]?: Run & { files: string } })[STUB_SOURCE] ?? (params.from === undefined ? undefined : finishedRun(registry.all(), params.from));
			if (source) await background.ended(source.id);
			const role: Role = ROLES[params.role ?? (source?.role as keyof typeof ROLES | undefined) ?? "reader"];
			assertMayStart(role);
			const base = homeOf(ctx);
			const name = params.name ?? `fork-${randomUUID().slice(0, 6)}`;
			const targetPath = params.target ?? (source && (source.target ?? source.cwd));
			const dir = path.resolve(base, expandHome(targetPath ?? "."));
			if (!fs.existsSync(dir)) throw new Error(`target ${targetPath} does not exist`);
			const checkout = await checkoutOf(dir);
			const home = targetPath === undefined ? base : role.writes ? (checkout ?? dir) : dir;
			if (isTeam() && role.writes) assertInside(base, home);
			const target = sameDir(home, ctx.cwd) ? undefined : home;
			const entries = seedEntries(ctx.sessionManager.getBranch(), toolCallId);
			const tooLarge = !source && !params.model && (ctx.getContextUsage()?.tokens ?? 0) > WARM_FORK_MAX_TOKENS;
			const model = source ? source.model : tooLarge ? `${ctx.model.provider}/${ctx.model.id}:${pi.getThinkingLevel()}` : params.model && resolveModel(params.model);
			const runId = newRunId();
			const ref = `rc-fork-${name}-${toolCallId}`;
			const cold = tooLarge ? `fork ${name} cold on ${model} with a summary: context over ${WARM_FORK_MAX_TOKENS} tokens` : params.model && model ? coldLabel(name, params.model, model) : undefined;
			const hint = source ? undefined : cachedHint(registry.all(), role.name, target ?? ctx.cwd, (run) => savedPrice(ctx, run), freshStartCost(ctx, role, params.task, model));
			const withHint = (text: string) => (hint ? `${text}\n${hint}` : text);
			let queued = false;
			const launch = async (summary?: string, cancelled?: AbortSignal) => {
				if (cancelled?.aborted) return false;
				const files = path.join(getAgentDir(), "pi-context", randomUUID());
				if (source) copySession(source.files, files, Boolean(source.model));
				const tree = role.writes && checkout ? await createWorktree(home, path.join(getAgentDir(), "pi-context", WORKTREES), name, params).catch((error: unknown) => {
					fs.rmSync(files, { recursive: true, force: true });
					throw error;
				}) : undefined;
				if (cancelled?.aborted) {
					if (tree) await dropIfClean(tree);
					return false;
				}
				const placed = { worktree: tree?.path, branch: tree?.branch, tree };
				if (tooLarge) registry.update(runId, placed);
				else registry.start({ id: runId, name, role: role.name, ...(source && { from: source.from ?? source.name, cacheKey: cacheKeyOf(files) }), ...((params as { [STUB_BUILD]?: true })[STUB_BUILD] && { stub: true }), model, state: "running", task: params.task!, ...placed, target, cwd: ctx.cwd, startedAt: Date.now() });
				const message = `${worktreeLine(tree, role.writes ? home : undefined)}${summary ? `Summary of the session you fork from:\n${summary}\n\n` : ""}Task: ${withNamedRefs(ctx.sessionManager.getBranch(), params.task!, source || tooLarge || params.model ? [] : entries)}`;
				const immediate = skipsQueue(source?.id);
				const queued = slots.full && !immediate;
				startRun(ctx, { id: runId, name, ref, role, tree, target, model, files, mode: tooLarge || params.model !== undefined || STUB_SOURCE in params ? "cold" : source ? "from" : "warm" }, { entries, message, resume: Boolean(source) }, immediate);
				return queued;
			};
			if (tooLarge) {
				signal?.throwIfAborted();
				registry.start({ id: runId, name, role: role.name, model, state: "running", task: params.task, target, cwd: ctx.cwd, startedAt: Date.now() });
				const cancelled = background.track(runId);
				const cancelOnAbort = () => void background.cancelRun(runId);
				signal?.addEventListener("abort", cancelOnAbort, { once: true });
				const onFail = (error: unknown) => !cancelled.aborted && background.finish(ctx, runId, { state: "failed" }, error instanceof Error ? error.message : String(error));
				void summaryOf(ctx, entries).then((summary) => launch(summary, cancelled)).catch(onFail).finally(() => signal?.removeEventListener("abort", cancelOnAbort));
			} else queued = await launch();
			return { content: [{ type: "text", text: withHint(`${queued ? "queued" : "started"} ${cold ?? `fork ${name}`} (background)${queued ? ": starts when a running fork finishes" : ""}`) }], details: { name, runId } };
		},
	});
	/** Starts a cold worker as a copy of the stub shared by the cold workers of its model, effort, role, directory and prompt files. The first worker without one builds it under a lock file, and the others, in any session, wait for it to be published. */
	const coldTool = {
		...forkTool,
		async execute(toolCallId: string, params: Static<typeof forkParams>, signal: AbortSignal | undefined, onUpdate: Parameters<typeof forkTool.execute>[3], ctx: Parameters<typeof forkTool.execute>[4]): Promise<AgentToolResult<unknown>> {
			if (process.env.PI_CONTEXT_CHILD || params.model === undefined || params.task === undefined || params.from !== undefined || params.shared !== undefined || params.sharedFiles !== undefined || params.tasks !== undefined || params.branch !== undefined || params.base !== undefined) return forkTool.execute(toolCallId, params, signal, onUpdate, ctx);
			const model = resolveModel(params.model);
			const role = ROLES[params.role ?? "reader"];
			const hash = coldStubHash(role, model, path.resolve(ctx.cwd, expandHome(params.target ?? ".")), describeMain(pi, ctx, role));
			const stub = `stub-${hash}`;
			const dir = path.join(stubsDir(), hash);
			const lock = `${dir}.lock`;
			const child = { name: params.name ?? `fork-${randomUUID().slice(0, 6)}`, task: params.task };
			const common = { role: params.role, target: params.target };
			const source: Run = { id: hash, name: stub, role: role.name, state: "done", task: "", model, files: dir, cwd: ctx.cwd, startedAt: 0 };
			const startChild = (task: ForkTask) => forkTool.execute(toolCallId, { ...common, ...task, [STUB_SOURCE]: source } as Static<typeof forkParams>, signal, onUpdate, ctx);
			const labelled = (text: string) => ({ content: [{ type: "text" as const, text: text.replace(/^[^\n]*/, `started ${coldLabel(child.name, params.model!, model)} (background)`) }], details: { name: child.name } });
			sweepFinished();
			if (fs.existsSync(dir)) return labelled(textOf(await startChild(child)));
			let started = "";
			if (lockStub(lock)) {
				if (fs.existsSync(dir)) {
					fs.rmSync(lock, { force: true });
					return labelled(textOf(await startChild(child)));
				}
				try {
					const result = await forkTool.execute(toolCallId, { ...common, name: stub, model: params.model, task: stubTask(COLD_STUB_TEXT), [STUB_BUILD]: true } as Static<typeof forkParams>, signal, onUpdate, ctx);
					const stubId = (result.details as { runId: string }).runId;
					started = textOf(result);
					const stopWatching = registry.onChange((run) => {
						if (run.id !== stubId || isLive(run)) return;
						stopWatching();
						try {
							if (run.state === "done" && run.files) publishStub(run.files, dir);
						} catch (error) {
							report(ctx, error);
						} finally {
							fs.rmSync(lock, { force: true });
						}
					});
				} catch (error) {
					fs.rmSync(lock, { force: true });
					throw error;
				}
			}
			void awaitStub(dir, lock).then((ready) => (ready ? startChild(child) : Promise.reject(new Error(`stub ${stub} did not finish: its task did not start`)))).catch((error) => failTask(ctx, params.role, child, error));
			return labelled(`${started}\n${child.name} starts when ${stub} finishes`);
		},
	};
	pi.registerTool(coldTool);
	/** Restarts a lost run on its own session and worktree. */
	async function resumeRun(ctx: ExtensionToolContext, run: Run & { files: string }, callId: string, reloaded = false) {
		assertMayStart(ROLES[run.role as keyof typeof ROLES]);
		if (run.tree) await restoreWorktree(run.tree);
		const { queued } = run;
		registry.update(run.id, { state: "running", endedAt: undefined, endedBy: undefined, queued: undefined });
		const message = queued?.message ?? `${worktreeLine(run.tree)}Your session stopped before you finished. Continue the task from where you left off, and end by calling reply.`;
		const delegate = queued ? { entries: JSON.parse(readText(path.join(run.files, QUEUED_ENTRIES)) ?? "[]") as SessionEntry[], message, resume: queued.resume } : { message, resume: true };
		startRun(ctx, { id: run.id, name: run.name, ref: `rc-fork-${run.name}-${callId}`, role: ROLES[run.role as keyof typeof ROLES], tree: run.tree, target: run.target, model: run.model, files: run.files, reloaded, mode: queued?.mode ?? "resume" }, delegate);
	}

	/** Gives a finished run a new task on its own session, model and role, in the background. */
	async function continueRun(ctx: ExtensionToolContext, name: string, task: string, toolCallId: string) {
		sweepFinished();
		const run = finishedRun(registry.all(), name);
		const context = run.context ?? 0;
		if (context > WARM_FORK_MAX_TOKENS) throw new Error(`fork ${run.name} holds ~${thousands(context)} tokens, over ${thousands(WARM_FORK_MAX_TOKENS)}: start a fresh fork instead`);
		assertMayStart(ROLES[run.role as keyof typeof ROLES]);
		registry.update(run.id, { state: "running" });
		const tree = await (async () => {
			await background.ended(run.id);
			return run.tree && (await resumeWorktree(run.tree, path.join(getAgentDir(), "pi-context", WORKTREES), run.name));
		})().catch((error: unknown) => {
			registry.update(run.id, { state: run.state });
			throw error;
		});
		registry.update(run.id, { state: "running", task, tree, worktree: tree?.path, branch: tree?.branch, startedAt: Date.now(), endedAt: undefined, endedBy: undefined, outcome: undefined, notify: undefined, next: undefined });
		const rewind = context > RESUME_REWIND_TOKENS ? `Your context is ~${thousands(context)} tokens. Before this task, checkpoint rewind the finished work of earlier tasks into a summary.\n` : "";
		const message = `${worktreeLine(tree)}${rewind}Task: ${withNamedRefs(ctx.sessionManager.getBranch(), task)}`;
		startRun(ctx, { id: run.id, name: run.name, ref: `rc-fork-${run.name}-${toolCallId}`, role: ROLES[run.role as keyof typeof ROLES], tree, target: run.target ?? run.cwd, model: run.model, files: run.files, mode: "resume" }, { message, resume: true });
		return { content: [{ type: "text" as const, text: `continued fork ${run.name} (background)` }], details: { name: run.name, runId: run.id } };
	}

	pi.registerTool({
		name: "fork_cancel",
		label: "Fork cancel",
		description: "Stop a live background fork by name, or drop the task fork_resume queued for it first. A writer's worktree stays where it is.",
		promptSnippet: "Stop a live background fork",
		parameters: Type.Object({ name: Type.String({ description: "Name of the background fork" }) }),
		async execute(toolCallId, params, _signal, _onUpdate, ctx) {
			recordMainTools(ctx, toolCallId);
			assertMayFork();
			const queued = registry.live().find((live) => !live.stub && live.name === params.name && live.next !== undefined);
			if (queued) {
				const { next } = queued;
				registry.update(queued.id, { next: undefined });
				return { content: [{ type: "text", text: `dropped the queued task of fork ${queued.name}: ${next}` }], details: { name: queued.name } };
			}
			const run = background.cancel(params.name);
			if (!run) throw new Error(`no live background fork ${params.name}`);
			return { content: [{ type: "text", text: `cancelled fork ${run.name}${run.worktree ? ` (worktree ${run.worktree} kept)` : ""}` }], details: { name: run.name } };
		},
	});
	pi.registerTool({
		name: "fork_resume",
		label: "Fork resume",
		description:
			"Without task, restart a background fork that a reload, a crash or the end of the session stopped, on its own session and worktree. With task, give a finished fork (done, found-it, blocked, failed or cancelled), warm or cold, a new task on its own session, model and role: a reader works in its old directory, a writer in a new worktree from the current branch of its checkout, or its kept one. Both run in the background. With task on a fork that is still running, queue one task, which the fork starts after it replies done or found-it. fork_cancel drops the queued task.",
		promptSnippet: "Resume a lost background fork, give a finished fork a new task, or queue a task for a running fork",
		promptGuidelines: [
			"Use fork_resume with task instead of fork when a finished fork of the same role and directory already holds the context the task needs, and its prompt cache is still warm: the fork tool's result names such a fork.",
		],
		parameters: Type.Object({
			name: Type.String({ description: "Name of the lost, finished or running fork" }),
			task: Type.Optional(Type.String({ description: "A new task for a finished fork, or one a running fork starts after it replies. Without it, a lost fork continues its own task" })),
		}),
		async execute(toolCallId, params, _signal, _onUpdate, ctx) {
			recordMainTools(ctx, toolCallId);
			assertMayFork();
			const running = params.task !== undefined && registry.live().find((live) => !live.stub && live.name === params.name);
			if (running && params.task !== undefined) {
				if (running.next !== undefined) throw new Error(`a task is already queued for fork ${running.name}: ${running.next}. Drop it with fork_cancel first`);
				registry.update(running.id, { next: params.task });
				return { content: [{ type: "text", text: `queued for fork ${running.name} (background): ${params.task} starts after it replies` }], details: { name: running.name, runId: running.id, queued: true } };
			}
			if (params.task !== undefined) return continueRun(ctx, params.name, params.task, toolCallId);
			const resumable = registry.all().filter(canResume);
			const run = resumable.filter((candidate) => candidate.name === params.name).at(-1);
			if (!run?.files) throw new Error(`no lost fork ${params.name} to resume. Resumable: ${resumable.map((candidate) => candidate.name).join(", ") || "none"}`);
			await resumeRun(ctx, { ...run, files: run.files }, toolCallId);
			return { content: [{ type: "text", text: `resumed fork ${run.name} (background)` }], details: { name: run.name, runId: run.id } };
		},
	});
	pi.registerTool({
		name: "fork_steer",
		label: "Fork steer",
		description: "Send a message to a live background fork. It reaches the fork after its current tool calls, before its next model call. A finished fork instead resumes in the background with the message as its new task.",
		promptSnippet: "Steer a live background fork, or resume a finished one",
		parameters: Type.Object({ name: Type.String({ description: "Name of the background fork" }), message: Type.String({ description: "What the fork should do differently or also do" }) }),
		async execute(toolCallId, params, _signal, _onUpdate, ctx) {
			recordMainTools(ctx, toolCallId);
			assertMayFork();
			const isLiveFork = registry.live().some((run) => !run.stub && run.name === params.name);
			if (!isLiveFork && registry.all().some((run) => run.name === params.name && canContinue(run))) return continueRun(ctx, params.name, params.message, toolCallId);
			await background.steer(params.name, isLiveFork ? withNamedRefs(ctx.sessionManager.getBranch(), params.message) : params.message);
			return { content: [{ type: "text", text: `steered fork ${params.name}` }], details: { name: params.name } };
		},
	});

	pi.on("session_shutdown", () => recordMainTools(undefined));
	pi.on("session_start", async (event, ctx) => {
		if ((process.env.PI_CONTEXT_CHILD && !isTeam()) || event.reason !== "reload" || !reloadRequested()) return;
		const resumed: string[] = [];
		for (const run of registry.all().filter((candidate) => isOwnRun(candidate) && candidate.endedBy === "reload" && canResume(candidate))) {
			await resumeRun(ctx as ExtensionToolContext, { ...run, files: run.files! }, `reload-${run.id}`, true);
			resumed.push(run.name);
		}
		if (resumed.length) pi.sendMessage({ customType: RESULTS_TYPE, content: `resumed forks: ${resumed.join(", ")}`, display: true }, { deliverAs: "nextTurn" });
	});
}
