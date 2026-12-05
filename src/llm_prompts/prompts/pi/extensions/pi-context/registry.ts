// Keeps the state of every fork run, shared by the extensions of one pi process.
import fs from "node:fs";
import type { ExtensionToolContext, SessionEntry } from "@earendil-works/pi-coding-agent";
import path from "node:path";
import { cacheLifetimeMs } from "../context-fold.ts";

/** How a delegate starts: on a copy of main's session, as a cold worker, on a copy of a finished fork's session, or on its own session again. */
export type ForkMode = "warm" | "cold" | "from" | "resume";

export type RunState = "running" | "landing" | "done" | "found-it" | "blocked" | "failed" | "lost" | "cancelled";

/** The kind a view shows for a run: its agent type, else its role. */
export const kindOf = (run: Run): string => run.agent ?? run.role;

export type Run = {
	id: string;
	name: string;
	role: string;
	/** The `agent` type a cold worker runs as, such as reasoner. A reader that becomes a writer drops it. */
	agent?: string;
	state: RunState;
	task: string;
	/** The key of the work ask the run staffs. */
	work?: string;
	outcome?: string;
	notify?: boolean;
	ref?: string;
	worktree?: string;
	branch?: string;
	/** A writer's worktree, as the landing needs it. */
	tree?: { repo: string; path: string; branch: string; base: string; snapshot: string; own?: boolean; start?: string };
	/** The git checkout the delegate works in, when it is not the session's directory. */
	target?: string;
	/** The session's directory when the run started. */
	cwd?: string;
	/** The run id of the team that started it, absent for a run main started. */
	owner?: string;
	/** The directory of the delegate's seed, handshake and session files. */
	files?: string;
	/** The name of the fork that began the prompt cache group it joined by starting from a finished fork's session. */
	from?: string;
	/** The prompt cache key its requests send when it joined such a group. */
	cacheKey?: string;
	/** An automatic cold stub, which no `from`, `fork_resume` or `fork_steer` can continue. */
	stub?: boolean;
	/** The PI_CACHE_RETENTION the delegate runs with, which sets its prompt cache's lifetime. */
	cacheRetention?: string;
	/** The model of a cold worker. */
	model?: string;
	startedAt: number;
	endedAt?: number;
	/** When the delegate's last model request ended, which starts its prompt cache's lifetime. */
	lastRequestAt?: number;
	/** The context size of the delegate's last request, in tokens. */
	context?: number;
	/** What a fork waiting for a free slot starts with, so `fork_resume` can start it after a reload. */
	queued?: { message: string; resume: boolean; mode?: ForkMode };
	/** When the fork last began waiting for a free slot, kept after it starts. */
	queuedAt?: number;
	/** The task `fork_resume` queued while the fork was running, which it starts after it replies. */
	next?: string;
	/** The work ask key of that queued task. */
	nextWork?: string;
	/** The PR numbers a writer's replies named. */
	prs?: string[];
	/** The digest lines of its results that main has not read yet, one per line. */
	unread?: string;
	/** Why the session that ran it ended while it was live. */
	endedBy?: string;
	/** How many times a new session resumed it by itself since its child last replied. */
	autoResumes?: number;
	/** Steering messages sent before its child started, which the child gets once it does. */
	held?: string[];
	/** The pid of the pi process that last ran it. */
	pid?: number;
};

const LIVE: RunState[] = ["running", "landing"];

/** Whether the session started the run: a team its own members, main its own forks. */
export const isOwnRun = (run: Run): boolean => run.owner === process.env.PI_CONTEXT_RUN_ID;

export const isLive = (run: Run): boolean => LIVE.includes(run.state);

export const FINISHED: RunState[] = ["done", "found-it", "blocked", "failed"];

/** The PI_CACHE_RETENTION a delegate of `role` runs with: main's for a team, short for every other role. */
export const cacheRetentionOf = (role: string): string | undefined => (role === "team" ? process.env.PI_CACHE_RETENTION : "short");

