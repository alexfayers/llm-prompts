// Folds old tool results and aborted turns into short stubs at the end of a run, and a fork report read with result_fetch to its OUTCOME line once a later user message follows it or the run ends, keeping their full text fetchable with result_fetch.
// Env: CONTEXT_FOLD (on to fold old results only after the prompt cache expired, run-end to also fold them when a run ends, dry to only record what a run-end or report fold would fold, or off to fold nothing; on and run-end fold reports; default on), CONTEXT_FOLD_PENDING_TOKENS (tokens a fold must save, default 30000), CONTEXT_FOLD_KEEP_TOKENS (newest tokens never folded, default 40000), CONTEXT_FOLD_IDLE (on or off; default on), CONTEXT_FOLD_IDLE_MIN_TOKENS (tokens an idle fold must save, default 5000), PI_CACHE_RETENTION (long means a one hour cache, otherwise five minutes)
import type { ContextEditableContent, ExtensionAPI, SessionBoundaryDraft } from "@earendil-works/pi-coding-agent";
import { receiptEntryId } from "./already-seen.ts";
import { parseOutcome } from "./pi-context/outcome.ts";
import { HANDOFF_LINE } from "./result-cap.ts";
import { branchOf, projectedOf } from "./pi-context/branch.ts";

type Block = { type: string; id?: string; name?: string; text?: string; thinking?: string; arguments?: unknown };
type Message = { role: string; timestamp?: number; stopReason?: string; content?: string | Block[]; toolCallId?: string; toolName?: string; isError?: boolean };
type Entry = { id: string; type: string; message?: Message; customType?: string; data?: { ref: string; text: string } };
type Projected = { sourceEntry: Entry; messages: Message[] };
type FoldPlan = { drafts: SessionBoundaryDraft[]; targets: string[]; savedTokens: number; argChars: number };

const DEFAULT_MODE = "on";
const IDLE_MODES = new Set(["on", "run-end"]);
const DEFAULT_PENDING_TOKENS = 30000;
const DEFAULT_KEEP_TOKENS = 40000;
const DEFAULT_IDLE_MIN_TOKENS = 5000;
const CACHE_MS = 5 * 60_000;
export const LONG_CACHE_MS = 60 * 60_000;
/** pi.events channel that carries `{ messages }`, the request messages after an idle fold. */
export const IDLE_FOLD_EVENT = "context-fold:idle";

/** How long a prompt cache with `retention` lives: an hour for long, otherwise five minutes. */
export const cacheLifetimeMs = (retention = process.env.PI_CACHE_RETENTION): number => (retention === "long" ? LONG_CACHE_MS : CACHE_MS);
const CHARS_PER_TOKEN = 4;
const NEVER_FOLDED = new Set(["checkpoint", "asks", "ask_user", "compact_now", "fork", "reload_now", "transcript"]);
const MIN_RESULT_CHARS = 800;
const ARGS_CHARS = 120;
const ABORTED_ARGS_CHARS = 60;
const ABORTED_TEXT_CHARS = 120;
const ERROR_CHARS = 200;
const NO_TEXT = "(reasoning omitted)";
const FORK_REF = /^rc-fork-/;

const edit = (targetId: string, text: string): SessionBoundaryDraft => ({ type: "context_edit", targetId, replacement: { content: [{ type: "text", text }] } });
const tokens = (chars: number): number => Math.ceil(chars / CHARS_PER_TOKEN);
const blocks = (message: Message): Block[] => (Array.isArray(message.content) ? message.content : []);
const textOf = (message: Message): string => blocks(message).map((block) => block.text ?? "").join("");
const envNumber = (name: string, fallback: number): number => Number(process.env[name]) || fallback;
const charsOf = (content: unknown): number => JSON.stringify(content ?? "", (key, value) => (key === "thinkingSignature" ? undefined : value)).length;
const sizeOf = ({ messages }: Projected): number => tokens(messages.reduce((sum, message) => sum + charsOf(message.content), 0));

