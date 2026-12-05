// Caches ctx.getContextUsage per session, leaf, entry count, model and routed context window, so footers that read it on every render do not rebuild the session projection each time.
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { branchOf } from "./pi-context/branch.ts";

type Usage = ReturnType<ExtensionContext["getContextUsage"]>;

// Events in which footers read the usage. Agent-directory extensions load before package extensions, so these handlers wrap the ctx first.
const EVENTS = [
	"after_provider_response",
	"agent_end",
	"agent_settled",
	"agent_start",
	"message_end",
	"message_start",
	"message_update",
	"model_select",
	"session_before_compact",
	"session_before_fork",
	"session_before_switch",
	"session_before_tree",
	"session_compact",
	"session_info_changed",
	"session_shutdown",
	"session_start",
	"session_tree",
	"thinking_level_select",
	"tool_execution_end",
	"tool_execution_start",
	"turn_start",
] as const;

type Routed = { provider: string; model: string } | undefined;

const cached = new WeakMap<object, { key: string; routed: Routed; usage: Usage }>();

// The model of the latest successful response, which core reads the context window from when the selected model is virtual.
function latestResponse(session: ExtensionContext["sessionManager"]): Routed {
	const branch = branchOf(session);
	for (let index = branch.length - 1; index >= 0; index--) {
		const message = (branch[index] as any).message;
		if (message?.role === "assistant" && message.stopReason !== "error" && message.stopReason !== "aborted") return { provider: message.provider, model: message.model };
	}
	return undefined;
}
const wrapped = new WeakSet<object>();

function wrap(ctx: ExtensionContext) {
	if (wrapped.has(ctx)) return;
	wrapped.add(ctx);
	const compute = ctx.getContextUsage;
	const manager = ctx.sessionManager as ExtensionContext["sessionManager"] & { getEntryCount(): number };
	const computeName = manager.getSessionName?.bind(manager);
	let name: { count: number; value: string | undefined } | undefined;
	if (computeName && !wrapped.has(manager)) {
		wrapped.add(manager);
		manager.getSessionName = () => {
			const count = manager.getEntryCount();
			if (name?.count !== count) name = { count, value: computeName() };
			return name.value;
		};
	}
	ctx.getContextUsage = () => {
		const session = ctx.sessionManager as ExtensionContext["sessionManager"] & { getEntryCount(): number };
		const model = ctx.model;
		const base = [session.getSessionId(), session.getLeafId(), session.getEntryCount(), model?.provider, model?.id, model?.contextWindow].join("\0");
		const keyOf = (routed: Routed) => `${base}\0${routed && ctx.modelRegistry.find(routed.provider, routed.model)?.contextWindow}`;
		const hit = cached.get(session);
		if (hit && hit.key === keyOf(hit.routed)) return hit.usage;
		const routed = latestResponse(session);
		const usage = compute();
		cached.set(session, { key: keyOf(routed), routed, usage });
		return usage;
	};
}

export default function (pi: ExtensionAPI) {
	for (const event of EVENTS) pi.on(event as any, (_event: unknown, ctx: ExtensionContext) => wrap(ctx));
}
