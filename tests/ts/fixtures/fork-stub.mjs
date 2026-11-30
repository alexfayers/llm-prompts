// Stands in for `pi --mode rpc` as a fork child: the task text picks the reply, STUB_STEER waits for a steer command and exits slowly once its input closes, a resumed fork replies slowly, STUB_INSPECT reports how the child was started, STUB_CACHE_READ:<n> sets the cache read of the last reply, STUB_LOG names a file that logs each prompt and its slow first reply, STUB_MODES names a file that logs each child's run id and fork mode at start, STUB_LIFE:<file> logs the prompt and the child's exit to that file, and STUB_COMPLY or a cold stub's prompt calls reply with the arguments its prompt asks for (without calling it when STUB_BAD_STUB is set), STUB_REPLY:<json> calls reply with those arguments, a cold child continuing a session exits 1 when the cwd in its session header is gone, a new cold session records its cwd in the header, and a cold worker, or a fork told STUB_TURN, writes one assistant entry per prompt into its session.
import { execFileSync } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import net from "node:net";
import { dirname } from "node:path";
import { createInterface } from "node:readline";

const out = (record) => process.stdout.write(`${JSON.stringify(record)}\n`);
const usage = (cacheRead) => ({ input: 10, output: 5, cacheRead, cacheWrite: 1 });
const flag = (name) => process.argv[process.argv.indexOf(name) + 1];
const seed = process.argv.includes("--session") ? flag("--session") : undefined;
const card = process.argv.includes("--append-system-prompt") ? flag("--append-system-prompt") : undefined;
const handshake = process.env.PI_CONTEXT_CHILD;
const coldSession = process.argv.includes("--session-dir") ? `${flag("--session-dir")}/session.jsonl` : card && seed;
if (process.argv.includes("--session-dir")) {
	mkdirSync(flag("--session-dir"), { recursive: true });
	writeFileSync(coldSession, `${JSON.stringify({ type: "session", version: 3, id: process.env.PI_CONTEXT_RUN_ID, cwd: process.cwd() })}\n`);
} else if (card && seed && existsSync(seed)) {
	const { cwd } = JSON.parse(readFileSync(seed, "utf8").split("\n")[0]);
	if (cwd && !existsSync(cwd)) {
		console.error(`Stored session working directory does not exist: ${cwd}`);
		process.exit(1);
	}
}
if (process.env.STUB_MODES) appendFileSync(process.env.STUB_MODES, `${process.env.PI_CONTEXT_RUN_ID} ${process.env.PI_CONTEXT_FORK_MODE}\n`);
let life;
let reply = "";
let exitDelayMs = 0;
let body = "";

/** Sends the bridge one call of `tool`, and returns the call's reply text or error. */
function callBridge(socketPath, tool) {
	return new Promise((resolve, reject) => {
		const socket = net.connect(socketPath, () => {
			socket.write(`${JSON.stringify({ id: 1, tool, args: { query: "q" } })}\n`);
		});
		socket.setEncoding("utf8");
		socket.once("data", (data) => {
			socket.destroy();
			const { result, error } = JSON.parse(data);
			resolve(error === undefined ? result.content[0].text : `error ${error}`);
		});
		socket.once("error", reject);
	});
}

