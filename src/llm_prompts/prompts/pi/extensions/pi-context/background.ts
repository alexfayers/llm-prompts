// Tracks background fork runs: wakes an idle main session when one finishes, delivers results that arrive during a run at the end of its turn, holds a session without a UI until they finish and notes a fork that runs long.
// Config: llmPrompts.forks.checkInMinutes in pi settings (minutes a fork runs before the next tool result names it, default 15; 0 turns the note off)
import { CustomMessageComponent, type ExtensionAPI, type ExtensionContext, type MessageRenderer } from "@earendil-works/pi-coding-agent";
import { Box, MouseRegion, Text } from "@earendil-works/pi-tui";
import { canResume, isLive, isOwnRun, registryOf, reloadRequested, sessionFileOf, type Registry, type Run } from "./registry.ts";
import type { LiveView, Watchable } from "./live-view.ts";
import type { Reply } from "./reply.ts";
import { isTeam } from "./roles.ts";
import { collapseDigest, digestLine, wakeReason, type DigestDetails } from "./wake.ts";
import { foldBoard, readyTasks } from "../tower-do-patch.ts";

export const RESULTS_TYPE = "pi-context-results";

const digestFork = ({ name, outcome, state, ref }: Run): DigestDetails["forks"][number] => ({ name, outcome, state, ref });

/** Digests a click opened while ctrl+o keeps them collapsed. pi keeps the message object across rebuilds, so it keys the state. */
const clickOpened = new WeakSet<object>();

/**
 * Shows a results message collapsed to a header line per fork that is not done, then one line with the done forks, the running and queued counts and an expand hint, on the default custom message background.
 * A click toggles it, as pi and pi-compact-tools do for tool rows. Expanded by ctrl+o, or without details, pi draws its full text.
 * shortcut: a click-opened digest skips pi's Markdown transformers, because a message renderer cannot reach them. Upgrade when pi passes them in.
 */
export const renderResults: MessageRenderer<DigestDetails> = (message, { expanded, outputPad, keyHint }, theme) => {
	const details = message.details;
	if (expanded) clickOpened.delete(message);
	if (expanded || !details) return undefined;
	const collapsed = new Box(outputPad, 0, (text) => theme.bg("customMessageBg", text));
	collapsed.addChild(new Text(`${theme.fg("customMessageText", collapseDigest(details))} · ${keyHint("app.tools.expand", "to expand")}`, 0, 0));
	// pi's own default render, built on first click. Its leading spacer is dropped because pi already draws one above this renderer's component.
	let full: CustomMessageComponent | undefined;
	const renderFull = (width: number) => (full ??= new CustomMessageComponent(message, undefined, undefined, outputPad)).render(width).slice(1);
	const shown = { render: (width: number) => (clickOpened.has(message) ? renderFull(width) : collapsed.render(width)), invalidate: () => (collapsed.invalidate(), full?.invalidate()) };
	return new MouseRegion(shown, (event) => {
		if (event.type !== "click" || event.button !== "left") return undefined;
		if (!clickOpened.delete(message)) clickOpened.add(message);
		return { handled: true };
	});
};

type Steerable = Watchable & { steer(text: string): Promise<string | undefined>; holding?: boolean; dropped?: string[] };
const DROPPED_PREVIEW_CHARS = 80;
const MAX_HOLD_MS = 2 * 60 * 60 * 1000;
const MINUTE_MS = 60_000;
const DEFAULT_CHECK_IN_MINUTES = 15;
const MAX_READY_SHOWN = 5;

/** The fork limit and the board tasks ready to start, for the digest's slots note, with `refresh`, which a finished run awaits before it wakes main, to read them again. */
export type Capacity = { limit: () => number; ready: () => string[]; refresh?: () => Promise<void> };

/** Lets at most `limit()` jobs run at once: the rest wait in order and start as a running one ends. */
export class Slots {
	private active = 0;
	private waiting: (() => void)[] = [];

	private limit: () => number;

	constructor(limit: () => number) {
		this.limit = limit;
	}

	/** The jobs that run now. */
	get live(): number {
		return this.active;
	}

	/** Whether a job started now would have to wait. */
	get full(): boolean {
		return this.active >= this.limit();
	}

