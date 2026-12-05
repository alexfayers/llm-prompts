// Tells the model in a hidden note at its next turn when its last reply had a semicolon, a banned word or a bare URL outside code, using the checks in prompt-lint.json.
// Config: prompt-lint.json in the pi agent directory, written by llm-prompts install
import fs from "node:fs";
import path from "node:path";
import { getAgentDir, type ExtensionAPI } from "@earendil-works/pi-coding-agent";

const ENTRY_TYPE = "reply-lint";
const REPLY_CHECKS = ["banned-word", "semicolon"];
const SKIPPED = /(`{3,}|~{3,})[\s\S]*?(\1|$)|(`+).+?\3|"[^"\n]*"|\]\([^)\n]*\)|<[a-z][a-z0-9+.-]*:[^<>\s]*>/gi;
const BARE_URL = /https?:\/\/\S+/i;

type Check = { pattern: string; flags: string };

function loadChecks(): Record<string, RegExp> {
	try {
		const listed: Record<string, Check> = JSON.parse(fs.readFileSync(path.join(getAgentDir(), "prompt-lint.json"), "utf8"));
		return Object.fromEntries(REPLY_CHECKS.flatMap((name) => (listed[name] ? [[name, new RegExp(listed[name].pattern, listed[name].flags)]] : [])));
	} catch {
		return {};
	}
}

function failedChecks(text: string): string[] {
	const prose = text.replace(SKIPPED, "");
	const found = Object.entries(loadChecks()).flatMap(([name, pattern]) => (pattern.test(prose) ? [name] : []));
	return BARE_URL.test(prose) ? [...found, "bare-url"] : found;
}

export default function (pi: ExtensionAPI) {
	let pending: string | undefined;
	pi.on("message_end", (event) => {
		const message = event.message as { role: string; content?: { type: string; text?: string }[] };
		if (message.role !== "assistant" || !Array.isArray(message.content)) return;
		const found = failedChecks(message.content.flatMap((part) => (part.type === "text" && part.text ? [part.text] : [])).join("\n"));
		pending = found.length ? `Your last reply broke the wording rules: ${found.join(", ")}. Split sentences instead of using semicolons, avoid banned words, and write each URL as a markdown link.` : undefined;
	});
	pi.on("before_agent_start", () => {
		if (!pending) return;
		const content = pending;
		pending = undefined;
		return { message: { customType: ENTRY_TYPE, content, display: false } };
	});
}