/** The milliseconds a finished run's prompt cache has left, 0 once expired, or undefined without a recorded request. */
export const cacheLeftMs = (run: Run, now = Date.now()): number | undefined => {
	const deadline = cacheDeadline(run);
	return deadline === undefined ? undefined : Math.max(0, deadline - now);
};

/** When a run's prompt cache expires, or undefined without a recorded request. */
export const cacheDeadline = (run: Run): number | undefined => (run.lastRequestAt === undefined ? undefined : run.lastRequestAt + cacheLifetimeMs(run.cacheRetention ?? cacheRetentionOf(run.role)));

/** When the cache a fork in `mode` starts from expires, so it must leave the slot queue by then: main's cache from when it was queued for a warm fork, its source's for a from-fork, its own for a resume. Cold forks, stub builds and teams start from no cache, and a cache that already expired gives no deadline. */
export const slotDeadline = (run: Run | undefined, mode: ForkMode, runs: Run[], now = Date.now()): number | undefined => {
	if (!run || run.stub || run.role === "team") return undefined;
	const source = runs.filter((candidate) => candidate.name === run.from && candidate.id !== run.id).at(-1);
	const deadline = mode === "warm" ? (run.queuedAt ?? now) + cacheLifetimeMs() : mode === "from" ? source && cacheDeadline(source) : mode === "resume" ? cacheDeadline(run) : undefined;
	return deadline !== undefined && deadline > now ? deadline : undefined;
};

export const cacheText = (left: number): string => (left > 0 ? `cache ${Math.ceil(left / 60_000)}m` : "cache expired");

/** The session file a run's delegate wrote: the seed of a warm fork, or the newest session of a cold worker. */
export function sessionFileOf(files: string, cold: boolean): string | undefined {
	if (!cold) return fs.existsSync(path.join(files, "seed.jsonl")) ? path.join(files, "seed.jsonl") : undefined;
	const sessions = path.join(files, "session");
	if (!fs.existsSync(sessions)) return undefined;
	const found = fs.readdirSync(sessions, { recursive: true, encoding: "utf8" }).filter((file) => file.endsWith(".jsonl")).map((file) => path.join(sessions, file));
	return found.sort((a, b) => fs.statSync(a).mtimeMs - fs.statSync(b).mtimeMs).at(-1);
}

/** How many times in a row a new session resumes a lost run by itself before it reports the run lost instead. */
export const AUTO_RESUME_LIMIT = 3;

/** The session starts that continue the session a lost run belongs to: a reload, or a restart or crash that reopens the same session file. */
const CONTINUING_STARTS = ["reload", "startup", "resume"];

/** Whether a session starting for `reason` resumes the lost run by itself. */
export const autoResumes = (run: Run, reason: string): boolean => CONTINUING_STARTS.includes(reason) && isOwnRun(run) && canResume(run) && (run.autoResumes ?? 0) < AUTO_RESUME_LIMIT;

/** Whether another pi process that still runs started the run, such as a second pi on the same session file. */
export const runsElsewhere = ({ pid }: Run): boolean => {
	if (!pid || pid === process.pid) return false;
	try {
		process.kill(pid, 0);
		return true;
	} catch (error) {
		return (error as NodeJS.ErrnoException).code === "EPERM";
	}
};

/** Whether a lost run that no other live pi process runs has its session still there to continue, or never started. */
export const canResume = (run: Run): boolean => !run.stub && run.state === "lost" && !runsElsewhere(run) && Boolean(run.queued || (run.files && sessionFileOf(run.files, Boolean(run.model))));

const MAIN_TOOLS = Symbol.for("llm-prompts.pi-context.main-tools");
type ToolContext = ExtensionToolContext;
/** A tool context of main and the id of the tool call it belongs to. */
export type MainTools = { ctx: ToolContext; callId: string };
const mainTools = (): { current?: MainTools; waiters: Set<(found: MainTools) => void> } => ((globalThis as any)[MAIN_TOOLS] ??= { waiters: new Set() });

