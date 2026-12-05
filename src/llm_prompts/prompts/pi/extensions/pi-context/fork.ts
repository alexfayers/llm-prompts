// Adds the fork tool, which runs a delegate on a copy of this session that shares its prompt cache, or a cold worker on a cheaper model. A writer works in a git worktree and lands its commits through the merge queue. fork_resume with role writer turns a finished reader into a writer.
// Config: llmPrompts.forks in pi settings: mcpProxy (unset: a fork uses main's MCP servers, except a warm fork a reload resumed, which starts its own; true: always main's; false: a warm fork starts its own), privateNames (regex of names a writer's commits may not land with), memoryMax and cpuQuota (systemd limits of one fork and its processes, defaulting to a quarter of the host's memory and half its cores), readMcp (array of {tool, argsMatch?}: extra MCP tools, as globs, a delegate may call when each argsMatch regex matches the whole of that string argument), checkInMinutes and checkInTurns (see background.ts)
// Config: agent-role-variants.json in the pi agent directory, written by llm-prompts install (the models and efforts per role that the fork tool's agent param picks from)
// Config: pi-context/forks.json in the pi agent directory, written by llm-prompts install from `max_live` under `[forks]` in config.toml (most forks that run at once, default 10: more wait in a queue), and `maxWork` from `max_in_flight` under `[work]` (most user asks in progress at once in one session, default 3)
// Env: PI_CONTEXT_CHILD (set in a delegate, which cannot fork unless its role is team), PI_CONTEXT_ROLE, PI_CONTEXT_RUN_ID and PI_CONTEXT_FORK_MODE (set for a delegate: warm, cold, from or resume), PI_CONTEXT_WORKTREE (set for a writer: its worktree, for hooks that resolve the session repo), PI_CONTEXT_MEMBERS_FILE (set for a team: the file where its registry writes its members' state), PI_CONTEXT_SLOTS_DIR (the fork slot files the root session and its delegates share, so the fork limit counts every delegate in the tree), PI_CACHE_RETENTION (set to short for a delegate other than a team, so its prompt cache lives five minutes)
import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import type { Usage } from "@earendil-works/pi-ai";
import { buildSessionContext, defineTool, formatSkillsForPrompt, generateSummaryWithUsage, getAgentDir, loadProjectContextFiles, loadSkills, type AgentToolResult, type ExtensionAPI, type ExtensionContext, type ExtensionToolContext, type SessionEntry } from "@earendil-works/pi-coding-agent";
import { Type, type Static } from "typebox";
import { parseOutcome, projectResult } from "./outcome.ts";
import { replyText } from "./reply.ts";
import { Background, RESULTS_TYPE, sharedSlotsDir, Slots, TEAM_LIMIT_ERROR } from "./background.ts";
import { describeMain, LEAD_PREFIX_FILE, narrowBridge, readBridgeConfig, serveBridge, STUB_PREFIX_FILE, writeLeadPrefix, type BridgeConfig, type BridgeOptions, type MainDescription } from "./bridge.ts";
import { createWorktree, dropIfClean, gitOut, land, restoreWorktree, resumeWorktree, type Event, type Landing, type Worktree } from "./merge.ts";
import { checkReadMcp, COLD_CARD, declaredRole, delegateRulesFile, expandHome, forwardCall, isTeam, readHandshake, readOnlyMcp, ROLES, withReadMcp, WRITER_RULES, type ReadMcp, type Role } from "./roles.ts";
import { findModel, tokens } from "./live-view.ts";
import { autoResumes, cacheLeftMs, cacheRetentionOf, cacheText, canResume, claimStart, queueNote, FINISHED, isLive, mainToolsContext, MEMBERS_FILE, recordMainTools, registryOf, runsElsewhere, sessionFileOf, slotDeadline, type ForkMode, type Registry, type Run, type RunState } from "./registry.ts";
import type { ForkLimits } from "./cap.ts";
import { RpcChild, type Turn, type UiAnswer, type UiRequest } from "./runner.ts";
import { retainSession } from "./usage-sessions.ts";
import { branchOf } from "./branch.ts";
import { afkScaled } from "./afk-state.ts";
import { installedValue } from "./installed.ts";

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

type RoleVariants = Record<string, Record<string, { model: string; efforts: Record<string, string> }>>;

const listed = (names: string[]) => names.join(", ");

/** The agent type, model and role an `agent` value (`role`, `role@alias` or `role@alias:effort`) names, from the installed `agent-role-variants.json` and the role's installed agent file. */
export function resolveAgent(agent: string, agentDir = getAgentDir()): { name: string; model: string; role: "reader" | "writer" } {
	let variants: RoleVariants;
	try {
		variants = JSON.parse(fs.readFileSync(path.join(agentDir, "agent-role-variants.json"), "utf8"));
	} catch {
		throw new Error("agent needs agent-role-variants.json in the pi agent directory, which is missing or unreadable: run llm-prompts update");
	}
	const [spec, effort] = agent.split(":", 2);
	const [name, alias] = spec.split("@", 2);
	const aliases = variants[name];
	if (!aliases) throw new Error(`unknown agent ${name}: use one of ${listed(Object.keys(variants))}`);
	const variant = aliases[alias ?? Object.keys(aliases)[0]];
	if (!variant) throw new Error(`unknown alias ${alias} for ${name}: use one of ${listed(Object.keys(aliases))}`);
	const thinking = variant.efforts[effort ?? Object.keys(variant.efforts)[0]];
	if (!thinking) throw new Error(`unknown effort ${effort} for ${spec}: use one of ${listed(Object.keys(variant.efforts))}`);
	let source: string;
	try {
		source = fs.readFileSync(path.join(agentDir, "agents", `${name}.md`), "utf8");
	} catch {
		throw new Error(`agent ${name} needs agents/${name}.md in the pi agent directory, which is missing or unreadable: run llm-prompts update`);
	}
	const excluded = /^excludeTools:(.*)$/m.exec(source);
	if (!excluded) throw new Error(`agent ${name} needs an excludeTools line in agents/${name}.md: run llm-prompts update`);
	return { name, model: `${variant.model}:${thinking}`, role: excluded[1].includes('"write"') ? "reader" : "writer" };
}

/** A warm fork copies the session, so one over this many tokens of context starts cold with a summary instead. */
export const WARM_FORK_MAX_TOKENS = 150_000;

/** A fork given a new task past this many tokens of context is asked to rewind its earlier tasks first. */
const RESUME_REWIND_TOKENS = 80_000;

const thousands = (count: number) => `${Math.round(count / 1000)}K`;

export type Summarize = (ctx: ExtensionContext, entries: SessionEntry[], onUsage?: (usage: Usage) => void) => Promise<string>;