const unedited = ({ sourceEntry, messages }: Projected): Message | undefined =>
	messages.length === 1 && JSON.stringify(messages[0].content) === JSON.stringify(sourceEntry.message?.content) ? messages[0] : undefined;

function foldable(entry: Projected): Message | undefined {
	const message = unedited(entry);
	if (message?.role !== "toolResult" || message.isError || NEVER_FOLDED.has(message.toolName ?? "") || !blocks(message).every((block) => block.type === "text")) return;
	const full = textOf(message);
	return full.length >= MIN_RESULT_CHARS && !HANDOFF_LINE.test(full) ? message : undefined;
}

function planFold(entries: Projected[], branch: Entry[], { keepTokens, skip = new Set() }: { keepTokens: number; skip?: ReadonlySet<string> }): FoldPlan {
	const calls = new Map<string, Block>();
	for (const { messages } of entries)
		for (const message of messages) for (const block of message.role === "assistant" ? blocks(message) : []) if (block.type === "toolCall" && block.id) calls.set(block.id, block);
	let keepStart = entries.length;
	for (let index = entries.length - 1, newest = 0; index >= 0 && (newest += sizeOf(entries[index])) <= keepTokens; index--) keepStart = index;
	const plan: FoldPlan = { drafts: [], targets: [], savedTokens: 0, argChars: 0 };
	const refs = new Map<string, string>();
	const edited = new Set<string>();
	const stash = (callId: string, text: string): { ref: string; full: string } => {
		const stored = branch.find((candidate) => candidate.customType === "result-cap" && candidate.data?.ref === `rc-${callId}`)?.data;
		if (!stored) plan.drafts.push({ type: "custom", customType: "result-cap", data: { ref: `fold-${callId}`, text } });
		return { ref: stored?.ref ?? `fold-${callId}`, full: stored?.text ?? text };
	};
	const lastAssistant = entries.map(({ messages }) => messages[0]?.role).lastIndexOf("assistant");
	for (const [index, entry] of entries.slice(0, keepStart).entries()) {
		const message = unedited(entry);
		if (message?.role !== "assistant" || message.stopReason !== "aborted" || index === lastAssistant || skip.has(entry.sourceEntry.id) || HANDOFF_LINE.test(textOf(message))) continue;
		const used = blocks(message).filter((block) => block.type === "toolCall");
		const results = entries.flatMap((candidate, at) => (used.some((block) => block.id === candidate.messages[0]?.toolCallId) ? [{ at, id: candidate.sourceEntry.id, body: unedited(candidate), size: sizeOf(candidate) }] : []));
		const whole = results.every(({ at, id, body }) => at < keepStart && !skip.has(id) && body && !HANDOFF_LINE.test(textOf(body)) && blocks(body).every((block) => block.type === "text"));
		if (!whole || used.some((block) => NEVER_FOLDED.has(block.name ?? ""))) continue;
		const kept = results.map(({ id, body }) => ({ id, ...stash(body?.toolCallId ?? "", textOf(body as Message)) }));
		const outcome = (block: Block): string => `${block.name} ${JSON.stringify(block.arguments).slice(0, ABORTED_ARGS_CHARS)}: ${results.some(({ body }) => body?.toolCallId === block.id && !body?.isError) ? "done" : "aborted"}`;
		const stub = used.length ? `[abandoned turn: ${used.map(outcome).join(", ")}${kept.length ? `; result_fetch refs: ${kept.map(({ ref }) => ref).join(", ")}` : ""}]` : `[abandoned: ${textOf(message).slice(0, ABORTED_TEXT_CHARS) || NO_TEXT}]`;
		plan.drafts.push(edit(entry.sourceEntry.id, stub));
		for (const { id, ref } of kept) {
			plan.drafts.push({ type: "context_edit", targetId: id, replacement: null });
			refs.set(id, ref);
		}
		for (const id of [entry.sourceEntry.id, ...kept.map(({ id }) => id)]) {
			edited.add(id);
			plan.targets.push(id);
		}
		plan.savedTokens += tokens(JSON.stringify(blocks(message)).length - stub.length) + results.reduce((sum, { size }) => sum + size, 0);
		plan.argChars += used.reduce((sum, block) => sum + JSON.stringify(block.arguments).length, 0);
	}
	for (const entry of entries.slice(0, keepStart)) {
		const message = foldable(entry);
		if (!message || skip.has(entry.sourceEntry.id) || edited.has(entry.sourceEntry.id)) continue;
		const callId = message.toolCallId ?? "";
		const { ref, full } = stash(callId, textOf(message));
		const args = JSON.stringify(calls.get(callId)?.arguments ?? {});
		const stub = `[folded: ${message.toolName} ${args.slice(0, ARGS_CHARS)} -> ${full.length} chars; result_fetch({ref:"${ref}"}) resends it, transcript() shows the steps around it]`;
		plan.drafts.push(edit(entry.sourceEntry.id, stub));
		plan.targets.push(entry.sourceEntry.id);
		refs.set(entry.sourceEntry.id, ref);
		edited.add(entry.sourceEntry.id);
		plan.savedTokens += tokens(textOf(message).length - stub.length);
		plan.argChars += args.length;
	}
	for (const { sourceEntry, messages } of plan.targets.length ? entries : []) {
		const [message] = messages;
		const seen = message?.role === "toolResult" ? receiptEntryId(textOf(message)) : undefined;
		if (seen && refs.has(seen) && !skip.has(sourceEntry.id))
			plan.drafts.push(edit(sourceEntry.id, `unchanged since entry ${seen}, whose result was folded; result_fetch({ref:"${refs.get(seen)}"}) resends it`));
	}
	const first = entries.findIndex((entry) => plan.targets.includes(entry.sourceEntry.id));
	for (const { sourceEntry, messages } of first < 0 ? [] : entries.slice(first)) {
		const [message] = messages;
		if (message?.role !== "assistant" || skip.has(sourceEntry.id) || edited.has(sourceEntry.id)) continue;
		const kept = blocks(message).filter((block) => block.type !== "thinking");
		if (kept.length === blocks(message).length) continue;
		plan.drafts.push(kept.length ? { type: "context_edit", targetId: sourceEntry.id, replacement: { content: kept as unknown as ContextEditableContent } } : edit(sourceEntry.id, NO_TEXT));
		plan.savedTokens += tokens(charsOf(blocks(message)) - charsOf(kept));
	}
	return plan;
}

