// Shows each markdown link or URL too long for the terminal to open as its label and the path of a file holding the URL, in chat, ask_user dialogs, custom messages and summaries.
import { createHash } from "node:crypto";
import fs from "node:fs";
import { join } from "node:path";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

const MAX_LINK_URL_LENGTH = 2000;

const CODE = String.raw`(?<code>(?<fence>\`{3,}|~{3,})[\s\S]*?(?:\k<fence>|$)|(?<ticks>\`+)(?:(?!\n[ \t]*\n)[\s\S])*?[^\`]\k<ticks>(?!\`))`;
const TITLE = String.raw`(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?`;
const DEFINITION = String.raw`(?<=^|\n) {0,3}\[(?<name>[^\[\]\n]+)\]:[ \t]*(?:<(?<defAngled>[^<>\n]*)>|(?<defBare>\S+))${TITLE}[ \t]*(?:\n|$)`;
const LABEL = String.raw`\[(?<label>(?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]`;
const DESTINATION = String.raw`(?:<(?<angled>[^<>\n]*)>|(?<bare>(?:[^()\s]|\([^()\s]*\))+))`;
const LINK = String.raw`(?<image>!?)${LABEL}(?:\(\s*${DESTINATION}${TITLE}\s*\)|\[(?<ref>[^\[\]\n]*)\])?`;
const AUTOLINK = String.raw`<(?<autolink>[a-zA-Z][a-zA-Z0-9+.-]*:[^<>\s]*)>`;
const TRAILING_PUNCTUATION = String.raw`[.,:;!?'"*_~]*`;
const BARE_URL = String.raw`(?<url>https?:\/\/(?:[^\s<()]|\([^\s<()]*\))+?)(?=${TRAILING_PUNCTUATION}(?:[\s<)]|$))`;
const ONLY_TRAILING_PUNCTUATION = new RegExp(`^${TRAILING_PUNCTUATION}$`);
const CODE_OR_DEFINITION = new RegExp(`${CODE}|${DEFINITION}`, "g");
const CODE_OR_LINK = new RegExp(`${CODE}|${LINK}|${AUTOLINK}|${BARE_URL}`, "g");

type Groups = Record<string, string | undefined>;

const urlFiles = new Map<string, string>();

function urlFile(url: string): string {
	const known = urlFiles.get(url);
	if (known) return known;
	const dir = join(getAgentDir(), "long-links");
	const file = join(dir, `${createHash("sha256").update(url).digest("hex").slice(0, 12)}.url`);
	fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
	try {
		fs.writeFileSync(file, url, { mode: 0o600, flag: "wx" });
	} catch (error) {
		if ((error as NodeJS.ErrnoException).code !== "EEXIST") throw error;
	}
	urlFiles.set(url, file);
	return file;
}

function longUrlFile(url: string): string | undefined {
	if (Buffer.byteLength(url, "utf8") <= MAX_LINK_URL_LENGTH) return undefined;
	try {
		return urlFile(url);
	} catch {
		return undefined;
	}
}

const referenceKey = (name: string) => name.trim().replace(/\s+/g, " ").toLowerCase();

function shortenLongLinks(markdown: string, isStreaming = false): string {
	const references = new Map<string, string>();
	const stillStreaming = (match: string, offset: number, all: string) => isStreaming && ONLY_TRAILING_PUNCTUATION.test(all.slice(offset + match.length));
	const text = markdown.replace(CODE_OR_DEFINITION, (match, ...args) => {
		if (stillStreaming(match, args.at(-3), markdown)) return match;
		const { code, name, defAngled, defBare } = args.at(-1) as Groups;
		const file = code ? undefined : longUrlFile(defAngled ?? defBare ?? "");
		if (!file) return match;
		references.set(referenceKey(name ?? ""), file);
		return "";
	});
	return text.replace(CODE_OR_LINK, (match, ...args) => {
		if (stillStreaming(match, args.at(-3), text)) return match;
		const { code, image, label, angled, bare, ref, autolink, url } = args.at(-1) as Groups;
		if (code || image) return match;
		const inline = angled ?? bare ?? autolink ?? url;
		const file = inline === undefined ? references.get(referenceKey(ref || (label ?? ""))) : longUrlFile(inline);
		if (!file) return match;
		const shown = `URL in \`${file}\``;
		return label === undefined ? shown : `${label} (${shown})`;
	});
}

export const MESSAGE_TYPES = ["user", "assistant", "assistant-thinking", "custom", "summary"] as const;
const ASK_USER_TEXT_FIELDS = new Set(["question", "context", "description"]);

function shortenAskUserText(value: Record<string, unknown> | unknown[]): void {
	for (const [key, item] of Object.entries(value)) {
		if (typeof item === "string" && ASK_USER_TEXT_FIELDS.has(key)) (value as Record<string, unknown>)[key] = shortenLongLinks(item);
		else if (item && typeof item === "object") shortenAskUserText(item as Record<string, unknown>);
	}
}

export default function (pi: ExtensionAPI) {
	pi.registerMarkdownTransformer((markdown, { isStreaming }) => shortenLongLinks(markdown, isStreaming), { messageTypes: MESSAGE_TYPES });
	pi.on("tool_call", (event) => {
		if (event.toolName === "ask_user") shortenAskUserText(event.input);
	});
}