/** The file in a fork's run directory that holds the usage of the summary call it started with. */
export const SUMMARY_USAGE_FILE = "summary-usage.json";

/** Summarises the session entries with main's model, and passes the call's usage to `onUsage`. */
export const summarizeSession: Summarize = async (ctx, entries, onUsage) => {
	const { model } = ctx;
	if (!model) throw new Error("Cannot summarize without a model.");
	const { text, usage } = await generateSummaryWithUsage(buildSessionContext(entries).messages, model, undefined, undefined, undefined, undefined, undefined, undefined, undefined, (model, context, options) => ctx.modelRegistry.streamSimple(model, context, options));
	if (usage) onUsage?.(usage);
	return text;
};

export function coldLabel(name: string, model: string, resolved: string): string {
	return `cold worker ${name} on ${model === resolved ? model : `${model} = ${resolved}`} (no shared context)`;
}

export type ColdOptions = { model: string; sessionDir: string; cardFile: string; skillsDir: string; session?: string };

/** The arguments of a cold worker: a fresh session, or `session` to continue, on its own model with only the role's skills, the cold card in its system prompt and no MCP servers of its own. */
export function coldArgs(role: Role, { model, sessionDir, cardFile, skillsDir, session }: ColdOptions): string[] {
	const skills = role.skills.flatMap((skill) => ["--skill", path.join(skillsDir, skill)]);
	return ["--mode", "rpc", ...(session ? ["--session", session] : ["--session-dir", sessionDir]), "--model", model, "--no-skills", ...skills, "--append-system-prompt", cardFile, "--no-mcp"];
}

const FINISHED_MARK = "finished";
const STUB_SUFFIX = 'That is all the shared context. Once you have read it, call reply with {"outcome":"done","ref":""} and stop. Your specific task arrives next.';
/** The conversation a queued fork was called with, kept in its files so a resume starts it from that point. */
const QUEUED_ENTRIES = "queued-entries.json";

const DEFAULT_MAX_LIVE = 10, DEFAULT_MAX_WORK = 3;

/** Whether a warm fork runs its MCP calls in main: unless `mcpProxy` is false, and, when it is unset, not after a reload, because main runs no MCP call until it next runs a tool. */
const proxiesMcp = (mcpProxy: boolean | undefined, reloaded = false) => mcpProxy ?? !reloaded;

type ForkSettings = { mcpProxy?: boolean; privateNames?: string; readMcp?: unknown } & ForkLimits;

/** The `llmPrompts.forks` object of pi's settings. */
const rawForkSettings = (pi: ExtensionAPI) => ((pi.getSettings?.() as { llmPrompts?: { forks?: object } } | undefined)?.llmPrompts?.forks ?? {}) as ForkSettings;

/** The most forks that run at once, scaled by `afkFactor` of the installed `pi-context/forks.json` while a session is AFK: `maxLive` of that file when it is a positive integer, else the default. */
export const maxLive = (agentDir = getAgentDir()) => afkScaled(installedLimit("maxLive", DEFAULT_MAX_LIVE, agentDir), installedValue("afkFactor", agentDir), agentDir);

/** The most user asks in progress at once in one session: `maxWork` of the installed `pi-context/forks.json` when it is a positive integer, else the default. */
export const maxWork = (agentDir = getAgentDir()) => installedLimit("maxWork", DEFAULT_MAX_WORK, agentDir);

function installedLimit(key: string, fallback: number, agentDir: string): number {
	const limit = installedValue(key, agentDir);
	return Number.isInteger(limit) && (limit as number) > 0 ? (limit as number) : fallback;
}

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
/** How long a stub lock lasts without a refresh before another build may take it. */
export const STUB_LOCK = { staleMs: 5 * 60_000 };
const STUB_POLL_MS = 100;
const stubsDir = () => path.join(getAgentDir(), "pi-context", STUBS);
/** Names the published stub a child copies, which no `from` can name. */
const STUB_SOURCE = Symbol("stubSource");
/** Marks the run that builds a stub, which no public fork control reaches. */
const STUB_BUILD = Symbol("stubBuild");
/** The agent type a cold worker started as, which the run records for the views. */
const AGENT_TYPE = Symbol("agentType");

/** The files a cold worker of `role` in `dir` reads into its prompt: the context files pi loads for `dir`, with the agent dir's AGENTS.md replaced by its delegate rules as the worker does, and the SYSTEM.md and APPEND_SYSTEM.md files. */
function promptInputs(role: Role, dir: string): [string, string | undefined][] {
	const agentDir = getAgentDir();
	const rules = path.resolve(agentDir, "AGENTS.md");
	const rulesFile = delegateRulesFile(role.name, agentDir);
	const delegateRules = rulesFile && readText(rulesFile);
	const context = loadProjectContextFiles({ cwd: dir, agentDir }).map(({ path: file, content }): [string, string | undefined] => [file, path.resolve(file) === rules ? (delegateRules ?? content) : content]);
	const system = ["SYSTEM.md", "APPEND_SYSTEM.md"].flatMap((name) => [path.join(dir, ".pi", name), path.join(agentDir, name)]).map((file): [string, string | undefined] => [file, readText(file)]);
	return [...context, ...system];
}

/** The name, description and path of the role's skills, as pi puts them into the worker's prompt. */
const skillPrompt = (role: Role, dir: string): string => {
	const agentDir = getAgentDir();
	return formatSkillsForPrompt(loadSkills({ cwd: dir, agentDir, skillPaths: role.skills.map((skill) => path.join(agentDir, "skills", skill)), includeDefaults: false }).skills);
};

/** The role a stub is built as: a team's own, else a reader's, so readers and writers share one stub. */
const stubRole = (role: Role): Role => (role.name === "team" ? role : ROLES.reader);

/** The hash that names the stub for a cold worker: it changes with the model and effort, stub role, skills, directory and the prompt files, so a changed prompt builds a new stub. */
const coldStubHash = (role: Role, model: string, dir: string, mcp: MainDescription): string =>
	createHash("sha256").update(JSON.stringify([model, role.name, COLD_CARD, role.skills, dir, promptInputs(role, dir), skillPrompt(role, dir), mcp.tools.map(({ name }) => name), mcp.section])).digest("hex").slice(0, 16);

/** Takes the lock file and returns the owner token written into it, or undefined while another build holds it. Shortcut: two processes that both find a stale lock may both build, and the atomic publish keeps one stub, upgrade when builds run long enough to matter. */
function lockStub(lock: string): string | undefined {
	fs.mkdirSync(path.dirname(lock), { recursive: true });
	for (let attempt = 0; attempt < 2; attempt++) {
		try {
			const token = randomUUID();
			const fd = fs.openSync(lock, "wx");
			fs.writeSync(fd, token);
			fs.closeSync(fd);
			return token;
		} catch (error) {
			if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
			const taken = fs.statSync(lock, { throwIfNoEntry: false });
			if (taken && Date.now() - taken.mtimeMs <= STUB_LOCK.staleMs) return undefined;
			fs.rmSync(lock, { force: true });
		}
	}
	return undefined;
}