/** How long a fork's MCP call waits for main to run its first tool after a reload. */
export const MAIN_TOOLS_WAIT = { ms: 60_000 };

/** Records the newest tool context of main and its tool call id, which run the MCP calls of the forks. Call it first in the execute of every tool main registers. */
export function recordMainTools(ctx: ToolContext | undefined, callId = ""): void {
	const holder = mainTools();
	holder.current = ctx && { ctx, callId };
	if (holder.current) for (const resolve of holder.waiters) resolve(holder.current);
}

/** The newest tool context of main, or the next one within `MAIN_TOOLS_WAIT.ms`. */
export function mainToolsContext(): Promise<MainTools | undefined> {
	const { current, waiters } = mainTools();
	if (current) return Promise.resolve(current);
	return new Promise((resolve) => {
		const timer = setTimeout(() => (waiters.delete(done), resolve(undefined)), MAIN_TOOLS_WAIT.ms);
		const done = (found: MainTools) => (clearTimeout(timer), waiters.delete(done), resolve(found));
		waiters.add(done);
	});
}

/** The file in a team's run dir where the team writes its members' state, for its lead's widget. */
export const MEMBERS_FILE = "members.json";

export class Registry {
	private runs = new Map<string, Run>();
	/** The restored runs `restore` did not keep, which `unarchive` brings back. */
	private archived = new Map<string, Run>();
	private restored: string[] = [];
	private listeners = new Set<(run: Run) => void>();

	/** `membersFile` is where every change writes the runs, for the process that started this one. */
	private membersFile: string | undefined;

	constructor(membersFile = process.env.PI_CONTEXT_MEMBERS_FILE) {
		this.membersFile = membersFile;
	}

	start(run: Run): Run {
		if (process.env.PI_CONTEXT_RUN_ID) run.owner = process.env.PI_CONTEXT_RUN_ID;
		run.pid = process.pid;
		this.runs.set(run.id, run);
		this.notify(run);
		return run;
	}

	update(id: string, patch: Partial<Run>): Run | undefined {
		const run = this.runs.get(id);
		if (!run) return undefined;
		Object.assign(run, patch, patch.state === "running" && { pid: process.pid });
		this.notify(run);
		return run;
	}

	get(id: string): Run | undefined {
		return this.runs.get(id);
	}

	all(): Run[] {
		return [...this.runs.values()];
	}

	live(): Run[] {
		return this.all().filter(isLive);
	}

	onChange(listener: (run: Run) => void): () => void {
		this.listeners.add(listener);
		return () => void this.listeners.delete(listener);
	}

	/** Replaces the runs with the saved records that `keep` accepts once the live ones are lost, where the last record of a run wins, and archives the rest. Writes the members file, so the lead stops showing the lost runs. Returns the runs that were still live in them, now lost. */
	restore(records: Run[], keep: (run: Run) => boolean = () => true): Run[] {
		this.runs.clear();
		this.archived.clear();
		for (const record of records) this.runs.set(record.id, { ...record });
		const lost = this.live();
		for (const run of lost) run.state = "lost";
		for (const run of this.all()) if (!keep(run)) {
			this.archived.set(run.id, run);
			this.runs.delete(run.id);
		}
		this.restored = lost.filter((run) => !runsElsewhere(run)).map((run) => run.id);
		this.writeMembers();
		return lost;
	}

	/** The ids of the runs the last `restore` found live and no other live pi process runs, once: a later call returns none until the next `restore`. */
	takeRestored(): string[] {
		const ids = this.restored;
		this.restored = [];
		return ids;
	}

	/** Moves the archived runs named `name` back into the runs, so a finished one can continue, unless a kept run has that name. */
	unarchive(name: string): void {
		if (this.all().some((run) => run.name === name)) return;
		for (const run of this.archived.values()) {
			if (run.name !== name) continue;
			this.archived.delete(run.id);
			this.runs.set(run.id, run);
		}
	}

