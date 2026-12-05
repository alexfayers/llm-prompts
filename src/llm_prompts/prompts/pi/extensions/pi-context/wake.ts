// Decides which fork runs wake the main session, and builds their digest lines.
import type { ThemeColor } from "@earendil-works/pi-coding-agent";
import { MAX_BODY_CHARS, OUTCOME_CODES, projectReply } from "./outcome.ts";
import type { Run } from "./registry.ts";
import { replyText, type Reply } from "./reply.ts";

export type WakeReason = "blocked-on-user" | "failed" | "notify" | "invalid" | "error" | "lost" | "finished";

/** Why main must run now for this run, or undefined while it is live or was cancelled. */
export function wakeReason(run: Run): WakeReason | undefined {
	if (run.state === "cancelled" || run.state === "running" || run.state === "landing") return undefined;
	if (run.state === "lost") return "lost";
	if (run.state === "blocked") return "blocked-on-user";
	if (run.state === "failed") return run.outcome === "failed" ? "failed" : "error";
	if (!run.outcome || !OUTCOME_CODES.includes(run.outcome)) return "invalid";
	if (run.notify) return "notify";
	return "finished";
}

const NEVER_CUT = /^(ASK:|DENIED: ")/;

/** The lines of a reply main may keep, each marked whole when it is never cut: a reply call's verdict, findings, asks and denials, then its report quoted, or a text reply's ASK and DENIED lines. */
function digestParts(reply: string | Reply): { lines: { line: string; whole: boolean }[]; cut: boolean } {
	if (typeof reply !== "string") {
		const fields = replyText({ ...reply, text: undefined }).split("\n").slice(1).map((line) => ({ line, whole: true }));
		const body = (reply.text ?? "").split("\n").filter((line) => line.trim()).map((line) => ({ line: `> ${line}`, whole: false }));
		return { lines: [...fields, ...body], cut: false };
	}
	const projected = projectReply(reply);
	const lines = projected.text.split("\n").filter((line) => !line.startsWith("OUTCOME ")).map((line) => ({ line, whole: NEVER_CUT.test(line) }));
	return { lines, cut: projected.cut };
}

/** The forks a digest message reports and its running and queued counts, which its renderer shows collapsed. */
export type DigestDetails = { forks: Pick<Run, "name" | "outcome" | "state" | "ref">[]; footer?: string };

type Paint = (color: ThemeColor, text: string) => string;

const plain: Paint = (_color, text) => text;

const CODE_COLORS: Record<string, ThemeColor> = { done: "success", "found-it": "accent", "blocked-on-user": "warning", blocked: "warning", failed: "error", lost: "error" };

const paintCode = (fg: Paint, code: string) => fg(CODE_COLORS[code] ?? "muted", code);

/** `[fork NAME CODE]`, the start of each digest entry. */
const entryHeader = (run: DigestDetails["forks"][number], fg = plain) =>
	`${fg("customMessageText", `[fork ${run.name} `)}${paintCode(fg, run.outcome ?? run.state)}${fg("customMessageText", "]")}`;

/** A header line per fork that is not done, then one line naming the done forks and the footer, each outcome coloured by kind and the footer dimmed. Refs stay out: main reads them in the message content. */
export function collapseDigest({ forks, footer }: DigestDetails, fg = plain): string {
	const done = forks.filter((run) => run.outcome === "done").map((run) => run.name);
	const doneText = done.length ? `${fg("customMessageText", `${done.join(", ")} `)}${paintCode(fg, "done")}` : "";
	const last = doneText && footer ? `${doneText}${fg("dim", ` \u00b7 ${footer}`)}` : doneText || (footer && fg("dim", footer));
	return [...forks.filter((run) => run.outcome !== "done").map((run) => entryHeader(run, fg)), last].filter(Boolean).join("\n");
}

/** The PR numbers a text names as `PR #N`, `/pull/N` or `owner/repo#N`. shortcut: numbers only, so PRs of two repos with one number match, upgrade when that misnames a writer. */
const prNumbers = (text = ""): string[] => [...new Set(Array.from(text.matchAll(/(?:\bPR #|\/pull\/|[\w.-]+\/[\w.-]+#)(\d+)/g), (match) => match[1]))];

const replyString = (reply: string | Reply) => (typeof reply === "string" ? reply : replyText(reply));

const replyRef = (reply: string | Reply) => (typeof reply === "string" ? /^OUTCOME .*?\bref:(.*)$/m.exec(reply)?.[1] : reply.ref);

/** The PR numbers a writer's reply refs named so far, with this reply's. */
export const writerPrs = (run: Run, reply: string | Reply): string[] | undefined => (run.role === "writer" ? [...new Set([...(run.prs ?? []), ...prNumbers(replyRef(reply))])] : run.prs);

/** `[writer: NAME]` for the latest other writer whose reply refs named a PR that a non-writer's task names, or its reply when the task names none, else undefined. */
export function writerNote(run: Run, reply: string | Reply, runs: Run[]): string | undefined {
	if (run.role === "writer") return undefined;
	const taskPrs = prNumbers(run.task);
	const prs = taskPrs.length ? taskPrs : prNumbers(replyString(reply));
	const writer = runs.filter((other) => other.role === "writer" && other.id !== run.id && other.prs?.some((pr) => prs.includes(pr))).at(-1);
	return writer && `[writer: ${writer.name}]`;
}

/** One digest entry: the run, its code, the lines of its reply main keeps, a note and its ref. */
export function digestLine(run: Run, reply: string | Reply, note?: string): string {
	let room = MAX_BODY_CHARS;
	const parts = digestParts(reply);
	let cut = parts.cut;
	const kept: string[] = [];
	for (const { line, whole } of parts.lines) {
		if (whole) {
			kept.push(line);
			continue;
		}
		cut ||= line.length > room;
		if (room > 0) kept.push(line.slice(0, room));
		room -= line.length + 1;
	}
	if (cut) kept.push(`\u2026 (cut${run.ref ? `, result_fetch ${run.ref}` : ""})`);
	return [entryHeader(run), kept.join("\n"), note, run.ref && `ref ${run.ref}`].filter(Boolean).join(" ");
}

/** The lines of `unread` after the `sent` lines it starts with, or all of `unread` when it does not start with them. */
export const afterSent = (unread: string, sent: string | undefined): string => (sent && unread === sent ? "" : sent && unread.startsWith(`${sent}\n`) ? unread.slice(sent.length + 1) : unread);
