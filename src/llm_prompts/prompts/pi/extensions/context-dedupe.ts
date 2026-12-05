// Shows a repeated hook note, schema hint or 80+ char tool-result paragraph in full once, then as a receipt naming the entry that holds it, and drops an older checkpoint or inline-guard nudge that a newer copy followed in the same request. After a context-fold idle fold it reruns on the folded messages, so no receipt names a folded entry. Reports the chars it saves in each run through session telemetry.
// Env: CONTEXT_DEDUPE (on to send the shortened context, dry to only count the chars it would save, off to do nothing; default dry), CONTEXT_DEDUPE_REFRESH_TOKENS (tokens, at 4 chars each, after the last full copy at which a repeat is sent in full again; default 50000)
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { receipt } from "./already-seen.ts";
import { IDLE_FOLD_EVENT } from "./context-fold.ts";
import { projectedOf } from "./pi-context/branch.ts";

export const SAVED_EVENT = "context-dedupe:saved";
const DEFAULT_REFRESH_TOKENS = 50_000;
const CHARS_PER_TOKEN = 4;
const MIN_PARAGRAPH_CHARS = 80;
const DROPPED = "[a newer copy of this note follows]";
/** Custom messages whose repeats become receipts. */
const NOTE_TYPES = new Set(["cline-hooks", "pi-herdsman-delegation-guidance", "pending-asks-remind", "pending-asks-rule", "load-when", "no-yap", "mcp-hints"]);
/** Tools whose own output is never shortened. */
const OWN_OUTPUT_TOOLS = new Set(["read", "grep", "find", "ls", "bash", "edit"]);
/** Nudges whose numbers change: a block appended to a tool result by checkpoint, or the whole text of a call the inline guard blocked. */
const NEWEST_ONLY = [/^\d+ work calls ran inline since the last fork or checkpoint rewind\./, /^\[checkpoint\] \d+ calls, ~\d+K tokens since the last checkpoint\./, /^\[checkpoint\] rewind to /];

type Block = { type: string; text?: string };
type Message = { role: string; customType?: string; content?: string | Block[]; toolName?: string; toolCallId?: string; timestamp?: number; isError?: boolean };
type Projected = { sourceEntry: { id: string }; messages: Message[] }[];

export type DedupeOptions = { idOf: (message: Message) => string | undefined; refreshChars: number };

export const noteReceipt = (entryId: string): string => `[same note as entry ${entryId}, still in context above]`;
const textOf = (message: Message) => (typeof message.content === "string" ? message.content : (message.content ?? []).map((block) => block.text ?? "").join(""));
const blocksOf = (message: Message): Block[] => (Array.isArray(message.content) ? message.content : []);
/** Names a message by what pi shows of it, since pi hands extensions cloned messages. */
const keyOf = (message: Message) => [message.role, message.customType ?? "", message.toolCallId ?? "", message.timestamp ?? "", textOf(message)].join("|");

/** Returns the `message#block` positions of each nudge that a newer copy followed in the request that first sent it, so a sent copy never changes. */
function staleNudges(messages: Message[]): Set<string> {
	const nudges = messages.flatMap((message, at) =>
		message.role !== "toolResult"
			? []
			: blocksOf(message).flatMap((block, index) => {
					const kind = block.type === "text" && (index > 0 || message.isError) ? NEWEST_ONLY.findIndex((pattern) => pattern.test((block.text ?? "").trim())) : -1;
					return kind < 0 ? [] : [{ at, index, kind }];
				}),
	);
	const sentUntil = (at: number) => {
		const reply = messages.findIndex((message, index) => index > at && message.role === "assistant");
		return reply < 0 ? messages.length : reply;
	};
	return new Set(nudges.filter((nudge, order) => nudges.slice(order + 1).some((newer) => newer.kind === nudge.kind && newer.at < sentUntil(nudge.at))).map(({ at, index }) => `${at}#${index}`));
}

/**
 * Returns `messages` with repeats shortened and the chars that saves. The first copy of a note stays in full and a later copy becomes a receipt, until the last full copy is `refreshChars` back.
 * Each choice depends only on the messages before it, so a request prefix already sent never changes.
 */
