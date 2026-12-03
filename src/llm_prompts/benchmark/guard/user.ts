// Turns ask_user back on in a benchmark cell and answers it with a model playing the user.
// Env: PI_CODING_AGENT_DIR (holds <this file's name>.json = {"argv": [...], "prompt", "follow_up", "brief", "model"})
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const TOOL = "ask_user";
const HEADLESS_ERROR = "Ask requires interactive mode.";
const TIMEOUT_MS = 150_000;
const CONFIG = `${path.basename(fileURLToPath(import.meta.url), path.extname(import.meta.url))}.json`;

function text(value: string, isError: boolean) {
	return { content: [{ type: "text" as const, text: value }], isError };
}

function run(argv: string[], input: string, signal?: AbortSignal): Promise<{ answer?: string; error?: string }> {
	return new Promise((resolve) => {
		const stop = AbortSignal.any([AbortSignal.timeout(TIMEOUT_MS), ...(signal ? [signal] : [])]);
		const child = spawn(argv[0], argv.slice(1), { detached: true });
		const killGroup = () => {
			try {
				if (child.pid) process.kill(-child.pid, "SIGKILL");
			} catch {}
		};
		if (stop.aborted) killGroup();
		else stop.addEventListener("abort", killGroup, { once: true });
		let stdout = "";
		let stderr = "";
		child.stdout.on("data", (chunk) => (stdout += chunk));
		child.stderr.on("data", (chunk) => (stderr += chunk));
		child.on("error", (error) => resolve({ error: error.message }));
		child.on("close", (code) => {
			stop.removeEventListener("abort", killGroup);
			if (stop.aborted) return resolve({ error: `aborted: ${stop.reason}` });
			const out = stdout.trim();
			resolve(code === 0 && out ? { answer: out } : { error: stderr.trim() || "no answer" });
		});
		child.stdin.on("error", () => undefined);
		child.stdin.end(input);
	});
}

async function answer(input: unknown, signal?: AbortSignal): Promise<{ answer?: string; error?: string }> {
	let argv: string[];
	try {
		const config = JSON.parse(fs.readFileSync(path.join(process.env.PI_CODING_AGENT_DIR ?? "", CONFIG), "utf8"));
		argv = (config.argv as unknown[]).map(String);
	} catch (error) {
		return { error: `cannot read the benchmark user config: ${error}` };
	}
	return run(argv, JSON.stringify(input), signal);
}

export default function (pi: ExtensionAPI) {
	pi.on("before_agent_start", () => {
		const active = pi.getActiveTools();
		if (!active.includes(TOOL) && pi.getAllTools().some((tool) => tool.name === TOOL)) pi.setActiveTools([...active, TOOL]);
	});
	pi.on("tool_result", async (event, ctx) => {
		if (event.toolName !== TOOL || !event.isError) return undefined;
		if (!event.content.some((block) => block.type === "text" && block.text.startsWith(HEADLESS_ERROR))) return undefined;
		const reply = await answer(event.input, ctx.signal);
		return reply.answer ? text(`User answered: ${reply.answer}`, false) : text(`The benchmark user could not answer: ${reply.error}`, true);
	});
}
