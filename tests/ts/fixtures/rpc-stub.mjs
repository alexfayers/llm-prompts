// Stands in for `pi --mode rpc`: the prompt text picks the behaviour, and a steer ends a turn that says whether a prompt came first.
const out = (record) => process.stdout.write(`${JSON.stringify(record)}\n`);
const usage = (cacheRead) => ({ input: 10, output: 5, cacheRead, cacheWrite: 1 });
const respond = (cmd, data) => out({ id: cmd.id, type: "response", command: cmd.type, success: true, data });
let lastText = null;
let pendingUi = null;
let prompted = false;

function runTurn(text) {
	lastText = `echo: ${text}`;
	const assistant = (cacheRead) => out({ type: "message_end", message: { role: "assistant", usage: usage(cacheRead) } });
	assistant(100);
	assistant(200);
	out({ type: "agent_settled", aborted: false });
}

function onPrompt(cmd) {
	const text = cmd.message;
	prompted = true;
	if (text === "crash") process.exit(3);
	respond(cmd, { disposition: text === "handled" ? "handled" : "started" });
	if (text === "handled") lastText = "stale";
	if (text === "handled" || text === "hang") return;
	if (text === "garbage") {
		process.stdout.write("not json\n{\"type\":\n");
		out({ type: "message_end", message: { role: "user", content: "x" } });
	}
	if (text === "ui") {
		pendingUi = text;
		out({ type: "extension_ui_request", id: "ui-1", method: "confirm", title: "ok?" });
		return;
	}
	if (text === "reply") {
		out({ type: "tool_execution_end", toolName: "reply", isError: true, result: { details: {} } });
		out({ type: "tool_execution_end", toolName: "reply", isError: false, result: { details: { outcome: "done", ref: "r1" } } });
	}
	if (text === "compact") {
		out({ type: "tool_execution_end", toolName: "compact_now", isError: false, result: { details: {} } });
		out({ type: "agent_settled", aborted: true });
		out({ type: "compaction_start", reason: "manual" });
		out({ type: "compaction_end", reason: "manual", aborted: false, willRetry: false });
		setTimeout(() => runTurn("after compaction"), 50);
		return;
	}
	if (text === "update") out({ type: "tool_execution_update", toolCallId: "t1", partialResult: { content: [{ type: "text", text: "x".repeat(50_000) }] } });
	if (text === "notify") out({ type: "extension_ui_request", id: "ui-n", method: "notify", message: "hi" });
	runTurn(text);
}

function onLine(line) {
	const cmd = JSON.parse(line);
	if (cmd.type === "prompt") onPrompt(cmd);
	else if (cmd.type === "extension_ui_response") {
		if (pendingUi) runTurn(`ui:${JSON.stringify({ confirmed: cmd.confirmed, cancelled: cmd.cancelled })}`);
		pendingUi = null;
	} else if (cmd.type === "steer") {
		respond(cmd);
		runTurn(`${prompted ? "after" : "before"} the prompt: ${cmd.message}`);
	} else if (cmd.type === "get_last_assistant_text") respond(cmd, { text: lastText });
	else if (cmd.type === "abort") {
		respond(cmd);
		out({ type: "agent_settled", aborted: true });
	}
}

let buffer = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", (chunk) => {
	buffer += chunk;
	for (let at = buffer.indexOf("\n"); at >= 0; at = buffer.indexOf("\n")) {
		const line = buffer.slice(0, at);
		buffer = buffer.slice(at + 1);
		if (line) onLine(line);
	}
});
if (process.env.STUB_IGNORE_TERM) process.on("SIGTERM", () => undefined);
if (process.env.STUB_IGNORE_EOF) setInterval(() => undefined, 1000);
else process.stdin.on("end", () => process.exit(0));