export function dedupe(messages: Message[], { idOf, refreshChars }: DedupeOptions): { messages: Message[]; savedChars: number } {
	const stale = staleNudges(messages);
	const seen = new Map<string, { id: string; at: number }>();
	let chars = 0;
	/** Returns `shortened` for a repeat of `text` still within `refreshChars` when it is shorter, and otherwise records this copy as the last full one. */
	const repeat = (text: string, id: string | undefined, shortened: (first: string) => string): string | undefined => {
		const first = seen.get(text);
		if (first && chars - first.at <= refreshChars) return shortened(first.id).length < text.length ? shortened(first.id) : undefined;
		if (id) seen.set(text, { id, at: chars });
		return undefined;
	};
	const out = messages.map((message, at) => {
		const id = idOf(message);
		let content = message.content;
		if (at > 0 && message.role === "custom" && NOTE_TYPES.has(message.customType ?? "") && !blocksOf(message).some((block) => block.type === "image")) content = repeat(textOf(message), id, noteReceipt) ?? content;
		else if (at > 0 && message.role === "toolResult") {
			const own = OWN_OUTPUT_TOOLS.has(message.toolName ?? "");
			const kept = blocksOf(message).flatMap((block, index) => {
				if (stale.has(`${at}#${index}`)) return [];
				if (block.type !== "text" || own) return [block];
				return [{ ...block, text: (block.text ?? "").split("\n\n").map((part) => (part.trim().length >= MIN_PARAGRAPH_CHARS ? (repeat(part.trim(), id, receipt) ?? part) : part)).join("\n\n") }];
			});
			content = kept.length ? kept : [{ type: "text", text: DROPPED }];
		}
		chars += textOf(message).length;
		return content === message.content ? message : { ...message, content };
	});
	const savedChars = messages.reduce((sum, message, at) => sum + textOf(message).length - textOf(out[at]).length, 0);
	return { messages: out, savedChars };
}

/** Returns the options for a request: each message's entry id from pi's projection, first entry first, and the refresh distance from the env. */
function optionsFor(sessionManager: Parameters<typeof projectedOf>[0]): DedupeOptions {
	const byKey = new Map<string, string>();
	for (const entry of projectedOf(sessionManager) as unknown as Projected) for (const message of entry.messages) if (!byKey.has(keyOf(message))) byKey.set(keyOf(message), entry.sourceEntry.id);
	return { idOf: (message) => (message.role === "system" ? undefined : byKey.get(keyOf(message))), refreshChars: (Number(process.env.CONTEXT_DEDUPE_REFRESH_TOKENS) || DEFAULT_REFRESH_TOKENS) * CHARS_PER_TOKEN };
}

export default function (pi: ExtensionAPI) {
	let runSaved = 0;
	/** This request's input, what dedupe sent on, its saving and its options, until an idle fold of those messages reruns dedupe on the folded result. */
	let request: { input: Message[]; output: Message[]; savedChars: number; options: DedupeOptions } | undefined;
	pi.on("before_provider_request", () => {
		request = undefined;
	});
	pi.on("context_with_system", (event, ctx) => {
		const mode = process.env.CONTEXT_DEDUPE ?? "dry";
		if (mode !== "on" && mode !== "dry") return undefined;
		const input = event.messages as unknown as Message[];
		const options = optionsFor(ctx.sessionManager);
		const { messages, savedChars } = dedupe(input, options);
		runSaved += savedChars;
		const output = mode === "on" && savedChars > 0 ? messages : input;
		request = { input, output, savedChars, options };
		return output === input ? undefined : { messages: output as unknown as typeof event.messages };
	});
	pi.events.on(IDLE_FOLD_EVENT, (data) => {
		const { messages } = data as { messages: Message[] };
		const sent = new Set(request?.output);
		if (!request || !messages.some((message) => sent.has(message))) return;
		const { input, output, savedChars, options } = request;
		request = undefined;
		const original = new Map(output.map((message, at) => [message, input[at]]));
		const again = dedupe(messages.map((message) => original.get(message) ?? message), options);
		runSaved += again.savedChars - savedChars;
		if ((process.env.CONTEXT_DEDUPE ?? "dry") === "on") messages.splice(0, messages.length, ...again.messages);
	});
	pi.on("agent_end", () => {
		if (runSaved > 0) pi.events.emit(SAVED_EVENT, { chars: runSaved, mode: process.env.CONTEXT_DEDUPE ?? "dry" });
		runSaved = 0;
	});
}