	/** Runs `job` once a slot is free. A `signal` that aborts while the job waits rejects it without starting it. */
	async run<T>(job: () => Promise<T>, signal?: AbortSignal): Promise<T> {
		if (this.full) {
			await new Promise<void>((resolve, reject) => {
				const start = () => {
					signal?.removeEventListener("abort", leave);
					this.active++;
					resolve();
				};
				const leave = () => {
					this.waiting.splice(this.waiting.indexOf(start), 1);
					reject(signal?.reason);
				};
				this.waiting.push(start);
				signal?.addEventListener("abort", leave, { once: true });
			});
		} else this.active++;
		try {
			return await job();
		} finally {
			this.active--;
			if (!this.full) this.waiting.shift()?.();
		}
	}
}

export class Background {
	private controllers = new Map<string, AbortController>();
	private children = new Map<string, Steerable>();
	/** Steering messages for live runs whose child is not attached yet. shortcut: held in memory only, so a reload drops them; keep them in the registry if forks must survive a reload while starting. */
	private early = new Map<string, string[]>();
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
	private checkedInAt = new Map<string, number>();
	private pi: Pick<ExtensionAPI, "sendMessage" | "appendEntry">;
	private registry: Registry;
	/** Shows the run's activity in the UI once its child is attached. */
	view: LiveView | undefined;
	/** Adds the free fork slots and ready board tasks to the digest's live count, when set. */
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
		for (const message of this.early.get(runId) ?? []) void child.steer(message);
		this.early.delete(runId);
	}

	/** Sends a steering message to a live background run by name. A run whose child has not started its first prompt holds it, and the result says so. */
	async steer(name: string, message: string): Promise<string | undefined> {
		const live = this.registry.live().filter((run) => !run.stub);
		const run = live.find((candidate) => candidate.name === name);
		const child = run && this.children.get(run.id);
		if (run && (!child || child.holding)) {
			if (child) await child.steer(message);
			else this.early.set(run.id, [...(this.early.get(run.id) ?? []), message]);
			return `held the message for fork ${name} until it starts. A reload before then drops it.`;
		}
		if (!child) throw new Error(`no live background fork ${name}. Live forks: ${live.map((candidate) => candidate.name).join(", ") || "none"}`);
		const refused = await child.steer(message);
		if (refused) throw new Error(`fork ${name} did not take the message: ${refused}`);
		return undefined;
	}

	/** Names the held steering messages of the run that its child did not take, and forgets them. */
	private dropHeld(runId: string): string | undefined {
		const dropped = [...(this.early.get(runId) ?? []), ...(this.children.get(runId)?.dropped ?? [])];
		this.early.delete(runId);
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
		const ended = { ...current, ...patch, endedAt: Date.now() };
		if (ended.stub && ended.state === "done") {
			this.registry.update(runId, ended);
			return;
		}
		const run = this.registry.update(runId, { ...ended, unread: [current.unread, digestLine(ended, text, [note, dropped].filter(Boolean).join(" ") || undefined)].filter(Boolean).join("\n") });
		if (!run) return;
		const refreshed = this.capacity?.refresh?.();
		if (!wakeReason(run) || held) return;
		if (!refreshed) {
			if (ctx.isIdle()) this.wake();
		} else void refreshed.then(() => ctx.isIdle() && this.wake());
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
		for (const run of unread) this.delivered.set(run.id, run.unread!);
		this.view?.refresh();
		const live = this.registry.live();
		const queued = live.filter((run) => run.queued).length;
		const running = live.length - queued;
		const footer = `${running} fork${running === 1 ? "" : "s"} still running${queued ? `, ${queued} queued` : ""}.${this.slotsNote(running)}`;
		const details = { forks: unread.map(digestFork), footer: `${running} running${queued ? ` · ${queued} queued` : ""}` };
		return { customType: RESULTS_TYPE, content: [...unread.map((run) => run.unread!), footer].join("\n"), display: true, details };
	}

	/** ` [slots: N free | ready: a, b]`, without the ready part when no task is ready, or "" with no capacity. */
	private slotsNote(live: number): string {
		if (!this.capacity) return "";
		const ready = this.capacity.ready().slice(0, MAX_READY_SHOWN);
		return ` [slots: ${Math.max(0, this.capacity.limit() - live)} free${ready.length ? ` | ready: ${ready.join(", ")}` : ""}]`;
	}

	/** One line per live fork that ran `intervalMs` since it started or was last noted, with its turns and last tool call. A queued fork, or one with an `llm-prompts watch` call still running, is skipped. Undefined when none. */
	checkIns(intervalMs: number, now = Date.now()): string | undefined {
		const live = this.registry.live();
		for (const id of this.checkedInAt.keys()) if (!live.some((run) => run.id === id)) this.checkedInAt.delete(id);
		const lines = live.flatMap((run) => {
			const { turns, lastCall, watching } = this.view?.progress(run.id) ?? { turns: 0, watching: false };
			if (run.queued || watching || now - (this.checkedInAt.get(run.id) ?? run.startedAt) < intervalMs) return [];
			this.checkedInAt.set(run.id, now);
			const last = lastCall ? `, last call ${lastCall}` : "";
			return [`[fork ${run.name}] still running after ${Math.floor((now - run.startedAt) / MINUTE_MS)}m, ${turns} turn${turns === 1 ? "" : "s"}${last}. Check on it with fork_steer, or stop it with fork_cancel.`];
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
		for (const [id, line] of this.delivered) if (!failed && this.registry.get(id)?.unread === line) this.registry.update(id, { unread: undefined });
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

const BOARD_TOOLS = new Set(["tower_do", "tower_do_patch", "tower_do_status"]);

/** Gives the digest the fork `limit` and the ready tasks of the session directory's tower_do board, folded when the session starts, before a board tool's result returns, and when a run finishes. */
export function useBoardCapacity(pi: Pick<ExtensionAPI, "on">, background: Background, limit: () => number, fold = async (cwd: string) => readyTasks(await foldBoard(cwd))) {
	let ready: string[] = [];
	let cwd: string | undefined;
	const refresh = async () => {
		if (cwd) ready = await fold(cwd).catch(() => []);
	};
	background.capacity = { limit, ready: () => ready, refresh };
	pi.on("session_start", (_event, ctx) => {
		cwd = ctx.cwd;
		void refresh();
	});
	pi.on("tool_result", async (event) => {
		if (BOARD_TOOLS.has(event.toolName)) await refresh();
	});
}

const RUN_TYPE = "pi-context-run";

const lostNote = ({ endedBy, worktree, task, files, name }: Run) =>
	`${endedBy === "reload" ? "a /reload ended it" : "its session ended"} before it finished.${worktree ? ` Its worktree ${worktree} is kept.` : ""}${files ? ` fork_resume ${name} continues it.` : ""} Task: ${task}`;

/** How many of the newest restored runs stay in the registry to continue; `Registry.unarchive` brings back an older one. */
export const RECENT_RUNS_KEPT = 50;

/** Whether a restored run stays in the registry: live, unread, queued, or lost or among `recent` with files a `fork_resume` continues from. */
const isRetained = (run: Run, recent: Set<string>): boolean =>
	isLive(run) || Boolean(run.unread || run.queued) || ((run.state === "lost" || recent.has(run.id)) && Boolean(run.files && sessionFileOf(run.files, Boolean(run.model))));

/** Hooks that deliver the digest, hold a session without a UI, and save and restore the runs across sessions. */
export function registerBackgroundHooks(pi: ExtensionAPI, background: Background, registry: Registry = registryOf()) {
	let stopSaving: (() => void) | undefined;
	const save = (run: Run) => {
		try {
			pi.appendEntry(RUN_TYPE, { ...run });
		} catch {
			stopSaving?.();
			stopSaving = undefined;
		}
	};

	pi.on("session_start", (event, ctx) => {
		stopSaving?.();
		const entries = ctx.sessionManager.getEntries();
		const latest = new Map<string, Run>();
		for (const entry of entries) if (entry.type === "custom" && entry.customType === RUN_TYPE && isOwnRun(entry.data as Run)) latest.set((entry.data as Run).id, entry.data as Run);
		const runs = [...latest.values()];
		const recent = new Set(runs.slice(-RECENT_RUNS_KEPT).map((run) => run.id));
		const lost = registry.restore(runs, (run) => isRetained(run, recent));
		for (const run of lost) {
			save(run);
			if (event.reason === "reload" && reloadRequested() && run.endedBy === "reload" && canResume(run)) continue;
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
		const settings = (pi.getSettings?.() as { llmPrompts?: { forks?: { checkInMinutes?: number } } } | undefined)?.llmPrompts?.forks;
		const minutes = settings?.checkInMinutes ?? DEFAULT_CHECK_IN_MINUTES;
		const note = minutes > 0 ? background.checkIns(minutes * MINUTE_MS) : undefined;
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
