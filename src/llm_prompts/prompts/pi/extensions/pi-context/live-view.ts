// Shows the live background forks, and the finished ones until main reads their result and answers their asks, above the editor. UI only: nothing reaches the model.
import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { truncateToWidth, visibleWidth } from "@earendil-works/pi-tui";
import { cacheLeftMs, cacheText, FINISHED, isLive, kindOf, MEMBERS_FILE, registryOf, type Registry, type Run } from "./registry.ts";

type Event = { [key: string]: any };
export type Watchable = { watch(listener: (record: Event) => void): () => void };
type Activity = { turns: number; last?: string; lastCall?: string; watches?: Set<string>; usage?: Usage; streaming?: Event };
type Usage = { context: number; cache: number };
type Paint = { fg(color: string, text: string): string; bold(text: string): string };

const PLAIN: Paint = { fg: (_color, text) => text, bold: (text) => text };
const WARM_COLOR = "warning";
const COLD_COLOR = "mdLink";
const SPINNER = ["\u25d0", "\u25d3", "\u25d1", "\u25d2"];
const LOW_CACHE = 0.8;
const CALL_CHARS = 40;

const WIDGET_KEY = "pi-context-forks";
const COLLAPSE_SHORTCUT = "ctrl+shift+b";
const SNIPPET = 60;
const WATCH_COMMAND = /\bllm-prompts watch\b/;
const showsUi = (ctx: Pick<ExtensionContext, "hasUI">): boolean => ctx.hasUI && !process.env.PI_CONTEXT_CHILD;
const CLOCK_MS = 1000;
/** The most fork rows, not counting the header and summary rows, the widget draws before it collapses to one summary line on its own. */
const MAX_ROWS = 8;

const short = (text: string, max = SNIPPET): string => {
	const flat = text.replace(/\s+/g, " ").trim();
	return flat.length > max ? `${flat.slice(0, max - 3)}...` : flat;
};
const homePath = (file: string): string => {
	const relative = path.relative(process.cwd(), file);
	if (!relative.startsWith("..") && !path.isAbsolute(relative)) return relative || ".";
	return tilde(file);
};
const tilde = (file: string): string => {
	const home = os.homedir();
	return file === home || file.startsWith(`${home}/`) ? `~${file.slice(home.length)}` : file;
};
const targetText = (run: Run): string => (run.target ? ` \u00b7 ${path.basename(run.target)}` : "");
const argOf = (args: Event): string | undefined => {
	if (typeof args.command === "string") return args.command;
	if (typeof args.path === "string") return homePath(args.path);
	const first = Object.values(args).find((value) => typeof value === "string");
	return typeof first === "string" ? first : undefined;
};
const stripCd = (command: string): string => command.replace(/^cd\s+\S+\s*(?:&&|;)\s*/, "");
const call = (name: string, args: unknown): string => {
	const arg = args && typeof args === "object" ? argOf(args as Event) : undefined;
	const text = arg && name === "bash" ? stripCd(arg) : arg;
	return text ? `${name}: ${short(text, CALL_CHARS)}` : name;
};
const textOf = (message: Event | undefined): string =>
	(Array.isArray(message?.content) ? message.content : []).flatMap((block: Event) => (block.type === "text" ? [block.text] : [])).join(" ");
