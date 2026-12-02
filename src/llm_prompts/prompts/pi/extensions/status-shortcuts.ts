// Answers the bare words status and asks from git and the pinned asks without a model call.
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { listAsks, openAsks } from "./pending-asks.ts";
import { forkRegistry } from "./pi-context/registry.ts";

const UNAVAILABLE = "unavailable";
const liveForks = () => forkRegistry()?.live() ?? [];
const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;

function formatGit(porcelain: string | undefined): string {
	if (porcelain === undefined) return UNAVAILABLE;
	const [header = "", ...changes] = porcelain.split("\n").filter(Boolean);
	const [, branch, tracking] = /^## (.+?)(?:\.\.\.\S+)?(?: \[(.+)\])?$/.exec(header) ?? [];
	return `${branch ?? header}${tracking ? ` [${tracking}]` : ""}, ${changes.length} dirty`;
}

function formatStatus(porcelain: string | undefined, asks: number, forks: { name: string; state: string }[] = []): string {
	const live = forks.length ? [`forks: ${forks.map(({ name, state }) => `${name} ${state}`).join(", ")}`] : [];
	return [`git: ${formatGit(porcelain)}`, `asks: ${count(asks, "pending ask")}`, ...live].join("\n");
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
	const branch = (ctx: ExtensionContext) => ctx.sessionManager.getBranch() as never;
	const views: Record<string, (ctx: ExtensionContext) => Promise<string>> = {
		status: async (ctx) => formatStatus(await readGit(pi), openAsks(branch(ctx)).length, liveForks()),
		asks: async (ctx) => listAsks(branch(ctx)),
	};

	pi.on("input", async (event, ctx) => {
		const name = /^(status|asks)\??$/i.exec(event.text.trim())?.[1].toLowerCase();
		if (!name || event.source === "extension" || !ctx.hasUI) return undefined;
		ctx.ui.notify(await views[name](ctx), "info");
		return { action: "handled" as const };
	});
}
