// Tracks the user's asks of this session in a file with a cap on how many are in progress, shows them above the editor, and offers a new session the open asks of ended sessions in the same repo.
// Config: maxWork in pi-context/forks.json (see pi-context/fork.ts). Asks are stored in work/<sha1 of the git toplevel>/<session id>.json in the pi agent directory.
// Env: PI_CONTEXT_CHILD (set in a delegate, which tracks no asks)
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { getAgentDir } from "@earendil-works/pi-coding-agent";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { maxWork } from "./pi-context/fork.ts";
import { panel } from "./pi-context/panel.ts";
import { forkRegistry } from "./pi-context/registry.ts";

const WIDGET_KEY = "work";
const PICKUP_TYPE = "work-pickup";
const KEY_PATTERN = /^[a-z0-9][a-z0-9._-]{0,39}$/;
const DONE_KEEP_MS = 24 * 60 * 60 * 1000;
const STATUSES = ["doing", "queued", "waiting"] as const;

type Status = (typeof STATUSES)[number] | "done";
/** A waiting ask waits on the user, or with `on: "pr"` only on its PR's CI, review or merge. */
export type WorkRow = { key: string; text: string; task?: string; status: Status; at: number; on?: "pr" };
type WorkFile = { pid: number; rows: WorkRow[] };
type Session = Pick<ExtensionContext, "cwd" | "sessionManager">;