async function replyTo(text) {
	const bridged = /STUB_BRIDGE(?::(\S+))?/.exec(text);
	if (bridged) return `echo: ${await callBridge(JSON.parse(readFileSync(handshake, "utf8")).bridge.socket, bridged[1] ?? "mcp__semble__search")}`;
	if (text.includes("STUB_CRASH")) process.exit(3);
	if (text.includes("Your session stopped")) await new Promise((resolve) => setTimeout(resolve, 600));
	if (text.includes("STUB_HANG")) await new Promise(() => undefined);
	const gate = /STUB_GATE:(\S+)/.exec(text)?.[1];
	if (gate) {
		while (!existsSync(gate)) await new Promise((resolve) => setTimeout(resolve, 20));
		return `OUTCOME done ref:rc-fork-${gate.split("/").pop()}`;
	}
	if (text.includes("STUB_REPORT")) return "OUTCOME done ref:rc-fork-x\nbody line";
	if (text.includes("STUB_SWITCH")) {
		const { worktree } = JSON.parse(readFileSync(handshake, "utf8"));
		writeFileSync(`${worktree}/switched.txt`, "left behind");
		execFileSync("git", ["-C", worktree, "switch", "-c", "elsewhere"]);
		return "OUTCOME done ref:rc-fork-s";
	}
	if (text.includes("STUB_WRITE")) {
		const { worktree } = JSON.parse(readFileSync(handshake, "utf8"));
		body = `${readFileSync(handshake, "utf8")}\n${text}\nworktreeEnv ${process.env.PI_CONTEXT_WORKTREE}\ncwd ${process.cwd()}`;
		writeFileSync(`${worktree}/written-${process.pid}.txt`, "from the fork");
		execFileSync("git", ["-C", worktree, "add", "."]);
		execFileSync("git", ["-C", worktree, "commit", "-m", "write"]);
		return text.includes("STUB_NO_OUTCOME") ? body : `OUTCOME done ref:rc-fork-w\n${body}`;
	}
	if (!text.includes("STUB_INSPECT")) return `echo: ${text}`;
	return JSON.stringify({
		socketExists: existsSync(JSON.parse(readFileSync(handshake, "utf8")).bridge?.socket ?? ""),
		args: process.argv.slice(2),
		cwd: process.cwd(),
		handshake: JSON.parse(readFileSync(handshake, "utf8")),
		handshakeMode: statSync(handshake).mode & 0o777,
		seed: seed && readFileSync(seed, "utf8").trim().split("\n").map((line) => JSON.parse(line)),
		card: card && readFileSync(card, "utf8"),
		leadPrefix: existsSync(`${dirname(handshake)}/lead-prefix.json`) ? JSON.parse(readFileSync(`${dirname(handshake)}/lead-prefix.json`, "utf8")) : undefined,
		summaryUsage: existsSync(`${dirname(handshake)}/summary-usage.json`) ? JSON.parse(readFileSync(`${dirname(handshake)}/summary-usage.json`, "utf8")) : undefined,
		prompt: text,
		env: { role: process.env.PI_CONTEXT_ROLE, runId: process.env.PI_CONTEXT_RUN_ID, mode: process.env.PI_CONTEXT_FORK_MODE, worktree: process.env.PI_CONTEXT_WORKTREE, permissionParent: process.env.PI_SUBAGENT_PARENT_SESSION, membersFile: process.env.PI_CONTEXT_MEMBERS_FILE, cacheRetention: process.env.PI_CACHE_RETENTION },
	});
}

for await (const line of createInterface({ input: process.stdin })) {
	const command = JSON.parse(line);
	const respond = (data) => out({ id: command.id, type: "response", command: command.type, success: true, data });
	life ??= command.type === "prompt" ? /STUB_LIFE:(\S+)/.exec(command.message)?.[1] : undefined;
	if (life && command.type === "prompt") appendFileSync(life, "prompt\n");
	if (command.type === "prompt" && command.message.includes("STUB_STEER")) {
		exitDelayMs = 300;
		respond({ disposition: "started" });
	} else if (command.type === "steer") {
		respond({ disposition: "queued" });
		reply = `OUTCOME done ref:rc-fork-s\nsteered: ${command.message}`;
		out({ type: "message_end", message: { role: "assistant", usage: usage(100) } });
		out({ type: "agent_settled", aborted: false });
	} else if (command.type === "prompt") {
		reply = await replyTo(command.message);
		const turnFile = coldSession || (command.message.includes("STUB_TURN") && seed);
		if (turnFile) appendFileSync(turnFile, `${JSON.stringify({ type: "message", id: `a-${process.env.PI_CONTEXT_RUN_ID}`, message: { role: "assistant", usage: usage(100) } })}\n`);
		respond({ disposition: "started" });
		if (process.env.STUB_LOG) {
			appendFileSync(process.env.STUB_LOG, `${process.env.PI_CONTEXT_RUN_ID} prompt\n`);
			await new Promise((resolve) => setTimeout(resolve, 200));
			appendFileSync(process.env.STUB_LOG, `${process.env.PI_CONTEXT_RUN_ID} message_end\n`);
		}
		out({ type: "message_end", message: { role: "assistant", usage: usage(100) } });
		const replied = (/STUB_REPLY:(\{.*\})/.exec(command.message) ?? ((command.message.includes("STUB_COMPLY") || (command.message.includes("You hold the system prompt") && !process.env.STUB_BAD_STUB)) && /call reply with (\{[^}]*\})/.exec(command.message)))?.[1];
		if (replied) out({ type: "tool_execution_end", toolName: "reply", isError: false, result: { details: JSON.parse(replied) } });
		out({ type: "message_end", message: { role: "assistant", usage: usage(Number(/STUB_CACHE_READ:(\d+)/.exec(command.message)?.[1] ?? 200)) } });
		out({ type: "agent_settled", aborted: false });
	} else if (command.type === "get_last_assistant_text") respond({ text: reply });
}
await new Promise((resolve) => setTimeout(resolve, exitDelayMs));
if (life) appendFileSync(life, "exit\n");
