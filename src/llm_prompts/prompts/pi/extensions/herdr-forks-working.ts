// Shows the Herdr pane as working while background forks run, by loading Herdr's pi integration with a fork-aware view of main's idle state.
// Config: "-extensions/herdr-agent-state.ts" in the pi settings `extensions` list, so pi does not also load the integration itself
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { getAgentDir, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { registryOf } from "./pi-context/registry.ts";

const INTEGRATION = "extensions/herdr-agent-state.ts";
const WRAPPED = new Set(["session_start", "agent_start", "agent_settled"]);
const TESTED_INTEGRATION_VERSION = "9";

type Handler = (event: unknown, ctx: ExtensionContext) => unknown;

export default async function (pi: ExtensionAPI) {
	const file = path.join(getAgentDir(), INTEGRATION);
	if (!fs.existsSync(file)) return;
	const version = /HERDR_INTEGRATION_VERSION=(\d+)/.exec(fs.readFileSync(file, "utf8"))?.[1];
	let excluded = false;
	pi.on("session_start", (_event, ctx) => {
		excluded = Boolean(pi.getSettings().extensions?.includes(`-${INTEGRATION}`));
		if (excluded && version !== TESTED_INTEGRATION_VERSION && ctx.hasUI)
			ctx.ui.notify(`herdr-forks-working: tested with Herdr's pi integration v${TESTED_INTEGRATION_VERSION}, found v${version ?? "unknown"}, so the pane may not show forks as working`, "warning");
	});
	const registry = registryOf();
	const forksRun = () => registry.live().length > 0;
	const handlers = new Map<string, Handler>();
	let main: ExtensionContext | undefined;
	let shownWorking = false;
	const forkAware = (ctx: ExtensionContext) => {
		main = ctx;
		return new Proxy(ctx, {
			get: (target, key) => {
				if (key === "isIdle") return () => target.isIdle() && !forksRun();
				const value = Reflect.get(target, key);
				return typeof value === "function" ? value.bind(target) : value;
			},
		});
	};
	const dispatch = (event: string, handler: Handler, payload: unknown, ctx: ExtensionContext) => {
		const view = forkAware(ctx);
		const idle = view.isIdle();
		if (event !== "agent_settled") shownWorking = event === "agent_start" || !idle;
		else if (idle) shownWorking = false;
		return handler(payload, view);
	};
	const wrapped = new Proxy(pi, {
		get: (target, key) => {
			if (key !== "on") return Reflect.get(target, key);
			return (event: string, handler: Handler) => {
				if (WRAPPED.has(event)) handlers.set(event, handler);
				(target.on as (name: string, wrapper: Handler) => void)(event, (payload, ctx) => {
					if (!excluded) return undefined;
					return WRAPPED.has(event) ? dispatch(event, handler, payload, ctx) : handler(payload, ctx);
				});
			};
		},
	});
	(await import(pathToFileURL(file).href)).default(wrapped);

	const report = () => {
		if (!main?.isIdle() || forksRun() === shownWorking) return;
		const event = forksRun() ? "agent_start" : "agent_settled";
		const handler = handlers.get(event);
		if (handler) void dispatch(event, handler, { type: event }, main);
	};
	let stop: (() => void) | undefined;
	let recheck: ReturnType<typeof setTimeout> | undefined;
	pi.on("session_start", () => {
		if (!excluded) return;
		stop?.();
		stop = registry.onChange(report);
		// pi-context marks runs from before a reload lost in its own session_start, without telling listeners.
		recheck = setTimeout(report, 0);
	});
	pi.on("session_shutdown", () => {
		stop?.();
		clearTimeout(recheck);
		stop = undefined;
		main = undefined;
	});
}