const messageKey = (message: Message): string => [message.role, message.toolCallId ?? blocks(message).find((block) => block.type === "toolCall")?.id ?? "", message.timestamp ?? ""].join("|");

/** Applies a plan's edits to the messages of one request, the way pi shows them once the plan is saved. */
function applyPlan(messages: Message[], entries: Projected[], plan: FoldPlan): Message[] {
	const keys = new Map(entries.flatMap(({ sourceEntry, messages: shown }) => (shown[0] ? [[sourceEntry.id, messageKey(shown[0])] as const] : [])));
	const edits = new Map<string, ContextEditableContent | null>();
	for (const draft of plan.drafts) if (draft.type === "context_edit" && keys.has(draft.targetId)) edits.set(keys.get(draft.targetId) as string, draft.replacement && draft.replacement.content);
	return messages.flatMap((message) => {
		const edit = edits.get(messageKey(message));
		return edit === undefined ? [message] : edit === null ? [] : [{ ...message, content: edit as Message["content"] }];
	});
}

/** Folds each unedited result_fetch result of a fork report that a later user message follows, or every one at run end, down to the report's OUTCOME line and its ASK and DENIED lines. */
function foldReports(entries: Projected[], branch: Entry[], runEnd: boolean): SessionBoundaryDraft[] {
	const refs = new Map<string, unknown>();
	for (const { messages } of entries) for (const message of messages) for (const block of message.role === "assistant" ? blocks(message) : []) if (block.name === "result_fetch" && block.id) refs.set(block.id, (block.arguments as { ref?: unknown })?.ref);
	return entries.flatMap((entry, index) => {
		const message = unedited(entry);
		const ref = refs.get(message?.toolCallId ?? "");
		if (message?.role !== "toolResult" || message.isError || textOf(message).length < MIN_RESULT_CHARS || typeof ref !== "string" || !FORK_REF.test(ref) || (!runEnd && !entries.slice(index + 1).some(({ messages }) => messages[0]?.role === "user"))) return [];
		const report = branch.filter((candidate) => candidate.customType === "result-cap" && candidate.data?.ref === ref).at(-1)?.data?.text ?? "";
		const outcome = parseOutcome(report);
		if (!outcome) return [];
		const handoff = report.split("\n").filter((line) => HANDOFF_LINE.test(line));
		const line = `OUTCOME ${outcome.code}${outcome.notify ? " notify" : ""} ref:${outcome.ref}`;
		return [edit(entry.sourceEntry.id, [`[fork report: ${line}; result_fetch({ref:"${ref}"}) resends it]`, ...handoff].join("\n"))];
	});
}