export const tokens = (count: number): string => (count >= 1_000_000 ? `${+(count / 1_000_000).toFixed(1)}M` : count >= 1000 ? `${Math.round(count / 1000)}k` : String(count));
/** A request's context size and the share of its prompt read from cache. */
const usageOf = (usage: Event | undefined): Usage | undefined => {
	const prompt = (usage?.input ?? 0) + (usage?.cacheRead ?? 0) + (usage?.cacheWrite ?? 0);
	return prompt ? { context: prompt + (usage?.output ?? 0), cache: (usage?.cacheRead ?? 0) / prompt } : undefined;
};
const usageText = (usage: Usage | undefined, window: number | undefined, paint: Paint): string => {
	if (!usage) return "";
	const bigContext = window !== undefined && usage.context > window / 2;
	return paint.fg(bigContext ? "warning" : "dim", ` \u00b7 ctx ${tokens(usage.context)}${window ? `/${tokens(window)}` : ""}`) + (usage.cache < LOW_CACHE ? paint.fg("error", ` \u00b7 cache ${Math.round(usage.cache * 100)}%`) : "");
};
/** A cold worker's model, found through its provider/id string. */
export const findModel = (model: string, registry: ExtensionContext["modelRegistry"] | undefined) => {
	const slash = model.indexOf("/");
	if (slash < 0 || !registry) return undefined;
	const provider = model.slice(0, slash);
	const id = model.slice(slash + 1);
	return registry.find(provider, id) ?? (id.includes(":") ? registry.find(provider, id.slice(0, id.lastIndexOf(":"))) : undefined);
};
/** A cold worker's own context window; falls back to main's for a session fork. */
const modelWindow = (model: string, registry: ExtensionContext["modelRegistry"] | undefined): number | undefined => findModel(model, registry)?.contextWindow;
const windowFor = (run: Run, registry: ExtensionContext["modelRegistry"] | undefined, mainWindow: number | undefined): number | undefined => (run.model ? modelWindow(run.model, registry) : mainWindow);
/** A cold worker's model as its tier (`sonnet`, `opus`, `haiku`), or its id without the provider and a Bedrock-style `anthropic.` prefix. */
const shortModel = (model: string): string => {
	const id = model.slice(model.indexOf("/") + 1);
	return id.match(/opus|sonnet|haiku/)?.[0] ?? (id.startsWith("anthropic.") ? id.slice("anthropic.".length) : id);
};
const roleTag = (run: Run, paint: Paint): string => paint.fg(run.model ? COLD_COLOR : WARM_COLOR, `[${kindOf(run)}${run.model ? ` \u00b7 ${shortModel(run.model)}` : ""}]`);
/** The status glyph of a finished run's row. */
const FINISH_GLYPH: Record<string, string> = { done: "\u2713", "found-it": "\u2713", blocked: "!" };
/** The theme color for a finished run's status in the summary row. */
const FINISH_COLOR: Record<string, string> = { done: "success", "found-it": "success", blocked: "warning", failed: "error", lost: "error" };
/** The finished runs as one row, such as `3 done, 1 blocked, cache 2-5m` joined by middle dots, each count in its outcome's color. */
const summaryRow = (runs: Run[], now: number, paint: Paint): string => {
	const counts = FINISHED.flatMap((state) => {
		const count = runs.filter((run) => run.state === state).length;
		return count ? [paint.fg(FINISH_COLOR[state], `${count} ${state}`)] : [];
	});
	const minutes = runs.flatMap((run) => {
		const left = cacheLeftMs(run, now);
		return left ? [Math.ceil(left / 60_000)] : [];
	});
	const low = Math.min(...minutes);
	const high = Math.max(...minutes);
	const cache = minutes.length ? ` \u00b7 cache ${low === high ? low : `${low}-${high}`}m` : runs.some((run) => run.lastRequestAt !== undefined) ? ` \u00b7 ${cacheText(0)}` : "";
	return `${counts.join(paint.fg("dim", " \u00b7 "))}${paint.fg("dim", cache)}`;
};
export const membersOf = (files: string): Run[] => {
	try {
		return JSON.parse(fs.readFileSync(path.join(files, MEMBERS_FILE), "utf8")) as Run[];
	} catch {
		return [];
	}
};
const elapsed = (ms: number): string => {
	const seconds = Math.max(0, Math.round(ms / 1000));
	const pad = (count: number) => String(count).padStart(2, "0");
	if (seconds >= 3600) return `${Math.floor(seconds / 3600)}h${pad(Math.floor(seconds / 60) % 60)}m`;
	return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m${pad(seconds % 60)}s`;
};

export class LiveView {
	private activity = new Map<string, Activity>();
	private render: (() => void) | undefined;
	private unbind: (() => void) | undefined;
	private clock: ReturnType<typeof setInterval> | undefined;
	/** The mounted widget's TUI, which repaints it in place, its theme and its lines, or undefined while no widget is mounted. */
	private painted: { tui: { requestRender(): void } | undefined; theme: Paint; lines: string[] } | undefined;
	private mounted = false;

	private registry: Registry;
	private modelRegistry: ExtensionContext["modelRegistry"] | undefined;
	/** Whether the widget shows one summary line in place of the fork rows, or undefined to collapse only past `MAX_ROWS` rows. */
	collapsed: boolean | undefined;
	private tooTall = false;
	/** The context window shown against each fork's context size, for a run sharing main's model. */
	window: number | undefined;

	/** Whether main has received the run's unread result. */
	private received: (run: Run) => boolean;

	constructor(registry: Registry = registryOf(), received: (run: Run) => boolean = () => false) {
		this.registry = registry;
		this.received = received;
	}

	/** Follows a background fork's child events until the run ends. */
	watch(runId: string, child: Watchable): void {
		const offChild = child.watch((record) => this.record(runId, record));
		const offRun = this.registry.onChange((run) => {
			if (run.id !== runId || isLive(run)) return;
			offChild();
			offRun();
			this.activity.delete(runId);
		});
	}

	/** The part of a live fork's transcript its session file may not hold yet: its last assistant message, streamed or ended. */
	pending(runId: string): Event[] {
		const { streaming } = this.activity.get(runId) ?? { turns: 0 };
		return streaming ? [streaming] : [];
	}

	/** The turns a live fork's child took, its last tool call, and whether an `llm-prompts watch` call is still running. */
	progress(runId: string): { turns: number; lastCall?: string; watching: boolean } {
		const { turns, lastCall, watches } = this.activity.get(runId) ?? { turns: 0 };
		return { turns, lastCall, watching: Boolean(watches?.size) };
	}

	/** The live runs and the finished ones main has not received, or undefined when there are none. */
	private visibleRuns(): { live: Run[]; unread: Run[] } | undefined {
		const live = this.registry.live();
		const unread = this.registry.all().filter((run) => FINISHED.includes(run.state) && run.unread && !this.received(run));
		return live.length || unread.length ? { live, unread } : undefined;
	}

	/** The widget lines, or undefined when no background fork is live or still cached. */
	lines(now = Date.now(), paint: Paint = PLAIN, width = Number.POSITIVE_INFINITY): string[] | undefined {
		const visible = this.visibleRuns();
		if (!visible) return undefined;
		const { live, unread } = visible;
		const members = live.flatMap((run) => (run.role === "team" && run.files ? membersOf(run.files) : []));
		const byId = new Map<string, Run>();
		const byOwnerName = new Map<string, Run[]>();
		for (const run of [...this.registry.all(), ...members]) {
			if (!byId.has(run.id)) byId.set(run.id, run);
			const key = `${run.owner}\0${run.name}`;
			const same = byOwnerName.get(key);
			if (same) same.push(run);
			else byOwnerName.set(key, [run]);
		}
		const sourceOf = (run: Run) => {
			const sources = (byOwnerName.get(`${run.owner}\0${run.from}`) ?? []).filter((other) => other.id !== run.id);
			return sources.find((other) => other.cacheKey === run.cacheKey) ?? sources[0];
		};
		const parentOf = (run: Run): Run | undefined => (run.from && sourceOf(run)) || (run.owner === undefined ? undefined : byId.get(run.owner));
		const shown = new Set<Run>([...live, ...members.filter(isLive)]);
		for (const run of shown) for (let parent = parentOf(run); parent && !shown.has(parent); parent = parentOf(parent)) shown.add(parent);
		const childrenOf = new Map<Run | undefined, Run[]>();
		for (const run of shown) {
			const parent = parentOf(run);
			const siblings = childrenOf.get(parent);
			if (siblings) siblings.push(run);
			else childrenOf.set(parent, [run]);
		}
		const fit = (line: string) => (Number.isFinite(width) ? truncateToWidth(line, width) : line);
		this.tooTall = shown.size > MAX_ROWS;
		if (this.collapsed ?? this.tooTall) {
			const running = [...shown].filter((run) => isLive(run) && !run.queued);
			const queued = [...shown].filter((run) => isLive(run) && run.queued).length;
			const roles = [...new Set(running.map(kindOf))].map((role) => {
				const count = running.filter((run) => kindOf(run) === role).length;
				return `${count} ${role}${count === 1 ? "" : "s"}`;
			});
			const parts = [running.length ? `${running.length} fork${running.length === 1 ? "" : "s"} running: ${roles.join(", ")}` : "", queued ? `${queued} queued` : "", unread.length ? summaryRow(unread, now, paint) : "", paint.fg("dim", `${COLLAPSE_SHORTCUT} expands`)];
			return [fit(parts.filter(Boolean).join(paint.fg("dim", " \u00b7 ")))];
		}
		const frame = SPINNER[Math.floor(now / CLOCK_MS) % SPINNER.length];
		const row = (run: Run, prefix: string): string => {
			if (!isLive(run)) return fit(paint.fg("dim", `${prefix}${FINISH_GLYPH[run.state] ?? "\u2717"} ${run.name} ${roleTag(run, PLAIN)} ${run.state}`));
			const activity = this.activity.get(run.id);
			const turns = activity?.turns ?? 0;
			const glyph = run.queued ? paint.fg("dim", "\u25cb") : run.state === "landing" ? paint.fg("success", "\u21b3") : paint.fg("accent", frame);
			const counted = this.registry.get(run.id) ? ` \u00b7 ${turns} turn${turns === 1 ? "" : "s"}` : "";
			const meta = paint.fg("dim", `${run.queued ? "queued" : `${elapsed(now - run.startedAt)}${counted}`}${targetText(run)}`) + usageText(activity?.usage, windowFor(run, this.modelRegistry, this.window), paint) + (run.state === "landing" ? paint.fg("dim", " \u00b7 landing") : "") + (run.next ? paint.fg("dim", ` \u00b7 next: ${run.next}`) : "");
			const head = `${prefix}${glyph} ${paint.fg("accent", paint.bold(run.name))} ${roleTag(run, paint)}`;
			const details = `${meta}${activity?.last ? `  ${paint.fg("muted", activity.last)}` : ""}`;
			return fit(Number.isFinite(width) ? `${head} ${truncateToWidth(details, Math.max(0, width - visibleWidth(head) - 1))}` : `${head} ${details}`);
		};
		const drawn = new Set<Run>();
		const tree = (children: Run[], indent = "", nested = false): string[] =>
			children.flatMap((run, index) => {
				const last = index === children.length - 1;
				drawn.add(run);
				return [row(run, nested ? `${indent}${last ? "\u2514" : "\u251c"} ` : ""), ...tree((childrenOf.get(run) ?? []).filter((other) => !drawn.has(other)), nested ? `${indent}${last ? "  " : "\u2502 "}` : "  ", true)];
			});
		const roots = tree(childrenOf.get(undefined) ?? []);
		const looped = [...shown].flatMap((run) => (drawn.has(run) ? [] : tree([run])));
		const rest = unread.filter((run) => !shown.has(run));
		return [fit(paint.fg("dim", "Background forks")), ...roots, ...looped, ...(rest.length ? [fit(summaryRow(rest, now, paint))] : [])];
	}

	/** Shows the widget in a top-level session with a UI and keeps it current. */
	bind(ctx: ExtensionContext): void {
		if (!showsUi(ctx)) return;
		this.window = ctx.model?.contextWindow;
		this.modelRegistry = ctx.modelRegistry;
		this.mounted = false;
		this.render = () => {
			const visible = Boolean(this.visibleRuns());
			if (visible !== this.mounted) {
				this.mounted = visible;
				this.painted = undefined;
				ctx.ui.setWidget(
					WIDGET_KEY,
					visible
						? (tui, theme) => {
								const painted = (this.painted = { tui, theme, lines: this.lines(Date.now(), theme) ?? [] });
								return { render: (width: number) => painted.lines.map((line) => truncateToWidth(line, width)), invalidate: () => void (painted.lines = this.lines(Date.now(), theme) ?? []) };
							}
						: undefined,
				);
			} else if (this.painted) {
				const lines = this.lines(Date.now(), this.painted.theme) ?? [];
				if (lines.join("\n") !== this.painted.lines.join("\n")) {
					this.painted.lines = lines;
					this.painted.tui?.requestRender();
				}
			}
			this.tick(this.registry.live().length > 0);
		};
		this.unbind?.();
		this.unbind = this.registry.onChange(() => this.schedule());
		this.render();
	}

	/** Collapses an expanded fork list or expands a collapsed one, and renders it again. */
	toggle(): void {
		this.collapsed = !(this.collapsed ?? this.tooTall);
		this.refresh();
	}

	/** Renders the widget again, such as once main has received results. */
	refresh(): void {
		this.render?.();
	}

	/** Renders the widget now where it shows or hides, or no clock runs, and else leaves it to the next clock tick. */
	private schedule(): void {
		if (!this.clock || Boolean(this.visibleRuns()) !== this.mounted) this.render?.();
	}

	/** Stops rendering into a session that has ended. */
	release(): void {
		this.unbind?.();
		this.unbind = undefined;
		this.render = undefined;
		this.painted = undefined;
		this.tick(false);
	}

	/** Keeps the elapsed times current while a background fork is live. */
	private tick(live: boolean): void {
		if (live && !this.clock) {
			this.clock = setInterval(() => this.render?.(), CLOCK_MS);
			this.clock.unref();
		} else if (!live && this.clock) {
			clearInterval(this.clock);
			this.clock = undefined;
		}
	}

	/** Shows `text` as a fork's activity until its next step, or clears it. */
	note(runId: string, text: string | undefined): void {
		this.activity.set(runId, { ...(this.activity.get(runId) ?? { turns: 0 }), last: text });
		this.schedule();
	}

	private record(runId: string, record: Event): void {
		const activity = this.activity.get(runId) ?? { turns: 0 };
		if (record.message?.role === "assistant" && ["message_update", "message_end"].includes(record.type)) activity.streaming = record.message;
		if (record.type === "message_update") return void this.activity.set(runId, activity);
		if (record.type === "tool_execution_start") {
			activity.last = activity.lastCall = call(record.toolName, record.args);
			if (WATCH_COMMAND.test(record.args?.command ?? "")) (activity.watches ??= new Set()).add(record.toolCallId);
		} else if (record.type === "tool_execution_end") activity.watches?.delete(record.toolCallId);
		else if (record.type === "message_end" && record.message?.role === "assistant") {
			activity.turns++;
			activity.usage = usageOf(record.message.usage) ?? activity.usage;
			const text = textOf(record.message);
			if (text.trim()) activity.last = short(text);
		} else return;
		this.activity.set(runId, activity);
		this.schedule();
	}
}

export function registerLiveView(pi: ExtensionAPI, view: LiveView) {
	pi.on("session_start", (_event, ctx) => view.bind(ctx));
	pi.on("turn_end", () => view.refresh());
	pi.on("session_shutdown", () => view.release());
	pi.registerShortcut(COLLAPSE_SHORTCUT, {
		description: "Collapse or expand the background fork list",
		handler: () => view.toggle(),
	});
}
