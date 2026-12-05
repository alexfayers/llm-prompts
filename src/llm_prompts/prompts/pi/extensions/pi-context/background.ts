// Tracks background fork runs: wakes an idle main session when one finishes, delivers results that arrive during a run at the end of its turn, holds a session without a UI until they finish and notes a fork that runs long.
// Config: llmPrompts.forks.checkInMinutes in pi settings (minutes a fork runs before the next tool result names it, default 15; 0 turns the note off) and llmPrompts.forks.checkInTurns (the next tool result names a fork each time its turns pass a multiple of this, default 25; 0 turns the note off)
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { getAgentDir, type ExtensionAPI, type ExtensionContext, type MessageRenderer } from "@earendil-works/pi-coding-agent";
import { Box, Text } from "@earendil-works/pi-tui";
import { clickToOpen, forgetClick } from "./click-open.ts";
import { AUTO_RESUME_LIMIT, autoResumes, isLive, registryOf, runsElsewhere, sessionFileOf, type Registry, type Run } from "./registry.ts";
import type { LiveView, Watchable } from "./live-view.ts";
import type { Reply } from "./reply.ts";
import { isTeam } from "./roles.ts";
import { afterSent, collapseDigest, digestLine, wakeReason, writerNote, writerPrs, type DigestDetails } from "./wake.ts";
import { entriesOf } from "./branch.ts";
import { RunSaves, savedRuns } from "./run-saves.ts";

export const RESULTS_TYPE = "pi-context-results";

const digestFork = ({ name, outcome, state, ref }: Run): DigestDetails["forks"][number] => ({ name, outcome, state, ref });

/**
 * Shows a results message collapsed to a header line per fork that is not done, then one line with the done forks, the running and queued counts and an expand hint, on the default custom message background.
 * A click toggles it. Expanded by ctrl+o, or without details, pi draws its full text.
 */
export const renderResults: MessageRenderer<DigestDetails> = (message, { expanded, outputPad, keyHint }, theme) => {
	const details = message.details;
	if (expanded) forgetClick(message);
	if (expanded || !details) return undefined;
	const collapsed = new Box(outputPad, 0, (text) => theme.bg("customMessageBg", text));
	collapsed.addChild(new Text(`${collapseDigest(details, (color, text) => theme.fg(color, text))}${theme.fg("dim", " \u00b7 ")}${keyHint("app.tools.expand", "to expand")}`, 0, 0));
	return clickToOpen(message, collapsed, outputPad);
};

type Steerable = Watchable & { steer(text: string): Promise<string | undefined>; holding?: boolean; dropped?: string[]; taken?: Promise<void> };
const DROPPED_PREVIEW_CHARS = 80;
const MAX_HOLD_MS = 2 * 60 * 60 * 1000;
const MINUTE_MS = 60_000;
const CHECK_IN_DEFAULTS = { checkInMinutes: 15, checkInTurns: 25 };
const checkInLine = (name: string, minutes: number, turns: number, passed: number | false, lastCall?: string) => `[fork ${name}] ${passed ? `past ${passed} turns after ${minutes}m` : `still running after ${minutes}m, ${turns} turn${turns === 1 ? "" : "s"}`}${lastCall ? `, last call ${lastCall}` : ""}. ${passed ? "Steer it with a turn budget through fork_steer, or split the task." : "Check on it with fork_steer, or stop it with fork_cancel."}`;

/** The fork limit, the forks running in the whole delegate tree when known, the work note, and whether AFK is on, for the digest's slots note. */
export type Capacity = { limit: () => number; live?: () => number; workNote?: () => string; afk?: () => boolean; workFull?: () => boolean };