/** Waits until the stub is published, or false once its lock is gone or stale without it, checking the stub once more as the build may publish it just before it unlocks. */
async function awaitStub(dir: string, lock: string): Promise<boolean> {
	while (!fs.existsSync(dir)) {
		const taken = fs.statSync(lock, { throwIfNoEntry: false });
		if (!taken || Date.now() - taken.mtimeMs > STUB_LOCK.staleMs) return fs.existsSync(dir);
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
	/** Starts without naming the role: a stub that cold workers of every role copy. */
	stub?: boolean;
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
export async function runDelegate(pi: ExtensionAPI, ctx: ExtensionToolContext, { role, mode, name, entries = [], message, signal, command, runId = newRunId(), model, mcp, forward, worktree, repo, cwd, files = path.join(getAgentDir(), "pi-context", randomUUID()), resume, stub, keep, continuable, onChild, onWarmup, onTurn }: DelegateOptions): Promise<Turn & Pick<Run, "lastRequestAt" | "context">> {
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
		const main = bridge && describeMain(pi, ctx, model ? (role.name === "team" ? allowed : declaredRole(role)) : undefined, readBridgeConfig(handshake)?.tools);
		const route = main && bridge ? { ...main, socket: bridge.socket } : forward && narrowBridge(forward, allowed);
		fs.writeFileSync(handshake, JSON.stringify({ role: role.name, ...(stub && { stub }), worktree, repo, inherited, ...(!model && warm), ...(model && started && { billedFrom: started.billedFrom, cacheKey: started.cacheKey }), readMcp, bridge: route, section: started ? started.section : (main || describeMain(pi, ctx)).section }), { mode: 0o600 });
		if (model) fs.writeFileSync(cardFile, COLD_CARD, { mode: 0o600 });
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
			env: { ...process.env, PI_CONTEXT_CHILD: handshake, PI_CONTEXT_ROLE: role.name, PI_CONTEXT_RUN_ID: runId, PI_CONTEXT_FORK_MODE: mode, PI_CONTEXT_WORKTREE: worktree, PI_SUBAGENT_PARENT_SESSION: permissionParent(ctx), PI_CONTEXT_MEMBERS_FILE: role.name === "team" ? path.join(files, MEMBERS_FILE) : "", PI_CONTEXT_SLOTS_DIR: sharedSlotsDir(), PI_CACHE_RETENTION: cacheRetentionOf(role.name) },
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
		if (model && !session) warmed = await warmUp(JSON.stringify([model, stubRole(role).name, stubRole(role).skills, childCwd, main ?? route]), onWarmup, signal);
		const roleChanged = started !== undefined && !started.stub && started.role.name !== role.name;
		const announced = mode === "cold" || roleChanged;
		const roleChange = roleChanged ? `Your role is now ${role.name}. Earlier role instructions no longer apply.` : "";
		const coldWriter = model && role.name === "writer";
		const where = coldWriter && worktree ? `You work in your worktree ${worktree}, not in the directory your system prompt names.` : "";
		const intro = stub ? undefined : !model && !resume ? role.card : announced ? [roleChange, role.duty, where, coldWriter && readText(path.join(agentDir, WRITER_RULES))].filter(Boolean).join("\n\n") : undefined;
		const turn = await child.prompt(intro ? `${intro}\n\n${message}` : message);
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

/** Throws when a delegate starts a team, so a team's members cannot fork, or when the cap leaves a team no slot for a member. */
function assertMayStart(role: Role) {
	if (role.name === "team" && process.env.PI_CONTEXT_CHILD) throw new Error("A team cannot start a team.");
	if (role.name === "team" && maxLive() < 2) throw new Error(TEAM_LIMIT_ERROR);
}

/** The directory a fork of this session works in by default: a team's own worktree, which a warm team's process does not start in. */
const homeOf = (ctx: Pick<ExtensionContext, "cwd">) => (isTeam() && process.env.PI_CONTEXT_WORKTREE) || ctx.cwd;

/** Throws when a team's writer without its own branch would work outside the team's worktree. */
function assertInside(base: string, dir: string) {
	const relative = path.relative(fs.realpathSync(base), fs.realpathSync(dir));
	if (relative.startsWith("..") || path.isAbsolute(relative)) throw new Error(`a team's writer may work outside the team's worktree ${base} only with branch, which it pushes, not in ${dir}`);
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
/** The run `fork_steer` reaches by `name`: its first live fork, else its newest finished one it can continue. */
export const steerTarget = (registry: Registry, name: string): Run | undefined => registry.live().find((run) => !run.stub && run.name === name) ?? registry.all().filter((run) => run.name === name && canContinue(run)).at(-1);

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

type Price = { input: number; cacheRead: number; cacheWrite: number };
/** The prices of a cold worker's model, or of the session's model for a warm fork. Undefined where the registry does not know them. */
const priceOf = (ctx: ExtensionContext, model?: string): Price | undefined => (model ? findModel(model, ctx.modelRegistry)?.cost : ctx.model?.cost);

/** The prices of the model a finished run resumes on: a cold worker's, or the one a warm fork's handshake saved. */
const savedPrice = (ctx: ExtensionContext, run: Run): Price | undefined => {
	const model = run.model ?? (run.files ? readHandshake(path.join(run.files, "handshake.json"))?.model : undefined);
	return model ? priceOf(ctx, model) : undefined;
};

/** Dollars per million tokens of a cache read. A cache read price of 0 means reads bill at the input price. */
const readPrice = (price: Price) => price.cacheRead || price.input;
/** Dollars per million tokens of a cache write. A cache write price of 0 means writes bill at the input price. */
const writePrice = (price: Price) => price.cacheWrite || price.input;

/** Tokens a cold fork starts with, measured: its prompt, the summary and the task. */
const COLD_START_TOKENS = 35_000;
/** Follow-up calls a fork makes after its start, measured per role. */
const FOLLOW_UP_CALLS = { reader: 1, writer: 5 };

/** What a fork of `role` costs in dollars over its life, warm on a `context` copy or cold with a summary: the cold side pays a summary call over `context`, then each follow-up call reads the side's context from the cache. Undefined without prices.
 * shortcut: warm assumes main's cache is warm, so a lapsed cache favours cold more than this prices, upgrade when the cache time left is known here. */
export function startCosts(price: Price | undefined, context: number, writes: boolean): { warm: number; cold: number } | undefined {
	if (!price) return undefined;
	const calls = FOLLOW_UP_CALLS[writes ? "writer" : "reader"];
	const [read, write] = [readPrice(price), writePrice(price)];
	const millionTokensCost = (tokensTimesPrice: number) => tokensTimesPrice / PER_MILLION_TOKENS;
	return {
		warm: millionTokensCost(context * read * (1 + calls)),
		cold: millionTokensCost(context * write + COLD_START_TOKENS * (write + calls * read)),
	};
}

/** What a fresh fork on `model` would pay to start, in dollars. Without `model`, the cheaper of reading a warm copy and writing a cold summary's start; with one, a cold worker writes its card and task uncached. Undefined without the model's prices. */
function freshStartCost(ctx: ExtensionContext, role: Role, task: string, model?: string): number | undefined {
	const price = priceOf(ctx, model);
	if (!price) return undefined;
	if (!model) {
		const context = ctx.getContextUsage()?.tokens ?? 0;
		return (Math.min(context * readPrice(price), (context + COLD_START_TOKENS) * writePrice(price))) / PER_MILLION_TOKENS;
	}
	return (Math.ceil((COLD_CARD.length + role.duty.length + task.length) / CHARS_PER_TOKEN) * price.input) / PER_MILLION_TOKENS;
}

/** Lines naming every finished fork `fork_resume` would pick by name, of `role` in `dir`, with at most `WARM_FORK_MAX_TOKENS` of context, whose prompt cache is still warm and whose context costs less to read from the cache, at its own model's price, than `freshCost`, newest first, each with its context size and cache time left, or undefined. */
function cachedHint(runs: Run[], role: string, dir: string, priceOfRun: (run: Run) => Price | undefined, freshCost: number | undefined, now = Date.now()): string | undefined {
	if (freshCost === undefined) return undefined;
	const picked = new Map(runs.filter(canContinue).map((run) => [run.name, run]));
	const cached = [...picked.values()].filter((run) => {
		const price = priceOfRun(run);
		return run.role === role && (run.target ?? run.cwd) === dir && (run.context ?? 0) <= WARM_FORK_MAX_TOKENS && (cacheLeftMs(run, now) ?? 0) > 0 && price !== undefined && ((run.context ?? 0) * readPrice(price)) / PER_MILLION_TOKENS < freshCost;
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

/** Tells a writer where its commits land and that it must not name its own checkout or other worktrees, or that it writes in place in `dir`, which is not a git checkout. Empty for a reader. */
const worktreeLine = (tree?: Worktree, dir?: string) =>
	tree ? `Your worktree: ${tree.path}. ${tree.own ? `Your branch is ${tree.branch}, from ${tree.base}.` : `Your commits land on ${tree.branch} in ${tree.repo} when you finish.`} Do not name ${tree.repo} or other worktrees in commands.\n` : dir ? `${dir} is not a git checkout, so you have no worktree: write in place there. Nothing lands.\n` : "";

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
	function summaryOf(ctx: ExtensionContext, entries: SessionEntry[], onUsage: (usage: Usage) => void): Promise<string> {
		const key = `${ctx.sessionManager.getHeader()?.id}:${entries.at(-1)?.id}`;
		const running = summaries.get(key) ?? summarize(ctx, entries, onUsage).finally(() => summaries.delete(key));
		summaries.set(key, running);
		return running;
	}
	const slots = new Slots(maxLive);
	if (background.capacity) background.capacity.live = () => slots.live;

	/** Starts the delegate of a registered run in the background, which reports its end to `background`. */
	function startRun(ctx: ExtensionToolContext, run: { id: string; name: string; ref: string; role: Role; tree?: Worktree; target?: string; model?: string; files: string; reloaded?: boolean; mode: ForkMode }, delegate: Pick<DelegateOptions, "entries" | "message" | "resume" | "stub">) {
		const { id: runId, name, ref, tree } = run;
		const merged: { landing?: Landing; waited?: string } = {};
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
		if (slots.full(run.role.name === "team")) {
			fs.mkdirSync(run.files, { recursive: true, mode: 0o700 });
			fs.writeFileSync(path.join(run.files, QUEUED_ENTRIES), JSON.stringify(delegate.entries ?? []), { mode: 0o600 });
			registry.update(runId, { files: run.files, queued: { message: delegate.message, resume: Boolean(delegate.resume), mode: run.mode }, queuedAt: (run.reloaded && registry.get(runId)?.queuedAt) || Date.now() });
		}
		const running = slots.run(async () => { if (registry.get(runId)?.queued) { registry.update(runId, { queued: undefined, startedAt: Date.now() }); fs.rmSync(path.join(run.files, QUEUED_ENTRIES), { force: true }); } const start = await claimStart({ run: registry.get(runId), mode: run.mode, entries: delegate.entries, message: delegate.message, model: run.model, lead: () => ({ entries: seedEntries(branchOf(ctx.sessionManager), ""), tokens: ctx.getContextUsage()?.tokens ?? 0 }), warmCheaper: (tokens) => tokens <= WARM_FORK_MAX_TOKENS && !((costs) => costs && costs.cold < costs.warm)(startCosts(priceOf(ctx), tokens, run.role.writes)), coldModel: ctx.model && `${ctx.model.provider}/${ctx.model.id}:${pi.getThinkingLevel()}`, summarize: (entries) => summaryOf(ctx, entries, (usage) => { fs.mkdirSync(run.files, { recursive: true, mode: 0o700 }); fs.writeFileSync(path.join(run.files, SUMMARY_USAGE_FILE), JSON.stringify(usage), { mode: 0o600 }); }), coldMessage: (summary) => `${delegate.message.slice(0, delegate.message.indexOf("Task: "))}${summary ? `Summary of the session you fork from:\n${summary}\n\n` : ""}Task: ${withNamedRefs(branchOf(ctx.sessionManager), registry.get(runId)?.task ?? "", [])}` }); if (start.converted === "cold") registry.update(runId, { model: start.model }); merged.waited = registry.get(runId)?.queuedAt === undefined ? undefined : queueNote(registry.get(runId)?.queuedAt ?? Date.now(), Date.now(), start.converted); return runDelegate(pi, ctx, { role: run.role, name, ...delegate, ...start, signal: runSignal, command, runId, mcp, forward, worktree: tree?.path ?? (run.role.writes ? (run.target ?? homeOf(ctx)) : undefined), repo: tree?.repo, cwd: run.target, files: run.files, keep: () => registry.get(runId)?.state === "lost", continuable: true, onChild: (child) => background.attach(runId, child), onWarmup: (waiting) => background.view?.note(runId, waiting ? "waiting for cache" : undefined), onTurn }); }, runSignal, run.role.name === "team", slotDeadline(registry.get(runId), run.mode, registry.all()));
		background.follow(runId, running);
		const onEnd = async (turn: Awaited<typeof running>) => {
			const current = registry.get(runId);
			if (!current || !isLive(current) || runSignal.aborted) return;
			const end = { ...endOf(ref, turn, merged.landing), lastRequestAt: turn.lastRequestAt, context: turn.context };
			const text = turn.error ?? replyOf(turn);
			const { next } = current;
			const proceeds = end.state === "done" || end.state === "found-it";
			const merge = merged.landing && tree ? `[merge: ${describeLanding(merged.landing, tree)}]` : tree && (await dropIfClean(tree)) ? "[merge: worktree removed: clean]" : undefined;
			const kept = next !== undefined && !proceeds && `[queued task kept: ${next}]`;
			const note = [merged.waited, merge, kept].filter(Boolean).join(" ") || undefined;
			background.finish(ctx, runId, end, turn.error ?? turn.reply ?? text, note);
			const ended = registry.get(runId);
			if (!(ended?.stub && ended.state === "done")) pi.appendEntry("result-cap", { ref: end.ref, text: merged.landing?.state === "escalated" && tree ? `${text}\n[merge: ${describeLanding(merged.landing, tree, true)}]` : text });
			if (next !== undefined && proceeds) await continueRun(ctx, name, next, `next-${newRunId()}`, false, current.nextWork);
		};
		const onFail = async (error: unknown) => {
			if (registry.get(runId)?.state === "cancelled") fs.rmSync(path.join(run.files, QUEUED_ENTRIES), { force: true });
			if (registry.get(runId)?.state === "lost" || runSignal.aborted) return;
			if (registry.get(runId)?.queued) fs.rmSync(path.join(run.files, QUEUED_ENTRIES), { force: true });
			const removed = tree && (await dropIfClean(tree));
			background.finish(ctx, runId, { state: "failed", queued: undefined }, error instanceof Error ? error.message : String(error), removed ? "[merge: worktree removed: clean]" : undefined);
		};
		void running.then(onEnd, onFail).catch((error) => report(ctx, error));
	}

	type ForkTask = { name: string; task: string };
	const failTask = (ctx: ExtensionContext, role: string | undefined, { name, task }: ForkTask, error: unknown) => {
		const id = newRunId();
		registry.start({ id, name, role: role ?? "reader", state: "running", task, cwd: ctx.cwd, startedAt: Date.now() });
		background.finish(ctx, id, { state: "failed" }, error instanceof Error ? error.message : String(error));
	};

	const textOf = (result: AgentToolResult<unknown>) => result.content.map((block) => (block.type === "text" ? block.text : "")).join("\n");
	const forkParams = Type.Object({
		task: Type.String({ description: "What the delegate should find out or check" }),
		role: Type.Optional(Type.Union([Type.Literal("reader"), Type.Literal("writer"), Type.Literal("team")], { description: "reader (default) reads only, writer commits in its own worktree, team forks readers and writers as its members, can own one change through push and PR to merge, and reports once" })),
		name: Type.Optional(Type.String({ pattern: "^[a-z0-9-]{1,24}$", description: "Short name for the delegate" })),
		target: Type.Optional(Type.String({ description: "Path of another directory, git checkout or worktree to read or land in, instead of this session's" })),
		base: Type.Optional(Type.String({ description: "Writer or team only, with a new branch: the ref it starts from, such as origin/main. Default: the current branch" })),
		branch: Type.Optional(Type.String({ description: "Writer or team only: a branch for its worktree to start on, which it pushes instead of landing on the current branch. A branch already on origin, such as an open PR's, starts from its origin tip, without base" })),
		from: Type.Optional(Type.String({ pattern: "^[a-z0-9-]{1,24}$", description: "Name of a finished fork: run on a new copy of its session, at its model and effort, instead of on this session" })),
		model: Type.Optional(Type.String({ pattern: "^[A-Za-z0-9][\\w./:@-]*$", description: "Run as a cold worker on this model: provider/id (optionally :thinking) or a tier name such as sol or opus. Any model starts an empty session with no context and no prompt cache from you, so the task must be self-contained" })),
		agent: Type.Optional(Type.String({ pattern: "^[a-z][\\w-]*(@[\\w.-]+(:[\\w-]+)?)?$", description: "Run as a cold worker of this agent type: <role>, <role>@<alias> or <role>@<alias>:<effort>, such as worker or reasoner@opus:xhigh. It picks the model and, unless role is set, the role. A missing alias or effort is the first installed one. Not with model, from or mode" })),
		mode: Type.Optional(Type.Literal("cold", { description: "cold, without model or from: start cold on your model with a summary of this session instead of a copy" })),
		work: Type.Optional(Type.String({ description: "The key of the work ask this fork staffs, so the work tool counts the ask as staffed while the fork is live" })),
	});
	const forkTool = defineTool({
		name: "fork",
		label: "Fork",
		description:
			"Run a delegate on a copy of this session, so it knows everything you know and reuses the prompt cache. Give it one self-contained task. A reader (the default) only reads. A writer works in its own git worktree and its commits are rebased, tested and fast-forwarded onto the current branch. A writer can only work in its own worktree, so give each branch its own writer. With branch, and optionally base (a ref, default the current branch), the writer starts on that new branch from the base, or on a kept local branch the base contains. A branch already on origin without base continues from its origin tip, and the writer pushes back to it. A pushed branch lands by that push, unpushed commits escalate, and nothing lands on the current branch. Use it for one PR per writer. target points either role at another directory. A writer whose directory is not a git checkout writes in place, and nothing lands. It returns at once and the result arrives as a message when the delegate calls reply and the work has landed. from runs on a copy of a finished fork's session instead. A session over 150000 tokens of context starts the fork cold on the same model with a summary instead of a copy. A cold worker (model, no from) starts on a copy of a stub kept for its model, effort and role, which the first one builds.",
		promptSnippet: "Run a read-only or worktree-writing delegate on a copy of this session in the background",
		parameters: forkParams,
		async execute(toolCallId, params, signal, _onUpdate, ctx): Promise<AgentToolResult<unknown>> {
			recordMainTools(ctx, toolCallId);
			assertMayFork();
			if (!ctx.model) throw new Error("Cannot fork without a model.");
			sweepFinished();
			if (params.mode !== undefined && (params.model !== undefined || params.from !== undefined)) throw new Error(`mode cold starts on your model: drop ${params.model !== undefined ? "model" : "from"}`);
			if (params.from !== undefined && params.model !== undefined) throw new Error("from runs at the source's model and effort: drop model");
			if (params.from !== undefined) registry.unarchive(params.from);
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
			if (isTeam() && role.writes && params.branch === undefined) assertInside(base, home);
			const target = sameDir(home, ctx.cwd) ? undefined : home;
			const entries = seedEntries(branchOf(ctx.sessionManager), toolCallId);
			const mainTokens = ctx.getContextUsage()?.tokens ?? 0;
			const costs = !source && !params.model && params.mode === undefined ? startCosts(priceOf(ctx), mainTokens, role.writes) : undefined;
			const tooLarge = !source && !params.model && (params.mode === "cold" || mainTokens > WARM_FORK_MAX_TOKENS || (costs !== undefined && costs.cold < costs.warm));
			const model = source ? source.model : tooLarge ? `${ctx.model.provider}/${ctx.model.id}:${pi.getThinkingLevel()}` : params.model && resolveModel(params.model);
			const runId = newRunId();
			const ref = `rc-fork-${name}-${toolCallId}`;
			const cold = tooLarge ? `fork ${name} cold on ${model} with a summary${params.mode === "cold" ? "" : mainTokens > WARM_FORK_MAX_TOKENS ? `: context over ${WARM_FORK_MAX_TOKENS} tokens` : ": cheaper than a copy"}` : params.model && model ? coldLabel(name, params.model, model) : undefined;
			const hint = source ? undefined : cachedHint(registry.all(), role.name, target ?? ctx.cwd, (run) => savedPrice(ctx, run), freshStartCost(ctx, role, params.task, model));
			let [queued, busy] = [false, false];
			const launch = async (summary?: string, cancelled?: AbortSignal, summaryUsage?: Usage) => {
				if (cancelled?.aborted) return false;
				const files = path.join(getAgentDir(), "pi-context", randomUUID());
				if (source) copySession(source.files, files, Boolean(source.model));
				const tree = role.writes && checkout ? await createWorktree(home, path.join(getAgentDir(), "pi-context", WORKTREES), name, params).catch((error: unknown) => {
					fs.rmSync(files, { recursive: true, force: true });
					throw error;
				}) : undefined;
				if (cancelled?.aborted) {
					if (tree) await dropIfClean(tree);
					fs.rmSync(files, { recursive: true, force: true });
					return false;
				}
				if (summaryUsage) {
					fs.mkdirSync(files, { recursive: true, mode: 0o700 });
					fs.writeFileSync(path.join(files, SUMMARY_USAGE_FILE), JSON.stringify(summaryUsage), { mode: 0o600 });
				}
				const placed = { worktree: tree?.path, branch: tree?.branch, tree };
				if (tooLarge) registry.update(runId, placed);
				else registry.start({ id: runId, name, role: role.name, cacheRetention: cacheRetentionOf(role.name), ...(source && { from: source.from ?? source.name, cacheKey: cacheKeyOf(files) }), ...((params as { [STUB_BUILD]?: true })[STUB_BUILD] && { stub: true }), agent: (params as { [AGENT_TYPE]?: string })[AGENT_TYPE], model, state: "running", task: params.task, work: params.work, ...placed, target, cwd: ctx.cwd, startedAt: Date.now() });
				const message = `${worktreeLine(tree, role.writes ? home : undefined)}${summary ? `Summary of the session you fork from:\n${summary}\n\n` : ""}Task: ${withNamedRefs(branchOf(ctx.sessionManager), params.task, source || tooLarge || params.model ? [] : entries)}`;
				const queued = slots.full(role.name === "team");
				startRun(ctx, { id: runId, name, ref, role, tree, target, model, files, mode: tooLarge || params.model !== undefined || STUB_SOURCE in params ? "cold" : source ? "from" : "warm" }, { entries, message, resume: Boolean(source), stub: (params as { [STUB_BUILD]?: true })[STUB_BUILD] });
				return queued;
			};
			if (tooLarge) {
				signal?.throwIfAborted();
				busy = slots.full(role.name === "team");
				registry.start({ id: runId, name, role: role.name, cacheRetention: cacheRetentionOf(role.name), model, state: "running", task: params.task, work: params.work, target, cwd: ctx.cwd, startedAt: Date.now() });
				const cancelled = background.track(runId);
				const cancelOnAbort = () => void background.cancelRun(runId);
				signal?.addEventListener("abort", cancelOnAbort, { once: true });
				const onFail = (error: unknown) => !cancelled.aborted && background.finish(ctx, runId, { state: "failed" }, error instanceof Error ? error.message : String(error));
				let summaryUsage: Usage | undefined;
				void summaryOf(ctx, entries, (usage) => (summaryUsage = usage)).then((summary) => launch(summary, cancelled, summaryUsage)).catch(onFail).finally(() => signal?.removeEventListener("abort", cancelOnAbort));
			} else queued = await launch();
			return { content: [{ type: "text", text: [`${queued ? "queued" : "started"} ${cold ?? `fork ${name}`} (background)${queued ? ": starts when a running fork finishes" : busy ? ": no slot is free now, so it may wait for one once its summary is built" : ""}`, hint].filter(Boolean).join("\n") }], details: { name, runId } };
		},
	});
	/** Starts a cold worker as a copy of the stub shared by the cold workers of its model, effort, role, directory and prompt files. The first worker without one builds it under a lock file, and the others, in any session, wait for it to be published. */
	const coldTool = {
		...forkTool,
		async execute(toolCallId: string, params: Static<typeof forkParams>, signal: AbortSignal | undefined, onUpdate: Parameters<typeof forkTool.execute>[3], ctx: Parameters<typeof forkTool.execute>[4]): Promise<AgentToolResult<unknown>> {
			if (params.agent !== undefined) {
				const clash = (["model", "from", "mode"] as const).find((key) => params[key] !== undefined);
				if (clash) throw new Error(`agent picks the model: drop ${clash}`);
				const { agent, ...rest } = params;
				const picked = resolveAgent(agent);
				return coldTool.execute(toolCallId, { ...rest, model: picked.model, role: params.role ?? picked.role, [AGENT_TYPE]: picked.name } as Static<typeof forkParams>, signal, onUpdate, ctx);
			}
			if (process.env.PI_CONTEXT_CHILD || params.model === undefined || params.from !== undefined || params.mode !== undefined || params.branch !== undefined || params.base !== undefined) return forkTool.execute(toolCallId, params, signal, onUpdate, ctx);
			const model = resolveModel(params.model);
			const role = ROLES[params.role ?? "reader"];
			const hash = coldStubHash(stubRole(role), model, path.resolve(ctx.cwd, expandHome(params.target ?? ".")), describeMain(pi, ctx, declaredRole(role)));
			const stub = `stub-${hash}`;
			const dir = path.join(stubsDir(), hash);
			const lock = `${dir}.lock`;
			const child = { name: params.name ?? `fork-${randomUUID().slice(0, 6)}`, task: params.task };
			const common = { role: params.role, target: params.target, work: params.work };
			const source: Run = { id: hash, name: stub, role: role.name, state: "done", task: "", model, files: dir, cwd: ctx.cwd, startedAt: 0 };
			const startChild = (task: ForkTask) => forkTool.execute(toolCallId, { ...common, ...task, [STUB_SOURCE]: source, [AGENT_TYPE]: (params as { [AGENT_TYPE]?: string })[AGENT_TYPE] } as Static<typeof forkParams>, signal, onUpdate, ctx);
			const labelled = (text: string, verb = text.startsWith("queued ") ? "queued" : "started") => ({ content: [{ type: "text" as const, text: text.replace(/^[^\n]*/, (line) => `${verb} ${coldLabel(child.name, params.model!, model)} (background)${verb === "queued" ? (line.split("(background)")[1] ?? "") : ""}`) }], details: { name: child.name } });
			sweepFinished();
			if (fs.existsSync(dir)) return labelled(textOf(await startChild(child)));
			let started = "";
			const token = lockStub(lock);
			if (token) {
				if (fs.existsSync(dir)) {
					fs.rmSync(lock, { force: true });
					return labelled(textOf(await startChild(child)));
				}
				let stubId: string | undefined;
				let stopWatching = () => {};
				const unlock = () => {
					clearInterval(beat);
					stopWatching();
					if (readText(lock) === token) fs.rmSync(lock, { force: true });
				};
				/** Publishes the stub and unlocks once its run has ended, once only. */
				const settle = (run: Run | undefined) => {
					if (stubId === undefined || run?.id !== stubId || isLive(run)) return;
					stubId = undefined;
					try {
						if (run.state === "done" && run.files) publishStub(run.files, dir);
					} catch (error) {
						report(ctx, error);
					} finally {
						unlock();
					}
				};
				/** Keeps this build's lock fresh while it waits for a slot or runs, and settles a build whose end event was missed. */
				const beat = setInterval(() => {
					if (stubId !== undefined) settle(registry.get(stubId));
					try {
						if (readText(lock) === token) return fs.utimesSync(lock, new Date(), new Date());
					} catch {}
					clearInterval(beat);
				}, STUB_LOCK.staleMs / 5).unref();
				try {
					const result = await forkTool.execute(toolCallId, { ...common, role: stubRole(role).name, name: stub, model: params.model, task: stubTask(COLD_STUB_TEXT), [STUB_BUILD]: true } as Static<typeof forkParams>, signal, onUpdate, ctx);
					stubId = (result.details as { runId: string }).runId;
					started = textOf(result);
					stopWatching = registry.onChange(settle);
					settle(registry.get(stubId));
				} catch (error) {
					unlock();
					throw error;
				}
			}
			void awaitStub(dir, lock).then((ready) => (ready ? startChild(child) : Promise.reject(new Error(`stub ${stub} was not published: its build ended without publishing`)))).catch((error) => failTask(ctx, params.role, child, error));
			return labelled(`${started}\n${child.name} starts when ${stub} finishes${started.startsWith("queued ") ? ", and the stub waits for a free slot" : ""}`, "waiting");
		},
	};
	pi.registerTool(coldTool);
	/** Restarts a lost run on its own session and worktree. */
	async function resumeRun(ctx: ExtensionToolContext, run: Run & { files: string }, callId: string, reloaded = false) {
		assertMayStart(ROLES[run.role as keyof typeof ROLES]);
		if (run.tree) await restoreWorktree(run.tree);
		const { queued } = run;
		registry.update(run.id, { state: "running", startedAt: Date.now(), endedAt: undefined, endedBy: undefined, queued: undefined, ...(!queued && { queuedAt: undefined }) });
		const message = queued?.message ?? `${worktreeLine(run.tree)}Your session stopped before you finished. Continue the task from where you left off, and end by calling reply.`;
		const delegate = queued ? { entries: JSON.parse(readText(path.join(run.files, QUEUED_ENTRIES)) ?? "[]") as SessionEntry[], message, resume: queued.resume } : { message, resume: true };
		startRun(ctx, { id: run.id, name: run.name, ref: `rc-fork-${run.name}-${callId}`, role: ROLES[run.role as keyof typeof ROLES], tree: run.tree, target: run.target, model: run.model, files: run.files, reloaded, mode: queued?.mode ?? "resume" }, delegate);
	}

	/** Gives a finished run a new task on its own session and model, in the background: on its own role, or as a writer in a new worktree when `upgrade` is set on a reader. */
	async function continueRun(ctx: ExtensionToolContext, name: string, task: string, toolCallId: string, upgrade = false, work?: string) {
		sweepFinished();
		registry.unarchive(name);
		const run = finishedRun(registry.all(), name);
		if (upgrade && run.role !== "reader") throw new Error(`only a reader can become a writer: fork ${run.name} is a ${run.role}`);
		const context = run.context ?? 0;
		const cold = context > WARM_FORK_MAX_TOKENS;
		const role = upgrade ? ROLES.writer : ROLES[run.role as keyof typeof ROLES];
		assertMayStart(role);
		const summary = cold && (await summaryOf(ctx, (readText(sessionFileOf(run.files, Boolean(run.model)) ?? "") ?? "").split("\n").filter(Boolean).slice(1).map((line) => JSON.parse(line) as SessionEntry), (usage) => fs.writeFileSync(path.join(run.files, SUMMARY_USAGE_FILE), JSON.stringify(usage), { mode: 0o600 })));
		registry.update(run.id, { state: "running", queuedAt: undefined });
		const root = path.join(getAgentDir(), "pi-context", WORKTREES);
		const dir = upgrade ? path.resolve(homeOf(ctx), run.target ?? run.cwd ?? ".") : undefined;
		let home: string | undefined;
		const tree = await (async () => {
			await background.ended(run.id);
			if (!dir) return run.tree && (await resumeWorktree(run.tree, root, run.name));
			const checkout = await checkoutOf(dir);
			home = checkout ?? dir;
			if (isTeam()) assertInside(homeOf(ctx), home);
			return checkout ? await createWorktree(checkout, root, run.name) : undefined;
		})().catch((error: unknown) => {
			registry.update(run.id, { state: run.state });
			throw error;
		});
		registry.update(run.id, { state: "running", role: role.name, ...(upgrade && { agent: undefined }), task, work, tree, worktree: tree?.path, branch: tree?.branch, ...(home && { target: sameDir(home, ctx.cwd) ? undefined : home }), startedAt: Date.now(), endedAt: undefined, endedBy: undefined, outcome: undefined, notify: undefined, next: undefined, nextWork: undefined });
		const rewind = context > RESUME_REWIND_TOKENS ? `Your context is ~${thousands(context)} tokens. Before this task, checkpoint rewind the finished work of earlier tasks into a summary.\n` : "";
		const message = `${upgrade ? "You are now a writer, so you may edit, commit and make the writes your task needs.\n" : ""}${worktreeLine(tree, home)}${summary === false ? rewind : `Summary of your session so far:\n${summary}\n\n`}Task: ${withNamedRefs(branchOf(ctx.sessionManager), task)}`;
		startRun(ctx, { id: run.id, name: run.name, ref: `rc-fork-${run.name}-${toolCallId}`, role, tree, target: run.target ?? run.cwd, model: cold ? (run.model ?? (ctx.model && `${ctx.model.provider}/${ctx.model.id}:${pi.getThinkingLevel()}`)) : run.model, files: run.files, mode: cold ? "cold" : "resume" }, { message, resume: !cold });
		return { content: [{ type: "text" as const, text: `continued fork ${run.name}${cold ? ` cold with a summary: it holds ~${thousands(context)} tokens, over ${thousands(WARM_FORK_MAX_TOKENS)}` : ""} (background)${upgrade ? " as a writer" : ""}` }], details: { name: run.name, runId: run.id } };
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
				registry.update(queued.id, { next: undefined, nextWork: undefined });
				return { content: [{ type: "text", text: `dropped the queued task of fork ${queued.name}: ${next}` }], details: { name: queued.name } };
			}
			const run = background.cancel(params.name);
			if (!run) throw new Error(`no live background fork ${params.name}`);
			return { content: [{ type: "text", text: [`cancelled fork ${run.name}${run.worktree ? ` (worktree ${run.worktree} kept)` : ""}`, run.dropped].filter(Boolean).join(" ") }], details: { name: run.name } };
		},
	});
	pi.registerTool({
		name: "fork_resume",
		label: "Fork resume",
		description:
			"Without task, restart a background fork that a reload, a crash or the end of the session stopped, on its own session and worktree. With task, give a finished fork (done, found-it, blocked, failed or cancelled), warm or cold, a new task on its own session, model and role, or cold on a summary of that session when it holds over 150000 tokens: a reader works in its old directory, a writer in a new worktree from the current branch of its checkout, or its kept one. With task and role writer, a finished reader continues as a writer in a new worktree from the current branch of its checkout. Both run in the background. With task on a fork that is still running, queue one task, which the fork starts after it replies done or found-it. fork_cancel drops the queued task.",
		promptSnippet: "Resume a lost background fork, give a finished fork a new task, or queue a task for a running fork",
		promptGuidelines: [
			"Use fork_resume with task instead of fork when a finished fork of the same role and directory already holds the context the task needs, and its prompt cache is still warm: the fork tool's result names such a fork.",
		],
		parameters: Type.Object({
			name: Type.String({ description: "Name of the lost, finished or running fork" }),
			task: Type.Optional(Type.String({ description: "A new task for a finished fork, or one a running fork starts after it replies. Without it, a lost fork continues its own task" })),
			role: Type.Optional(Type.Literal("writer", { description: "With task: upgrade a finished reader to a writer on its own session, for a task that needs writes its role blocked" })),
			work: Type.Optional(Type.String({ description: "With task: the key of the work ask the new task staffs, as for fork" })),
		}),
		async execute(toolCallId, params, _signal, _onUpdate, ctx) {
			recordMainTools(ctx, toolCallId);
			assertMayFork();
			if (params.role !== undefined && params.task === undefined) throw new Error("role writer needs a task");
			const running = params.task !== undefined && registry.live().find((live) => !live.stub && live.name === params.name);
			if (running && params.role !== undefined) throw new Error(`only a reader that has finished can become a writer: fork ${running.name} is running`);
			if (running && params.task !== undefined) {
				if (running.next !== undefined) throw new Error(`a task is already queued for fork ${running.name}: ${running.next}. Drop it with fork_cancel first`);
				registry.update(running.id, { next: params.task, nextWork: params.work });
				return { content: [{ type: "text", text: `queued for fork ${running.name} (background): ${params.task} starts after it replies` }], details: { name: running.name, runId: running.id, queued: true } };
			}
			if (params.task !== undefined) return continueRun(ctx, params.name, params.task, toolCallId, params.role === "writer", params.work);
			const resumable = registry.all().filter(canResume);
			const run = resumable.filter((candidate) => candidate.name === params.name).at(-1);
			const elsewhere = run ? undefined : registry.all().filter((candidate) => candidate.name === params.name && candidate.state === "lost" && runsElsewhere(candidate)).at(-1);
			if (elsewhere) throw new Error(`fork ${params.name} is running in pid ${elsewhere.pid}, so resuming it here would start a second copy`);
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
			return steerFork(ctx, params.name, params.message, toolCallId, true);
		},
	});

	/** Steers the live fork `name`, or continues it with `message` as its new task when it finished. `refs` names the lead's refs in a live fork's message. */
	async function steerFork(ctx: ExtensionToolContext, name: string, message: string, callId: string, refs: boolean) {
		registry.unarchive(name);
		const target = steerTarget(registry, name);
		if (target && !isLive(target)) return continueRun(ctx, name, message, callId);
		const held = await background.steer(name, target && refs ? withNamedRefs(branchOf(ctx.sessionManager), message) : message);
		return { content: [{ type: "text" as const, text: held ?? `steered fork ${name}` }], details: { name } };
	}

	const resuming = new Set<string>();
	pi.on("session_shutdown", () => recordMainTools(undefined));
	pi.on("session_start", async (event, ctx) => {
		if (process.env.PI_CONTEXT_CHILD && !isTeam()) return;
		const resumed: string[] = [];
		const failed: string[] = [];
		for (const id of registry.takeRestored()) {
			const run = registry.get(id);
			if (!run || resuming.has(id) || !autoResumes(run, event.reason)) continue;
			resuming.add(run.id);
			if (!run.queued) registry.update(run.id, { autoResumes: (run.autoResumes ?? 0) + 1 });
			try {
				await resumeRun(ctx as ExtensionToolContext, { ...run, files: run.files! }, `reload-${run.id}`, true);
				resumed.push(run.name);
			} catch (error) {
				failed.push(`${run.name} (${error instanceof Error ? error.message : String(error)})`);
			} finally {
				resuming.delete(run.id);
			}
		}
		if (failed.length) pi.sendMessage({ customType: RESULTS_TYPE, content: `could not resume lost forks: ${failed.join(", ")}. fork_resume continues each.`, display: true }, { deliverAs: "nextTurn" });
		if (resumed.length) pi.sendMessage({ customType: RESULTS_TYPE, content: `resumed forks: ${resumed.join(", ")}`, display: true }, { deliverAs: "nextTurn" });
	});
	/** Steers or continues fork `name` from outside a tool call, as the user's fork view does, and returns the outcome line. */
	const steerOutside = async (ctx: ExtensionContext, name: string, message: string) => (await steerFork(ctx as ExtensionToolContext, name, message, `view-${newRunId()}`, false)).content[0].text;
	return { steer: steerOutside };
}