function restoreDrafts(entries: Projected[], ids: string[]): SessionBoundaryDraft[] {
	return entries.flatMap(({ sourceEntry }) =>
		ids.includes(sourceEntry.id) && sourceEntry.message?.content ? [{ type: "context_edit" as const, targetId: sourceEntry.id, replacement: { content: sourceEntry.message.content as ContextEditableContent } }] : [],
	);
}

export default function (pi: ExtensionAPI) {
	if (process.env.PI_CONTEXT_CHILD) return;
	let unconfirmed: string[] = [];
	let stopped = false;
	let armed = false;
	let lastRequestAt: number | undefined;
	let idle: FoldPlan | undefined;
	const recorded = new Set<string>();
	const reportDrafts = (entries: Projected[], ctx: { sessionManager: Parameters<typeof branchOf>[0] }, runEnd: boolean): SessionBoundaryDraft[] => {
		const mode = process.env.CONTEXT_FOLD ?? DEFAULT_MODE;
		if (mode === "off") return [];
		const drafts = foldReports(entries, branchOf(ctx.sessionManager) as Entry[], runEnd).filter((draft) => draft.type !== "context_edit" || !recorded.has(draft.targetId));
		const targets = drafts.flatMap((draft) => (draft.type === "context_edit" ? [draft.targetId] : []));
		for (const id of targets) recorded.add(id);
		return targets.length ? [...(mode === "dry" ? [] : drafts), { type: "custom", customType: "context-fold", data: { trigger: "report", mode, targets } }] : [];
	};
	const keepTokens = (): number => envNumber("CONTEXT_FOLD_KEEP_TOKENS", DEFAULT_KEEP_TOKENS);
	pi.on("agent_start", () => {
		armed = true;
	});
	pi.on("before_provider_request", () => {
		lastRequestAt = Date.now();
	});
	pi.on("context_with_system", (event, ctx) => {
		const wasArmed = armed;
		armed = false;
		idle = undefined;
		const lastAssistantAt = ([...event.messages] as Message[]).reverse().find((message) => message.role === "assistant")?.timestamp;
		const last = lastRequestAt ?? lastAssistantAt;
		if (!wasArmed || stopped || !IDLE_MODES.has(process.env.CONTEXT_FOLD ?? DEFAULT_MODE) || (process.env.CONTEXT_FOLD_IDLE ?? "on") === "off" || last === undefined) return;
		if (Date.now() - last <= cacheLifetimeMs()) return;
		const entries = projectedOf(ctx.sessionManager) as unknown as Projected[];
		const plan = planFold(entries, branchOf(ctx.sessionManager) as unknown as Entry[], { keepTokens: keepTokens() });
		if (plan.savedTokens < envNumber("CONTEXT_FOLD_IDLE_MIN_TOKENS", DEFAULT_IDLE_MIN_TOKENS)) return;
		idle = plan;
		const messages = applyPlan(event.messages as unknown as Message[], entries, plan) as unknown as typeof event.messages;
		pi.events.emit(IDLE_FOLD_EVENT, { messages });
		return { messages };
	});
	pi.on("turn_end", (event, ctx) => {
		if (event.outcome !== "completed") return;
		const drafts = reportDrafts(event.context.contextEntries as unknown as Projected[], ctx, false);
		return drafts.length ? { entries: [...event.entries, ...drafts] } : undefined;
	});
	pi.on("turn_end", (event, ctx) => {
		const applied = idle;
		idle = undefined;
		if (event.outcome === "completed") unconfirmed = [];
		if (applied && event.outcome === "error") {
			stopped = true;
			if (ctx.hasUI) ctx.ui.notify("context-fold: the request with the idle fold was rejected, so folding stops for this session", "warning");
		}
		if (!applied || event.outcome !== "completed") return;
		const proposed = new Set(event.entries.flatMap((draft) => (draft.type === "context_edit" ? [draft.targetId] : [])));
		const drafts = applied.drafts.filter((draft) => draft.type !== "context_edit" || !proposed.has(draft.targetId));
		const record = { type: "custom" as const, customType: "context-fold", data: { trigger: "idle", mode: "on", targets: applied.targets, savedTokens: applied.savedTokens, argChars: applied.argChars } };
		if (ctx.hasUI) ctx.ui.notify(`context-fold: folded ${applied.targets.length} old tool results after the cache expired, saves ~${applied.savedTokens} tokens`, "info");
		return { entries: [...event.entries, ...drafts, record] };
	});
	pi.on("agent_before_settle", (event, ctx) => {
		const mode = process.env.CONTEXT_FOLD ?? DEFAULT_MODE;
		const entries = event.context.contextEntries as unknown as Projected[];
		if (event.outcome === "error" && unconfirmed.length) {
			const reason = ([...event.context.contextMessages] as { errorMessage?: string }[]).reverse().find((message) => message.errorMessage)?.errorMessage ?? "";
			const record = { type: "custom" as const, customType: "context-fold", data: { trigger: "revert", targets: unconfirmed } };
			const drafts = restoreDrafts(entries, unconfirmed);
			unconfirmed = [];
			stopped = true;
			if (ctx.hasUI) ctx.ui.notify(`context-fold: reverted ${drafts.length} folded entries and stopped folding after a rejected request: ${reason.slice(0, ERROR_CHARS)}`, "warning");
			return { entries: [...event.entries, ...drafts, record] };
		}
		if (event.outcome !== "completed") return;
		const reports = reportDrafts(entries, ctx, true);
		const withReports = reports.length ? { entries: [...event.entries, ...reports] } : undefined;
		if (stopped || (mode !== "run-end" && mode !== "dry")) return withReports;
		const proposed = [...event.entries, ...reports].flatMap((draft) => (draft.type === "context_edit" ? [draft.targetId] : []));
		const plan = planFold(entries, branchOf(ctx.sessionManager) as unknown as Entry[], { keepTokens: keepTokens(), skip: new Set(proposed) });
		if (plan.savedTokens < envNumber("CONTEXT_FOLD_PENDING_TOKENS", DEFAULT_PENDING_TOKENS)) return withReports;
		const record = { type: "custom" as const, customType: "context-fold", data: { trigger: "run-end", mode, targets: plan.targets, savedTokens: plan.savedTokens, argChars: plan.argChars } };
		if (mode === "run-end") unconfirmed = plan.drafts.flatMap((draft) => (draft.type === "context_edit" ? [draft.targetId] : []));
		if (ctx.hasUI) ctx.ui.notify(`context-fold: ${mode === "run-end" ? "folded" : "would fold"} ${plan.targets.length} old tool results, saves ~${plan.savedTokens} tokens`, "info");
		return { entries: [...event.entries, ...reports, ...(mode === "run-end" ? plan.drafts : []), record] };
	});
}