	private notify(run: Run) {
		this.writeMembers();
		for (const listener of this.listeners) listener(run);
	}

	private writeMembers() {
		if (this.membersFile) {
			try {
				const temp = `${this.membersFile}.tmp`;
				fs.writeFileSync(temp, JSON.stringify(this.all()));
				fs.renameSync(temp, this.membersFile);
			} catch (error) {
				// shortcut: a missing run dir drops the update, since the team's lead removed it, so upgrade if the lead's widget must never lag
				if ((error as NodeJS.ErrnoException).code !== "ENOENT") throw error;
			}
		}
	}
}

const KEY = Symbol.for("pi-context.registry");

export function registryOf(): Registry {
	const holder = globalThis as { [KEY]?: object };
	const existing = holder[KEY];
	if (!existing) return (holder[KEY] = new Registry());
	if (!(existing instanceof Registry)) Object.setPrototypeOf(Object.assign(existing, { ...new Registry(), ...existing }), Registry.prototype);
	return existing as Registry;
}

/** The registry when pi-context is loaded, without creating one. */
export const forkRegistry = (): Registry | undefined => (globalThis as { [KEY]?: Registry })[KEY];

export type Start = { mode: ForkMode; entries?: SessionEntry[]; message: string; model?: string; converted?: "re-seeded" | "cold" };

export type Claim = Start & {
	run?: Run;
	/** The lead's current branch as a seed, and its context size in tokens. */
	lead: () => { entries: SessionEntry[]; tokens: number };
	/** Whether a warm copy of `tokens` of context costs no more than a cold start on a summary. */
	warmCheaper: (tokens: number) => boolean;
	/** The model a converted cold fork runs on, without which it stays warm. */
	coldModel?: string;
	summarize: (entries: SessionEntry[]) => Promise<string>;
	/** The cold fork's message, with the task's named refs rebuilt, given the summary of its seed. */
	coldMessage: (summary: string) => string;
	now?: number;
};

/** A warm fork whose seed's prompt cache expired while it waited for a slot starts on the lead's current branch up to its last tool call, whose cache is warm, when a warm copy costs no more than a cold summary, else cold on `coldModel` with a summary of its seed. Every other fork starts as it was queued: a from-fork or resume keeps its own session, which its task needs, and a cold fork, stub build or team starts from no cache. */
export async function claimStart({ run, lead, warmCheaper, coldModel, summarize, coldMessage, now = Date.now(), ...start }: Claim): Promise<Start> {
	if (start.mode !== "warm" || !run || run.stub || run.role === "team" || run.queuedAt === undefined || run.queuedAt + cacheLifetimeMs() > now) return start;
	const current = lead();
	const fromEnd = [...current.entries].reverse().findIndex((entry) => entry.type === "message" && entry.message.role === "assistant" && entry.message.content.some((block) => block.type === "toolCall"));
	const leadAt = [...current.entries].reverse().find((entry) => entry.type === "message" && entry.message.role === "assistant")?.timestamp;
	const leadCold = leadAt !== undefined && new Date(leadAt).getTime() + cacheLifetimeMs() <= now;
	if (!coldModel || (!leadCold && warmCheaper(current.tokens))) return { ...start, entries: current.entries.slice(0, current.entries.length - 1 - fromEnd), converted: "re-seeded" };
	return { mode: "cold", message: coldMessage(await summarize(start.entries ?? [])), model: coldModel, converted: "cold" };
}

/** The result line's note for a fork that waited for a slot from `queuedAt` to `startedAt`, naming how it started when its cache had expired. */
export const queueNote = (queuedAt: number, startedAt: number, converted?: Start["converted"]): string => `[queued ${Math.round((startedAt - queuedAt) / 60_000)}m${converted ? `: cache expired, ${converted === "cold" ? "started cold on a summary" : "re-seeded from the lead"}` : ""}]`;