const toplevels = new Map<string, string>();
const toplevel = (cwd: string) => {
	if (!toplevels.has(cwd)) {
		let top = path.resolve(cwd);
		try {
			top = execFileSync("git", ["rev-parse", "--show-toplevel"], { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim() || top;
		} catch {}
		toplevels.set(cwd, top);
	}
	return toplevels.get(cwd)!;
};
const repoDir = (cwd: string) => path.join(getAgentDir(), "work", createHash("sha1").update(toplevel(cwd)).digest("hex"));
const fileOf = (cwd: string, sessionId: string) => path.join(repoDir(cwd), `${sessionId}.json`);

function readFile(file: string): WorkFile {
	try {
		const parsed = JSON.parse(fs.readFileSync(file, "utf8")) as Partial<WorkFile>;
		return { pid: parsed.pid ?? 0, rows: Array.isArray(parsed.rows) ? parsed.rows : [] };
	} catch {
		return { pid: 0, rows: [] };
	}
}

function writeFile(file: string, rows: WorkRow[], pid = process.pid, now = Date.now()): void {
	const kept = rows.filter((row) => row.status !== "done" || now - row.at < DONE_KEEP_MS);
	if (!kept.length) return fs.rmSync(file, { force: true });
	fs.mkdirSync(path.dirname(file), { recursive: true });
	const temp = `${file}.${process.pid}.tmp`;
	fs.writeFileSync(temp, `${JSON.stringify({ pid, rows: kept }, null, 2)}\n`);
	fs.renameSync(temp, file);
}

const alive = (pid: number) => {
	if (pid <= 0) return false;
	try {
		process.kill(pid, 0);
		return true;
	} catch (error) {
		return (error as NodeJS.ErrnoException).code === "EPERM";
	}
};

/** The asks of this session, in the order they were added. */
export const sessionWork = ({ cwd, sessionManager }: Session): WorkRow[] => readFile(fileOf(cwd, sessionManager.getSessionId())).rows;

/** The open asks in the files of other sessions of the same repo that have ended (an earlier session of this process, or one whose process is gone), with their files. */
function endedWork({ cwd, sessionManager }: Session): (WorkFile & { file: string })[] {
	const own = fileOf(cwd, sessionManager.getSessionId());
	const dir = repoDir(cwd);
	let names: string[] = [];
	try {
		names = fs.readdirSync(dir).filter((name) => name.endsWith(".json"));
	} catch {}
	return names
		.map((name) => path.join(dir, name))
		.filter((file) => file !== own)
		.map((file) => ({ file, ...readFile(file) }))
		.filter(({ pid, rows }) => (pid === process.pid || !alive(pid)) && rows.some((row) => row.status !== "done"));
}

type Fork = { name: string; task: string; work?: string; endedAt?: number };
const mentions = (fork: Fork, key: string) => new RegExp(`(?<![\\w.-])${key.replace(/[.]/g, "\\.")}(?![\\w-]|\\.\\w)`).test(fork.task);

/** The forks working an ask: one whose work names it. A fork without work counts when it is named after the ask, or its task names the ask while no ask bears the fork's name. */
export const ownForks = <T extends Fork>(row: WorkRow, rows: WorkRow[], forks: T[]): T[] =>
	forks.filter((fork) => (fork.work ? fork.work === row.key : fork.name === row.key || (!rows.some((other) => other.key === fork.name) && mentions(fork, row.key))));

const keysOf = (rows: WorkRow[], status: Status) => rows.filter((row) => row.status === status).map((row) => row.key);
const active = (rows: WorkRow[]) => keysOf(rows, "doing").length;

/** The asks grouped by status, leaving out empty groups. */
const workGroups = (rows: WorkRow[]) => STATUSES.map((status) => [status, keysOf(rows, status)] as const).filter(([, keys]) => keys.length);

const STATUS_COLOR = { doing: "accent", queued: "dim", waiting: "warning" } as const;

const capLine = (rows: WorkRow[], key: string) =>
	`We're already working on ${active(rows)} things: ${keysOf(rows, "doing").join(", ")}. I've queued ${key} and will start it when one finishes.`;

/** Whether this session's doing asks fill the work cap. */
export const workFull = (ctx: Session) => active(sessionWork(ctx)) >= maxWork();

/** `[work: A/N | queued: c]` for the asks of this session, or "" when none is open. */
export function workNote(ctx: Session): string {
	const rows = sessionWork(ctx);
	if (!rows.some((row) => row.status !== "done")) return "";
	const queued = keysOf(rows, "queued");
	const stale = staleNote(ctx, true);
	return `[work: ${active(rows)}/${maxWork()}${queued.length ? ` | queued: ${queued.join(", ")}` : ""}${stale ? ` | stale: ${stale}` : ""}]`;
}

function refresh(ctx: Session & Pick<ExtensionContext, "hasUI" | "ui">): void {
	if (!ctx.hasUI) return;
	const rows = sessionWork(ctx);
	const groups = workGroups(rows);
	ctx.ui.setWidget(
		WIDGET_KEY,
		groups.length
			? panel((theme) => ({
					title: "Work",
					meta: `${active(rows)}/${maxWork()}`,
					rows: groups.map(([status, keys]) => ({ label: theme.fg(STATUS_COLOR[status], status), text: keys })),
				}))
			: undefined,
	);
}

function pickup(ctx: Session): string | undefined {
	const ended = endedWork(ctx).flatMap(({ rows }) => rows);
	if (!ended.length) return undefined;
	const doing = keysOf(ended, "doing");
	const rest = ["queued", "waiting"].map((status) => [status, keysOf(ended, status as Status)] as const).filter(([, keys]) => keys.length);
	const groups = [...(doing.length ? [`doing ${doing.join(", ")}`] : []), ...rest.map(([status, keys]) => `${status} ${keys.join(", ")}`)].join(" | ");
	return `Open work of ended sessions: ${groups}. MUST adopt each with \`work start\` or end it with \`work done\` or \`work drop\`, then start queued asks while a slot is free.`;
}

const PROCESS_LIST_CHANNEL = "processes:request:list";
const LIVE_PROCESS = new Set(["running", "terminating", "terminate_timeout"]);
let events: ExtensionAPI["events"] | undefined;

/** The live background processes, as fork-like entries whose task is their command. Empty where no process extension answers. */
function liveProcesses(): (Fork & { state: string })[] {
	const list: { name: string; command: string; status: string }[] = [];
	try {
		events?.emit(PROCESS_LIST_CHANNEL, { reply: (result: typeof list) => list.push(...result) });
	} catch {}
	return list.filter(({ status }) => LIVE_PROCESS.has(status)).map(({ name, command }) => ({ name, task: `${name} ${command}`, state: "running" }));
}

/** The asks of this session whose status no longer fits their forks: a doing ask whose forks all finished (or, with `unstaffed`, that has no live fork or process), and a waiting ask with a fork that finished since it waited. */
function staleAsks(ctx: Session, unstaffed = false): { key: string; reason: string }[] {
	const rows = sessionWork(ctx);
	const runs = forkRegistry();
	const processes = liveProcesses();
	const live = new Set<Fork>([...(runs?.live() ?? []), ...processes]);
	return rows.flatMap((row) => {
		const own = ownForks(row, rows, [...(runs?.all() ?? []), ...processes]);
		if (row.status === "doing" && !own.some((fork) => live.has(fork)) && (own.length || unstaffed)) return [{ key: row.key, reason: own.length ? "its forks finished" : "no live fork or process on it" }];
		if (row.status === "waiting" && own.some((fork) => !live.has(fork) && (fork.endedAt ?? 0) > row.at)) return [{ key: row.key, reason: "a fork finished since it waited" }];
		return [];
	});
}

const staleNote = (ctx: Session, unstaffed = false) =>
	staleAsks(ctx, unstaffed)
		.map(({ key, reason }) => `${key} (${reason})`)
		.join(", ");

export default function (pi: ExtensionAPI) {
	if (process.env.PI_CONTEXT_CHILD) return;
	events = pi.events;
	let offered = false;

	pi.on("session_start", (_event, ctx) => {
		offered = false;
		refresh(ctx);
	});

	pi.on("before_agent_start", (_event, ctx) => {
		const stale = staleNote(ctx, true);
		const content = [offered ? undefined : pickup(ctx), stale && `Stale asks, MUST update each with \`work wait\`, \`work done\`, \`work drop\` or a new fork: ${stale}`].filter(Boolean).join("\n");
		offered = true;
		if (content) return { message: { customType: PICKUP_TYPE, content, display: false } };
	});

	pi.registerTool({
		name: "work",
		label: "Work",
		description: `Track the user's asks of this session, at most the installed cap (maxWork) in progress. add <key> <text> [task] starts an ask, or queues it at the cap and returns the line to tell the user. start <key> claims a queued or waiting ask. start, done and drop also act on an ask an ended session left. done <key> ends an ask and names the next queued one. wait <key> [on] marks an ask as blocked on the user, or with on pr as waiting only on its PR's CI, review or merge once its fork ended. drop <key> removes it. move <key> [before] puts a queued ask first in the queue, or just before the queued ask named in before. list shows every ask.`,
		parameters: Type.Object({
			action: Type.Union([Type.Literal("add"), Type.Literal("start"), Type.Literal("done"), Type.Literal("wait"), Type.Literal("drop"), Type.Literal("move"), Type.Literal("list")]),
			key: Type.Optional(Type.String({ description: "Short slug, such as fix-login. Required except for list" })),
			text: Type.Optional(Type.String({ description: "What the user asked, for add" })),
			task: Type.Optional(Type.String({ description: "The planned memory task/ name, for add" })),
			before: Type.Optional(Type.String({ description: "The queued ask to move key in front of, for move. Omit to move key first" })),
			on: Type.Optional(Type.Union([Type.Literal("user"), Type.Literal("pr")], { description: "For wait: user (default), or pr when the ask waits only on its PR's CI, review or merge" })),
		}),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			const file = fileOf(ctx.cwd, ctx.sessionManager.getSessionId());
			const rows = readFile(file).rows;
			const cap = maxWork();
			const reply = (text: string) => {
				refresh(ctx);
				const stale = staleNote(ctx);
				return { content: [{ type: "text" as const, text: stale ? `${text}\nStale asks, MUST update each with \`work wait\`, \`work done\`, \`work drop\` or a new fork: ${stale}` : text }], details: {} };
			};
			if (params.action === "list") return reply(rows.map((row) => `${row.status} ${row.key}: ${row.text}`).join("\n") || "no asks");
			const key = params.key ?? "";
			if (!KEY_PATTERN.test(key)) throw new Error(`key must match ${KEY_PATTERN}`);
			let row = rows.find((candidate) => candidate.key === key);
			const save = () => writeFile(file, rows);
			if (params.action === "add") {
				if (!params.text) throw new Error("add needs text");
				if (row && row.status !== "done") throw new Error(`${key} is already ${row.status}`);
				const status = active(rows) < cap ? "doing" : "queued";
				rows.splice(row ? rows.indexOf(row) : rows.length, row ? 1 : 0, { key, text: params.text, ...(params.task ? { task: params.task } : {}), status, at: Date.now() });
				save();
				return reply(status === "doing" ? `started ${key} (${active(rows)}/${cap})` : capLine(rows, key));
			}
			const source = row || params.action === "wait" || params.action === "move" ? undefined : endedWork(ctx).find((ended) => ended.rows.some((candidate) => candidate.key === key && candidate.status !== "done"));
			if (source) {
				const adopted = source.rows.find((candidate) => candidate.key === key)!;
				writeFile(source.file, source.rows.filter((candidate) => candidate !== adopted), source.pid);
				if (params.action === "start") {
					const status = active(rows) < cap ? "doing" : "queued";
					rows.push({ ...adopted, status, at: Date.now() });
					save();
					return reply(status === "doing" ? `started ${key} (${active(rows)}/${cap})` : capLine(rows, key));
				}
				row = { ...adopted, status: "queued" };
				rows.push(row);
			}
			if (!row) throw new Error(`unknown ask "${key}"`);
			if (params.action === "move") {
				const queued = (name: string) => {
					const found = rows.find((candidate) => candidate.key === name);
					if (found?.status !== "queued") throw new Error(found ? `${name} is ${found.status}, not queued` : `unknown ask "${name}"`);
					return found;
				};
				queued(key);
				if (params.before === key) throw new Error("cannot move an ask before itself");
				const anchor = params.before ? queued(params.before) : rows.find((candidate) => candidate.status === "queued")!;
				if (anchor !== row) {
					rows.splice(rows.indexOf(row), 1);
					rows.splice(rows.indexOf(anchor), 0, row);
				}
				save();
				return reply(`queue: ${keysOf(rows, "queued").join(", ")}`);
			}
			if (params.action === "drop") rows.splice(rows.indexOf(row), 1);
			else if (params.action === "start") {
				if (row.status !== "doing" && active(rows) >= cap) {
					if (row.status === "queued") throw new Error(`at the cap of ${cap}: finish or wait an ask first`);
					rows.splice(rows.indexOf(row), 1);
					const first = rows.findIndex((candidate) => candidate.status === "queued");
					rows.splice(first < 0 ? rows.length : first, 0, { ...row, status: "queued", at: Date.now() });
					save();
					return reply(capLine(rows, key));
				}
				row.status = "doing";
			} else row.status = params.action === "done" ? "done" : "waiting";
			if (params.action === "wait" && params.on === "pr") row.on = "pr";
			else delete row.on;
			row.at = Date.now();
			save();
			if (params.action === "start") return reply(`started ${key} (${active(rows)}/${cap})`);
			const next = active(rows) < cap ? keysOf(rows, "queued")[0] : undefined;
			return reply(`${params.action === "drop" ? "dropped" : params.action === "done" ? "done" : row.on ? "waiting on CI, review or merge:" : "waiting on the user:"} ${key}.${next ? ` Next queued: ${next}. Start it now.` : ""}`);
		},
	});
}
