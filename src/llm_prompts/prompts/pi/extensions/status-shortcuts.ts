// Answers the bare words status and asks from git, the tracked work, the live forks and the pinned asks without a model call.
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { listAsks, openAsks } from "./pending-asks.ts";
import { maxWork } from "./pi-context/fork.ts";
import { forkRegistry } from "./pi-context/registry.ts";
import { sessionWork, type WorkRow } from "./work.ts";
import { branchOf } from "./pi-context/branch.ts";

type Fork = { name: string; state: string; task: string };
type Ask = ReturnType<typeof openAsks>[number];

const UNAVAILABLE = "unavailable";
const liveForks = (): Fork[] => forkRegistry()?.live() ?? [];
const group = (title: string, lines: string[]) => (lines.length ? [`${title}:`, ...lines.map((line) => `  ${line}`)] : [`${title}: none`]);
const line = (row: WorkRow) => `${row.key}: ${row.text}`;
const mentions = (fork: Fork, key: string) => new RegExp(`(?<![\\w.-])${key.replace(/[.]/g, "\\.")}(?![\\w-]|\\.\\w)`).test(fork.task);

function formatGit(porcelain: string | undefined): string {
	if (porcelain === undefined) return UNAVAILABLE;
	const [header = "", ...changes] = porcelain.split("\n").filter(Boolean);
	const [, branch, tracking] = /^## (.+?)(?:\.\.\.\S+)?(?: \[(.+)\])?$/.exec(header) ?? [];
	return `${branch ?? header}${tracking ? ` [${tracking}]` : ""}, ${changes.length} dirty`;
}

/** The git line, a `work A/N` header, then the doing asks with their live forks, the queued asks, and the waiting asks with the pinned asks. A fork goes under the ask named after it, else under each ask its task names. */
function formatStatus(porcelain: string | undefined, rows: WorkRow[], asks: Ask[], forks: Fork[]): string {
	const of = (status: WorkRow["status"]) => rows.filter((row) => row.status === status);
	const keys = new Set(rows.map((row) => row.key));
	const linked = new Set<Fork>();
	const doing = of("doing").map((row) => {
		const own = forks.filter((fork) => fork.name === row.key || (!keys.has(fork.name) && mentions(fork, row.key)));
		for (const fork of own) linked.add(fork);
		return `${line(row)}${own.length ? ` (forks: ${own.map(({ name, state }) => `${name} ${state}`).join(", ")})` : ""}`;
	});
	return [
		`git: ${formatGit(porcelain)}`,
		`work ${of("doing").length}/${maxWork()}`,
		...group("doing", [...doing, ...forks.filter((fork) => !linked.has(fork)).map(({ name, state }) => `fork ${name} ${state}`)]),
		...group("queued", of("queued").map(line)),
		...group("waiting on you", [...of("waiting").map(line), ...asks.map(({ id, text }) => `ask ${id}: ${text}`)]),
	].join("\n");
}

async function readGit(pi: ExtensionAPI): Promise<string | undefined> {
	try {
		const result = await pi.exec("git", ["status", "--short", "--branch"]);
		return result.code === 0 ? result.stdout : undefined;
	} catch {
		return undefined;
	}
}

export default function (pi: ExtensionAPI) {
	const branch = (ctx: ExtensionContext) => branchOf(ctx.sessionManager) as never;
	const views: Record<string, (ctx: ExtensionContext) => Promise<string>> = {
		status: async (ctx) => formatStatus(await readGit(pi), sessionWork(ctx), openAsks(branch(ctx)), liveForks()),
		asks: async (ctx) => listAsks(branch(ctx)),
	};

	pi.on("input", async (event, ctx) => {
		const name = /^(status|asks)\??$/i.exec(event.text.trim())?.[1].toLowerCase();
		if (!name || event.source === "extension" || !ctx.hasUI) return undefined;
		ctx.ui.notify(await views[name](ctx), "info");
		return { action: "handled" as const };
	});
}
