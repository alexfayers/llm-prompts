// Records which pi sessions are AFK as files in `pi-context/afk` of the pi agent directory, which scale the fork and review limits by `afkFactor` of `pi-context/forks.json` while a live process has one.
import fs from "node:fs";
import path from "node:path";
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";

const afkDir = (agentDir: string) => path.join(agentDir, "pi-context", "afk");

/** The start time of process `pid` in clock ticks, or undefined where /proc has none. */
const processStart = (pid: number): number | undefined => {
	const tick = Number(fs.readFileSync(`/proc/${pid}/stat`, "utf8").split(")").pop()?.trim().split(/\s+/)[19]);
	return tick > 0 ? tick : undefined;
};

const tryProcessStart = (pid: number) => {
	try {
		return processStart(pid);
	} catch {}
};

/** Whether `file` names a live process. Deletes it when the process is dead or the file is invalid. */
function live(file: string): boolean {
	let ok = false;
	try {
		const [pid, ...start] = fs.readFileSync(file, "utf8").trim().split(/\s+/).map(Number);
		if (Number.isInteger(pid) && pid > 0 && start.length <= 1 && start.every((tick) => Number.isInteger(tick) && tick > 0)) {
			try {
				process.kill(pid, 0);
				ok = true;
			} catch (error) {
				ok = (error as NodeJS.ErrnoException).code === "EPERM";
			}
			const started = tryProcessStart(pid);
			ok = ok && (start.length === 0 || started === undefined || started === start[0]);
		}
	} catch {
		return false;
	}
	if (!ok) fs.rmSync(file, { force: true });
	return ok;
}

/** Writes the AFK state file of `sessionId` holding this process's id and start time when `on`, else removes it. */
export function writeAfkState(agentDir: string, sessionId: string, on: boolean): void {
	const file = path.join(afkDir(agentDir), `${sessionId}.pid`);
	try {
		if (on) {
			fs.mkdirSync(afkDir(agentDir), { recursive: true });
			const temp = `${file}.tmp`;
			fs.writeFileSync(temp, [process.pid, tryProcessStart(process.pid)].filter(Boolean).join(" "));
			fs.renameSync(temp, file);
		} else fs.rmSync(file, { force: true });
	} catch {}
}

/** Whether a live process has an AFK state file. */
export function afkActive(agentDir: string): boolean {
	try {
		return fs.readdirSync(afkDir(agentDir)).filter((name) => name.endsWith(".pid")).map((name) => live(path.join(afkDir(agentDir), name))).includes(true);
	} catch {
		return false;
	}
}

/** `base` scaled by `factor` while a live process is AFK, rounded down to at least 1, else `base`. Ignores a `factor` that is not a positive number. */
export function afkScaled(base: number, factor: unknown, agentDir: string): number {
	return typeof factor === "number" && factor > 0 && afkActive(agentDir) ? Math.max(1, Math.floor(base * factor)) : base;
}

/** Keeps the state file of the session in step with `isAfk` at each turn end and session start, removes it at shutdown, and returns whether the session was AFK at the last of those. */
export function registerAfkState(pi: ExtensionAPI, agentDir: string, isAfk: (ctx: ExtensionContext) => boolean): () => boolean {
	let afk = false;
	const sync = (ctx: ExtensionContext) => {
		const now = isAfk(ctx);
		if (now !== afk || now) writeAfkState(agentDir, ctx.sessionManager.getSessionId(), now);
		afk = now;
	};
	pi.on("session_start", (_event, ctx) => sync(ctx));
	pi.on("turn_end", (_event, ctx) => sync(ctx));
	pi.on("session_shutdown", (_event, ctx) => {
		afk = false;
		writeAfkState(agentDir, ctx.sessionManager.getSessionId(), false);
	});
	return () => afk;
}