const AFK_SKILL_READ = /(^|\/)afk\/SKILL\.md$/;
const AFK_SKILL_COMMAND = /^<skill name="afk"/;
const USER_BACK = /^\s*(i'?m |i am )?back\b(?!\s+in\b)/i;

/** Whether the afk skill was read or run as `/skill:afk` in `entries` after the user last said they are back. */
export function afkOn(entries: ReturnType<ExtensionContext["sessionManager"]["getBranch"]>): boolean {
	let on = false;
	for (const entry of entries) {
		if (entry.type !== "message") continue;
		const { role, content } = entry.message as { role: string; content: unknown };
		const blocks = Array.isArray(content) ? content : [{ type: "text", text: content }];
		if (role === "assistant" && blocks.some((block) => block.type === "toolCall" && block.name === "read" && AFK_SKILL_READ.test(String(block.arguments?.path ?? "")))) on = true;
		else if (role !== "user") continue;
		else if (blocks.some((block) => block.type === "text" && AFK_SKILL_COMMAND.test(String(block.text)))) on = true;
		else if (blocks.some((block) => block.type === "text" && USER_BACK.test(String(block.text)))) on = false;
	}
	return on;
}

const SLOT_POLL_MS = 1000;
/** How long a process waits before it refills a slot it freed, so other processes' waiters, which poll every SLOT_POLL_MS, get it first. */
const SLOT_GRACE_MS = 1.5 * SLOT_POLL_MS;

let rootSlotsDir: string | undefined;

/** The slot directory the root session makes and passes to its delegates in PI_CONTEXT_SLOTS_DIR, removed when the root session exits. */
export const sharedSlotsDir = (): string => {
	if (process.env.PI_CONTEXT_SLOTS_DIR) return process.env.PI_CONTEXT_SLOTS_DIR;
	if (!rootSlotsDir) {
		const dir = (rootSlotsDir = path.join(getAgentDir(), "pi-context", "slots", randomUUID()));
		process.once("exit", () => fs.rmSync(dir, { recursive: true, force: true }));
	}
	return rootSlotsDir;
};

const TEAM_MARK = " team";

export const TEAM_LIMIT_ERROR = "A team needs [forks] max_live of 2 or more in config.toml.";

/** Whether the process whose pid the slot file `file` holds still runs, taking a file not yet holding a pid as held. */
const holderRuns = (file: string): boolean => {
	try {
		const pid = Number.parseInt(fs.readFileSync(file, "utf8"));
		if (!Number.isNaN(pid)) process.kill(pid, 0);
		return true;
	} catch (error) {
		return (error as NodeJS.ErrnoException).code === "EPERM";
	}
};

/** The text of slot or wait file `file`, empty once its process removed it. */
const textOf = (file: string): string => {
	try {
		return fs.readFileSync(file, "utf8");
	} catch (error) {
		if ((error as NodeJS.ErrnoException).code === "ENOENT") return "";
		throw error;
	}
};

/** When a waiter's prompt cache expires, or infinity once it has, so waiters with a live cache start first. */
const liveDeadline = (deadline: number): number => (deadline > Date.now() ? deadline : Number.POSITIVE_INFINITY);

/** Lets at most `limit()` jobs run at once across every process that shares the slot files in `dir`, the root session and its delegates: the rest wait in order and start as a running one ends, first giving the freed slot to other processes' waiters, which each leave a `wait-` file in `dir` holding their pid and earliest deadline, for SLOT_GRACE_MS, unless a waiter here has an earlier deadline. A team's slot file ends in TEAM_MARK, and teams hold at most `limit() - 1` slots, so teams that wait on their members cannot fill every slot. */
export class Slots {
	private waiting: (((slot: string) => void) & { team: boolean; deadline: number; fail: (error: Error) => void })[] = [];
	private poll: ReturnType<typeof setInterval> | undefined;
	private graceUntil = 0;

	private limit: () => number;
	private dir: string;
	private waitFile: string;

	constructor(limit: () => number, dir = sharedSlotsDir()) {
		this.limit = limit;
		this.dir = dir;
		this.waitFile = path.join(dir, `wait-${randomUUID()}`);
	}

	/** The jobs that run now in every process sharing `dir`. */
	get live(): number {
		return this.held().length;
	}

	/** Whether a job, or a `team` job, started now would have to wait. */
	full(team = false): boolean {
		return this.ahead() || Date.now() < this.graceUntil || this.live >= this.limit() || (team && this.teamsCapped());
	}

	/** Whether a waiting job could take a free slot first: one that is not a team, or a team while the team cap allows it. */
	private ahead(): boolean {
		return this.waiting.some((start) => !start.team) || (this.waiting.length > 0 && !this.teamsCapped());
	}

	/** Whether teams hold `limit() - 1` slots, so no other team may start. */
	private teamsCapped(): boolean {
		return this.teams() >= this.limit() - 1;
	}

	/** Runs `job` once a slot is free, and a `team` job also once teams hold fewer than `limit() - 1` slots. Waiting jobs start in order of `deadline`, when the prompt cache they start from expires, and jobs without one start last. A `signal` that aborts while the job waits rejects it without starting it. */
	async run<T>(job: (slot: string) => Promise<T>, signal?: AbortSignal, team = false, deadline = Number.POSITIVE_INFINITY): Promise<T> {
		const slot =
			(!this.ahead() && this.claim(team)) ||
			(await new Promise<string>((resolve, reject) => {
				const start = Object.assign((claimed: string) => (signal?.removeEventListener("abort", leave), resolve(claimed)), { team, deadline, fail: (error: Error) => (signal?.removeEventListener("abort", leave), reject(error)) });
				const leave = () => (this.waiting.splice(this.waiting.indexOf(start), 1), this.drain(), reject(signal?.reason));
				this.waiting.splice(this.waiting.filter((waiter) => liveDeadline(waiter.deadline) <= liveDeadline(deadline)).length, 0, start);
				signal?.addEventListener("abort", leave, { once: true });
				this.markWaiting();
				this.poll ??= setInterval(() => this.drain(), SLOT_POLL_MS);
			}));
		try {
			return await job(slot);
		} finally {
			fs.rmSync(slot, { force: true });
			if (this.othersDeadline() <= liveDeadline(this.waiting[0]?.deadline ?? Number.POSITIVE_INFINITY)) {
				this.graceUntil = Date.now() + SLOT_GRACE_MS;
				setTimeout(() => this.drain(), SLOT_GRACE_MS).unref();
			} else this.drain();
		}
	}

	/** Takes a free slot file, or undefined when every slot is held. A slot whose process has exited is free. Shortcut: two processes that free the same exited slot at once can both take it, upgrade to a lock if that overrun matters. */
	private claim(team: boolean): string | undefined {
		if (Date.now() < this.graceUntil || (team && this.teamsCapped())) return undefined;
		fs.mkdirSync(this.dir, { recursive: true });
		for (let slot = 0; slot < this.limit(); slot++) {
			const file = path.join(this.dir, String(slot));
			if (fs.existsSync(file) && !holderRuns(file)) fs.rmSync(file, { force: true });
			try {
				fs.writeFileSync(file, `${process.pid}${team ? TEAM_MARK : ""}`, { flag: "wx" });
				return file;
			} catch (error) {
				if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
			}
		}
		return undefined;
	}

	/** Leaves this process's `wait-` file while a waiter could claim a free slot, and removes it while every waiter is a team held by the team cap, so other processes give no grace for it. */
	private markWaiting(): void {
		if (this.waiting.every((start) => start.team) && this.teamsCapped()) return fs.rmSync(this.waitFile, { force: true });
		fs.mkdirSync(this.dir, { recursive: true });
		fs.writeFileSync(this.waitFile, `${process.pid} ${liveDeadline(this.waiting[0].deadline)}`);
	}

	/** The earliest deadline of a job another Slots sharing `dir` has waiting, infinity for a job without one, or NaN when none waits. */
	private othersDeadline(): number {
		return fs.readdirSync(this.dir).map((name) => path.join(this.dir, name)).filter((file) => path.basename(file).startsWith("wait-") && file !== this.waitFile && holderRuns(file)).map((file) => liveDeadline(Number(textOf(file).split(" ")[1]) || Number.POSITIVE_INFINITY)).sort((a, b) => a - b)[0] ?? Number.NaN;
	}

	/** The slot files a running process holds. */
	private held(): string[] {
		return fs.existsSync(this.dir) ? fs.readdirSync(this.dir).filter((name) => /^\d+$/.test(name) && holderRuns(path.join(this.dir, name))).map((name) => path.join(this.dir, name)) : [];
	}

	/** The slots running teams hold. */
	private teams(): number {
		return this.held().filter((file) => textOf(file).endsWith(TEAM_MARK)).length;
	}

	/** Starts the waiting jobs in order of their live deadline while slots are free, skipping teams while the team cap is reached, polling for slots other processes free until none waits. */
	private drain(): void {
		this.waiting.sort((a, b) => liveDeadline(a.deadline) - liveDeadline(b.deadline) || 0);
		for (let at = 0; at < this.waiting.length; ) {
			if (this.waiting[at].team && this.limit() < 2) {
				this.waiting.splice(at, 1)[0].fail(new Error(TEAM_LIMIT_ERROR));
				continue;
			}
			const slot = this.claim(this.waiting[at].team);
			if (slot) this.waiting.splice(at, 1)[0](slot);
			else if (this.waiting[at].team && this.teamsCapped()) at++;
			else break;
		}
		if (this.waiting.length) return this.markWaiting();
		clearInterval(this.poll);
		this.poll = undefined;
		fs.rmSync(this.waitFile, { force: true });
	}
}

export class Background {
	private controllers = new Map<string, AbortController>();
	private children = new Map<string, Steerable>();
	private holding = false;
	/** Each started run's end, once its delegate has stopped and its landing is over. */
	private following = new Map<string, Promise<unknown>>();
	/** Ends the wait of `hold`, while one is running. */
	private releaseHold: (() => void) | undefined;
	/** Whether the latest run ended aborted or in an error. */
	private runFailed = false;
	/** The unread line of each run in a digest main has received but not yet settled on. */
	private delivered = new Map<string, string>();
	/** When each live fork was last noted as running long. */
	private checkedIn = new Map<string, { at: number; turns: number }>();
	private pi: Pick<ExtensionAPI, "sendMessage" | "appendEntry">;
	private registry: Registry;
	/** Shows the run's activity in the UI once its child is attached. */
	view: LiveView | undefined;
	/** Adds the free fork slots to the digest's live count, when set. */
	capacity: Capacity | undefined;

	constructor(pi: Pick<ExtensionAPI, "sendMessage" | "appendEntry">, registry: Registry = registryOf()) {
		this.pi = pi;
		this.registry = registry;
	}

	/** The signal that stops the background run. */
	track(runId: string): AbortSignal {
		const controller = new AbortController();
		this.controllers.set(runId, controller);
		return controller.signal;
	}

	/** Lets `shutdown` wait until the run has ended. */
	follow(runId: string, running: Promise<unknown>): void {
		const ended = running.then(undefined, () => undefined).finally(() => this.following.delete(runId));
		this.following.set(runId, ended);
	}

	/** Settles once the run's delegate, with its cleanup and landing, has ended. */
	ended(runId: string): Promise<unknown> | undefined {
		return this.following.get(runId);
	}

	/** Lets `steer` reach the run's child, and passes it the messages steered before it started. */
	attach(runId: string, child: Steerable): void {
		this.children.set(runId, child);
		this.view?.watch(runId, child);
		const { held, autoResumes: resumed } = this.registry.get(runId) ?? {};
		for (const message of held ?? []) void child.steer(message);
		void child.taken?.then(() => this.registry.get(runId)?.held && this.registry.update(runId, { held: undefined }));
		if (!held && !resumed) return;
		const stop = child.watch((record) => {
			if (record.type !== "message_end" || record.message?.role !== "assistant" || ["error", "aborted"].includes(record.message.stopReason ?? "")) return;
			this.registry.update(runId, { autoResumes: undefined, held: undefined });
			stop();
		});
	}

	/** Sends a steering message to a live background run by name. A run whose child has not started its first prompt holds it, and the result says so. */
	async steer(name: string, message: string): Promise<string | undefined> {
		const live = this.registry.live().filter((run) => !run.stub);
		const run = live.find((candidate) => candidate.name === name);
		const child = run && this.children.get(run.id);
		if (run && (!child || child.holding)) {
			if (child) await child.steer(message);
			this.registry.update(run.id, { held: [...(run.held ?? []), message] });
			return `held the message for fork ${name} until it starts.`;
		}
		if (!child) throw new Error(`no live background fork ${name}. Live forks: ${live.map((candidate) => candidate.name).join(", ") || "none"}`);
		const refused = await child.steer(message);
		if (refused) throw new Error(`fork ${name} did not take the message: ${refused}`);
		return undefined;
	}

	/** Names the held steering messages of the run that its child did not take, and forgets them. */
	private dropHeld(runId: string): string | undefined {
		const held = this.registry.get(runId)?.held;
		if (held) this.registry.update(runId, { held: undefined });
		const dropped = this.children.get(runId)?.dropped ?? held ?? [];
		return dropped.length ? `[held steers not delivered: ${dropped.map((message) => JSON.stringify(message.slice(0, DROPPED_PREVIEW_CHARS))).join(", ")}]` : undefined;
	}

	/** Records how a background run ended and wakes main. A cancelled run is ignored, and a stub that finished done is recorded without a message. */
	finish(ctx: Pick<ExtensionContext, "isIdle">, runId: string, patch: Partial<Run>, text: string | Reply, note?: string): void {
		this.controllers.delete(runId);
		const dropped = this.dropHeld(runId);
		this.children.delete(runId);
		const current = this.registry.get(runId);
		if (!current || !isLive(current)) return;
		const held = this.holding;
		const ended = { ...current, ...patch, prs: writerPrs(current, text), autoResumes: undefined, endedAt: Date.now() };
		if (ended.stub && ended.state === "done") {
			this.registry.update(runId, ended);
			return;
		}
		const run = this.registry.update(runId, { ...ended, unread: [current.unread, digestLine(ended, text, [note, dropped, writerNote(ended, text, this.registry.all())].filter(Boolean).join(" ") || undefined)].filter(Boolean).join("\n") });
		if (!run) return;
		if (wakeReason(run) && !held && ctx.isIdle()) this.wake();
	}

	/** Stops a live background run by name. */
	cancel(name: string): (Run & { dropped?: string }) | undefined {
		return this.cancelRun(this.registry.live().find((live) => !live.stub && live.name === name)?.id);
	}

	/** Stops a live background run by id, with `dropped` naming the held steering messages it did not take. */
	cancelRun(runId: string | undefined): (Run & { dropped?: string }) | undefined {
		const run = runId && this.registry.live().find((live) => live.id === runId);
		if (!run) return undefined;
		this.controllers.get(run.id)?.abort();
		this.controllers.delete(run.id);
		const dropped = this.dropHeld(run.id);
		this.children.delete(run.id);
		const cancelled = this.registry.update(run.id, { state: "cancelled", endedAt: Date.now() });
		return cancelled && { ...cancelled, dropped };
	}

	/** The digest lines of the runs that finished since main last received them and the running and queued fork counts, as a results message, or undefined. A line stays unread until the run that received it settles. The forks and a short footer for the collapsed view are in `details`. */
	digestMessage(): { customType: string; content: string; display: true; details: DigestDetails } | undefined {
		const unread = this.registry.all().filter((run) => run.unread && this.delivered.get(run.id) !== run.unread).sort((a, b) => (a.endedAt ?? 0) - (b.endedAt ?? 0));
		if (!unread.length) return undefined;
		const lines = unread.map((run) => [afterSent(run.unread!, this.delivered.get(run.id)), this.delivered.set(run.id, run.unread!)][0]);
		this.view?.refresh();
		const live = this.registry.live();
		const queued = live.filter((run) => run.queued).length;
		const running = live.length - queued;
		const footer = `${running} fork${running === 1 ? "" : "s"} still running${queued ? `, ${queued} queued` : ""}.${this.slotsNote(running)}${this.workNote()}`;
		const details = { forks: unread.map(digestFork), footer: `${running} running${queued ? ` \u00b7 ${queued} queued` : ""}` };
		return { customType: RESULTS_TYPE, content: [...lines, footer].join("\n"), display: true, details };
	}

	/** A space and the capacity's work note, or "" with none. */
	private workNote(): string {
		const note = this.capacity?.workNote?.();
		return note ? ` ${note}` : "";
	}

	/** ` [slots: N free]`, with a nudge while AFK is on and a slot is free: to staff open work, or at the work cap to `work wait` asks that only wait on CI, review or merge. "" with no capacity. */
	private slotsNote(live: number): string {
		if (!this.capacity) return "";
		const free = Math.max(0, this.capacity.limit() - (this.capacity.live?.() ?? live));
		return ` [slots: ${free} free${free && this.capacity.afk?.() ? (this.capacity.workFull?.() ? ", work full: `work wait` with on pr each ask whose fork finished and whose PR only waits on CI, review or merge" : ": staff open work per the afk skill") : ""}]`;
	}

	/** One line per live fork whose turns passed a further multiple of `turnLimit` (0 for none), or that ran `intervalMs` (0 for none) since it started or was last noted, with its turns and last tool call. A queued fork, or one with an `llm-prompts watch` call still running, is skipped. Undefined when none. */
	checkIns(intervalMs: number, turnLimit: number, now = Date.now()): string | undefined {
		const live = this.registry.live();
		for (const id of this.checkedIn.keys()) if (!live.some((run) => run.id === id)) this.checkedIn.delete(id);
		const lines = live.flatMap((run) => {
			const [{ turns, lastCall, watching }, checked] = [this.view?.progress(run.id) ?? { turns: 0, watching: false }, this.checkedIn.get(run.id) ?? { at: run.startedAt, turns: 0 }];
			const passed = turnLimit > 0 ? turns - (turns % turnLimit) : 0;
			if (run.queued || watching || (passed <= checked.turns && (intervalMs <= 0 || now - checked.at < intervalMs))) return [];
			this.checkedIn.set(run.id, { at: now, turns: Math.max(passed, checked.turns) });
			return [checkInLine(run.name, Math.floor((now - run.startedAt) / MINUTE_MS), turns, passed > checked.turns && passed, lastCall)];
		});
		return lines.length ? lines.join("\n") : undefined;
	}

	/** Whether main has received the run's current unread lines. */
	received(run: Run): boolean {
		return Boolean(run.unread) && this.delivered.get(run.id) === run.unread;
	}

	/** Notes whether a main run ended in an error. */
	noteRun(messages: { role: string; stopReason?: string }[]): void {
		this.runFailed = ["error", "aborted"].includes(messages.filter((message) => message.role === "assistant").at(-1)?.stopReason ?? "");
	}

	/** Once the main run settles, marks the results it received as read, unless it was aborted or failed. Returns whether it was aborted or failed. */
	settle(aborted: boolean): boolean {
		const failed = aborted || this.runFailed;
		for (const [id, line] of this.delivered) if (!failed && this.registry.get(id)?.unread?.startsWith(line)) this.registry.update(id, { unread: afterSent(this.registry.get(id)!.unread!, line) || undefined });
		this.delivered.clear();
		this.view?.refresh();
		return failed;
	}

	/** Waits until no run is live or one needs main, or `maxMs` has passed. A stub that ended done does not end the wait, as its children start next. */
	hold(maxMs = MAX_HOLD_MS): Promise<void> {
		if (!this.registry.live().length) return Promise.resolve();
		this.holding = true;
		return new Promise<void>((resolve) => {
			const release = () => {
				off();
				clearTimeout(timer);
				this.holding = false;
				this.releaseHold = undefined;
				resolve();
			};
			const off = this.registry.onChange((run) => {
				if ((run.stub && run.state === "done") || (this.registry.live().length && !wakeReason(run))) return;
				release();
			});
			const timer = setTimeout(release, maxMs);
			timer.unref();
			this.releaseHold = release;
		});
	}

	/** Stops every live background run and marks it lost, so the next session reports it, releases the wait of `hold`, and resolves once every run has ended. */
	async shutdown(): Promise<void> {
		for (const run of this.registry.live()) {
			this.controllers.get(run.id)?.abort();
			this.controllers.delete(run.id);
			this.children.delete(run.id);
			this.registry.update(run.id, { state: "lost", endedAt: Date.now() });
		}
		this.releaseHold?.();
		await Promise.all(this.following.values());
	}

	/** Steers the digest into main's turn, or starts a turn with it when main is idle. */
	wake() {
		const message = this.digestMessage();
		if (message) this.pi.sendMessage(message, { deliverAs: "steer", triggerTurn: true });
	}
}

const RUN_TYPE = "pi-context-run";

const lostNote = ({ endedBy, worktree, task, files, name, autoResumes: tries = 0 }: Run) =>
	`${endedBy === "reload" ? "a /reload ended it" : "its session ended"} before it finished.${tries >= AUTO_RESUME_LIMIT ? ` It stopped resuming by itself after ${tries} tries without a reply.` : ""}${worktree ? ` Its worktree ${worktree} is kept.` : ""}${files ? ` fork_resume ${name} continues it.` : ""} Task: ${task}`;

/** How many of the newest restored runs stay in the registry to continue; `Registry.unarchive` brings back an older one. */
export const RECENT_RUNS_KEPT = 50;

/** Whether a restored run stays in the registry: live, unread, queued, or lost or among `recent` with files a `fork_resume` continues from. */
const isRetained = (run: Run, recent: Set<string>): boolean =>
	isLive(run) || Boolean(run.unread || run.queued) || ((run.state === "lost" || recent.has(run.id)) && Boolean(run.files && sessionFileOf(run.files, Boolean(run.model))));

/** Hooks that deliver the digest, hold a session without a UI, and save and restore the runs across sessions. */
export function registerBackgroundHooks(pi: ExtensionAPI, background: Background, registry: Registry = registryOf()) {
	let stopSaving: (() => void) | undefined, runSaves = new RunSaves();
	const save = (run: Run) => {
		try {
			runSaves.save(run, (data) => pi.appendEntry(RUN_TYPE, data));
		} catch {
			stopSaving?.();
			stopSaving = undefined;
		}
	};

	pi.on("session_start", (event, ctx) => {
		stopSaving?.();
		const entries = entriesOf(ctx.sessionManager);
		const latest = savedRuns(entries, RUN_TYPE, runSaves);
		const runs = [...latest.values()];
		const recent = new Set(runs.slice(-RECENT_RUNS_KEPT).map((run) => run.id));
		const lost = registry.restore(runs, (run) => isRetained(run, recent));
		for (const run of lost) {
			if (runsElsewhere(run)) {
				pi.sendMessage({ customType: RESULTS_TYPE, content: `fork ${run.name} is running in pid ${run.pid}.`, display: true }, { deliverAs: "nextTurn" });
				continue;
			}
			save(run);
			if (autoResumes(run, event.reason)) continue;
			pi.sendMessage({ customType: RESULTS_TYPE, content: digestLine(run, lostNote(run)), display: true, details: { forks: [digestFork(run)] } }, { deliverAs: "nextTurn" });
		}
		stopSaving = registry.onChange(save);
	});

	pi.on("session_shutdown", async ({ reason }) => {
		for (const run of registry.live()) registry.update(run.id, { endedBy: reason });
		stopSaving?.();
		stopSaving = undefined;
		const stopped = background.shutdown();
		if (isTeam()) await stopped;
	});

	pi.on("before_agent_start", () => {
		const message = background.digestMessage();
		return message ? { message } : undefined;
	});

	pi.on("tool_result", (event) => {
		const { checkInMinutes, checkInTurns } = { ...CHECK_IN_DEFAULTS, ...(pi.getSettings?.() as { llmPrompts?: { forks?: { checkInMinutes?: number; checkInTurns?: number } } } | undefined)?.llmPrompts?.forks };
		const note = background.checkIns(checkInMinutes * MINUTE_MS, checkInTurns);
		return note ? { content: [...event.content, { type: "text" as const, text: note }] } : undefined;
	});

	pi.on("turn_end", (event) => {
		if (!["aborted", "error"].includes((event.message as { stopReason?: string }).stopReason ?? "")) background.wake();
	});

	pi.on("agent_end", (event) => background.noteRun(event.messages));

	pi.on("agent_settled", (event) => {
		if (!background.settle(event.aborted)) background.wake();
	});

	pi.on("agent_before_settle", async (event, ctx) => {
		if (!ctx.hasUI || isTeam()) await background.hold();
		const message = background.digestMessage();
		if (!message) return undefined;
		return { entries: [...event.entries, { type: "custom_message" as const, ...message }], continue: true };
	});
}
