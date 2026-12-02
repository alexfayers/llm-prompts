import assert from "node:assert/strict";
import { afterEach, beforeEach, mock, test } from "node:test";
import { useEnv } from "./helpers.ts";

const { default: extension, PASTE_WINDOW_MS } = await import("../../src/llm_prompts/prompts/pi/extensions/herdr-prompt-queue.ts");

const paste = (text: string) => `\x1b[200~${text}\x1b[201~`;
const flush = () => new Promise((done) => setImmediate(done));

let inputs: Set<(data: string) => { consume?: boolean } | undefined>;
let editor: string;
let idle: boolean;
let pasted: string[];
let sent: [string, unknown][];
let handlers: Record<string, Function[]>;
let status: string | undefined;
let notices: string[];

const key = (data: string) => [...inputs].some((handler) => Boolean(handler(data)?.consume));
const emit = async (event: string, payload: unknown = {}) => {
	for (const handler of handlers[event] ?? []) await handler(payload, ctx);
};
const ctx = {
	mode: "tui",
	isIdle: () => idle,
	ui: {
		onTerminalInput: (handler: any) => (inputs.add(handler), () => inputs.delete(handler)),
		getEditorText: () => editor,
		pasteToEditor: (text: string) => pasted.push(text),
		setEditorText: (text: string) => void (editor = text),
		setStatus: (_key: string, text: string | undefined) => void (status = text),
		notify: (message: string) => void notices.push(message),
	},
};

async function start() {
	handlers = {};
	extension({ on: (event: string, handler: Function) => (handlers[event] ??= []).push(handler), sendUserMessage: (text: string, options: unknown) => sent.push([text, options]) } as any);
	await emit("session_start");
}

useEnv({ HERDR_ENV: "1" });
beforeEach(() => {
	mock.timers.enable({ apis: ["setTimeout"] });
	inputs = new Set();
	editor = "draft";
	idle = false;
	pasted = [];
	sent = [];
	status = undefined;
	notices = [];
});
const queueWhileIdle = async () => {
	idle = true;
	await start();
	key(paste("from herdr"));
	key("\r");
};
afterEach(() => mock.timers.reset());

test("a paste then Enter while streaming is queued as a follow-up and kept out of the draft", async () => {
	await start();
	assert.equal(key(paste("from herdr")), true);
	assert.equal(key("\r"), true);
	assert.deepEqual(sent, [["from herdr", { deliverAs: "followUp" }]]);
	assert.deepEqual(pasted, []);
});

test("while idle the prompt waits for the user's submit and follows it", async () => {
	idle = true;
	await start();
	key(paste("from herdr"));
	key("\r");
	assert.deepEqual(sent, []);
	key("\r");
	await emit("input", { source: "interactive", text: "draft" });
	assert.deepEqual(sent, []);
	await emit("agent_start");
	assert.deepEqual(sent, [["from herdr", { deliverAs: "followUp" }]]);
});

test("while idle the prompt is sent once the user clears the editor", async () => {
	idle = true;
	await start();
	key(paste("from herdr"));
	key("\r");
	key("x");
	await flush();
	assert.deepEqual(sent, []);
	editor = "";
	key("\x03");
	await flush();
	assert.deepEqual(sent, [["from herdr", { deliverAs: "followUp" }]]);
});

test("a paste followed by another key reaches the editor unchanged", async () => {
	await start();
	assert.equal(key(paste("mine")), true);
	assert.equal(key("a"), false);
	assert.deepEqual(pasted, ["mine"]);
	assert.deepEqual(sent, []);
});

test("a paste with nothing after it reaches the editor when the window ends", async () => {
	await start();
	key(paste("mine"));
	mock.timers.tick(PASTE_WINDOW_MS);
	assert.deepEqual(pasted, ["mine"]);
	assert.equal(key("\r"), false);
	assert.deepEqual(sent, []);
});

test("a paste into an empty editor is not held", async () => {
	editor = "";
	await start();
	assert.equal(key(paste("anything")), false);
});

test("nothing is held outside Herdr", async () => {
	delete process.env.HERDR_ENV;
	await start();
	assert.equal(inputs.size, 0);
});

test("a queued prompt shows a status line until it is sent", async () => {
	await queueWhileIdle();
	assert.match(status ?? "", /herdr prompt queued/);
	await emit("agent_start");
	assert.equal(status, undefined);
});

test("a submit that starts no agent run still lets clearing the editor send the prompt", async () => {
	await queueWhileIdle();
	await emit("input", { source: "interactive", text: "draft" });
	editor = "";
	key("\x03");
	await flush();
	assert.deepEqual(sent, [["from herdr", { deliverAs: "followUp" }]]);
});

test("shutdown puts a queued prompt back into the editor", async () => {
	await queueWhileIdle();
	await emit("session_shutdown");
	assert.equal(editor, "draft\nfrom herdr");
	assert.equal(notices.length, 1);
	assert.match(notices[0], /from herdr/);
	assert.deepEqual(sent, []);
	assert.equal(status, undefined);
});

test("shutdown releases a held paste at once and leaves no timer", async () => {
	await start();
	key(paste("mine"));
	await emit("session_shutdown");
	assert.deepEqual(pasted, ["mine"]);
	mock.timers.tick(PASTE_WINDOW_MS);
	assert.deepEqual(pasted, ["mine"]);
});

test("Shift+Enter after a paste is not taken as a herdr submit", async () => {
	await start();
	key(paste("mine"));
	assert.equal(key("\x1b[13;2u"), false);
	assert.deepEqual(pasted, ["mine"]);
});
