import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { LiveView } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/live-view.ts";
import { MEMBERS_FILE, registryOf, type Run } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";
import { registerForkPicker } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/transcript-view.ts";
import { loadExtension, tempDir } from "./helpers.ts";

delete process.env.PI_CONTEXT_CHILD;

const PLAIN = { fg: (_color: string, text: string) => text, bold: (text: string) => text };
const run = (patch: Partial<Run> = {}): Run => ({ id: "r1", name: "scout", role: "reader", state: "running", task: "t", startedAt: 1_000, ...patch });
const message = (id: string, body: object) => ({ type: "message", id, message: body });
const seedOf = (files: string, entries: object[]) => {
	fs.mkdirSync(files, { recursive: true });
	fs.writeFileSync(path.join(files, "handshake.json"), JSON.stringify({ role: "reader", inherited: "lead-2" }));
	fs.writeFileSync(path.join(files, "seed.jsonl"), [{ type: "session", id: "h" }, ...entries].map((entry) => JSON.stringify(entry)).join("\n") + "\n");
};
const LEAD = [message("lead-1", { role: "user", content: "lead secret" }), message("lead-2", { role: "assistant", content: [{ type: "text", text: "lead reply" }] })];

test("/forks picks a fork and opens an overlay with its own turns, following its file until escape", async () => {
	const files = tempDir("transcript-view");
	const own = [
		message("f1", { role: "user", content: [{ type: "text", text: "find the bug" }] }),
		message("f2", { role: "assistant", content: [{ type: "text", text: "Looking." }, { type: "toolCall", id: "c1", name: "bash", arguments: { command: "rg bug" } }] }),
		message("f3", { role: "toolResult", toolName: "bash", content: [{ type: "text", text: ["a", "b", "c", "d", "e", "f"].join("\n") }] }),
	];
	seedOf(files, [...LEAD, ...own]);
	const extension = await loadExtension("pi-context/index", { agentDir: tempDir("transcript-view") });
	registryOf().start(run({ id: "tv-live", agent: "reasoner", files }));
	const team = tempDir("transcript-view");
	fs.writeFileSync(path.join(team, MEMBERS_FILE), JSON.stringify([run({ id: "tv-member", state: "done", startedAt: 2_000 })]));
	registryOf().start(run({ id: "tv-team", name: "crew", role: "team", state: "done", files: team, startedAt: 3_000 }));
	let options: string[] = [];
	let overlay: unknown;
	let component: any;
	let closed = false;
	let renders = 0;
	const ui = {
		...extension.ctx.ui,
		select: async (_title: string, items: string[]) => ((options = items), items[0]),
		custom: (factory: any, opts: any) => {
			overlay = opts?.overlay;
			component = factory({ requestRender: () => renders++, terminal: { rows: 40 } }, PLAIN, { matches: (data: string, id: string) => data === "\x1b" && id === "tui.select.cancel" }, () => (closed = true));
			return Promise.resolve();
		},
	};
	await extension.runCommand("forks", "", extension.makeCtx({ ui }));
	assert.match(options[0], /^1\. scout \[reasoner\] running/);
	assert.ok(options.some((option) => /^\d+\. scout \[reader\] done/.test(option)));
	assert.ok(options.some((option) => /^\d+\. crew \[team\]/.test(option)));
	assert.equal(overlay, true);
	assert.match(component.render(80)[0], /scout \[reasoner\] running/);
	assert.deepEqual(component.render(80).slice(1, -2), ["> find the bug", "Looking.", "\u2192 bash: rg bug", "  a", "  b", "  c", "  d", "  ... 2 more lines"]);
	seedOf(files, [...LEAD, ...own, message("f4", { role: "assistant", content: [{ type: "text", text: "progress" }] })]);
	component.refresh();
	assert.ok(renders > 0);
	assert.equal(component.render(80).at(-3), "progress");
	component.handleInput("\x1b");
	assert.ok(closed);
});

test("/forks opens nothing outside the TUI", async () => {
	const extension = await loadExtension("pi-context/index", { agentDir: tempDir("transcript-view") });
	registryOf().start(run({ id: "tv-headless" }));
	let asked = false;
	const ui = { ...extension.ctx.ui, select: async () => ((asked = true), undefined) };
	await extension.runCommand("forks", "", extension.makeCtx({ mode: "rpc", ui }));
	assert.equal(asked, false);
});

const overlayOf = async (extension: Awaited<ReturnType<typeof loadExtension>>, pick: RegExp, nth = 0) => {
	let component: any;
	const ui = {
		...extension.ctx.ui,
		select: async (_title: string, items: string[]) => items.filter((item) => pick.test(item))[nth],
		custom: (factory: any) => ((component = factory({ requestRender: () => {}, terminal: { rows: 40 } }, PLAIN, { matches: () => false }, () => {})), Promise.resolve()),
	};
	await extension.runCommand("forks", "", extension.makeCtx({ ui }));
	return component;
};
const type = (component: any, text: string) => [...text, "\r"].forEach((key) => component.handleInput(key));

test("the fork view sends typed text to a live fork as the user's steer, shows the outcome and tells the lead", async () => {
	const messages: unknown[][] = [];
	const extension = await loadExtension("pi-context/index", { agentDir: tempDir("transcript-view"), pi: { sendMessage: (...args: unknown[]) => void messages.push(args) } });
	registryOf().start(run({ id: "tv-steer", name: "steered", startedAt: 9_000 }));
	const component = await overlayOf(extension, /steered/);
	type(component, "try the other file");
	await new Promise((resolve) => setImmediate(resolve));
	assert.deepEqual(registryOf().get("tv-steer")?.held, ["[from the user] try the other file"]);
	assert.ok(component.render(80).some((line: string) => line.includes("held the message for fork steered until it starts.")));
	assert.match(JSON.stringify(messages), /the user sent fork steered: \\"try the other file\\"/);
});

test("the fork view is read-only for a team member, a stub and an older fork of the same name", async () => {
	const messages: unknown[] = [];
	const extension = await loadExtension("pi-context/index", { agentDir: tempDir("transcript-view"), pi: { sendMessage: (...args: unknown[]) => void messages.push(args) } });
	const team = tempDir("transcript-view");
	fs.writeFileSync(path.join(team, MEMBERS_FILE), JSON.stringify([run({ id: "tv-ro-member", name: "helper", startedAt: 9_800 })]));
	registryOf().start(run({ id: "tv-ro-team", name: "squad", role: "team", files: team, startedAt: 9_700 }));
	registryOf().start(run({ id: "tv-ro-stub", name: "stubby", stub: true, startedAt: 9_600 }));
	for (const [id, startedAt] of [["tv-ro-old", 9_400], ["tv-ro-new", 9_500]] as const) {
		const files = tempDir("transcript-view");
		seedOf(files, []);
		registryOf().start(run({ id, name: "twin", state: "done", files, startedAt }));
	}
	for (const [pick, nth] of [[/helper/, 0], [/stubby/, 0], [/twin/, 1]] as const) {
		const component = await overlayOf(extension, pick, nth);
		type(component, "hello");
		await new Promise((resolve) => setImmediate(resolve));
		assert.match(component.render(80)[0], /read-only/, String(pick));
		assert.ok(!component.render(80).some((line: string) => line.startsWith("> hello")), String(pick));
	}
	assert.match((await overlayOf(extension, /twin/, 0)).render(80)[0], /new task/);
	assert.deepEqual(messages, []);
});

test("the fork view streams a live fork's message before its session file holds it, then shows it once", async () => {
	const files = tempDir("transcript-view");
	const prompt = message("s1", { role: "user", content: "count files" });
	seedOf(files, [...LEAD, prompt]);
	const extension = await loadExtension("pi-context/index", { agentDir: tempDir("transcript-view") });
	const view = new LiveView(registryOf());
	registerForkPicker(extension.pi, async () => "", registryOf(), view);
	registryOf().start(run({ id: "tv-stream", name: "streamer", files, startedAt: 9_900 }));
	let emit: (record: object) => void = () => {};
	view.watch("tv-stream", { watch: (listener) => ((emit = listener), () => {}) });
	const component = await overlayOf(extension, /streamer/);
	const body = () => component.render(80).slice(1, -2);
	const reply = { role: "assistant", timestamp: 5, content: [{ type: "text", text: "Counting now" }, { type: "toolCall", id: "c1", name: "bash", arguments: { command: "ls | wc -l" } }] };
	emit({ type: "message_update", message: { ...reply, content: [{ type: "text", text: "Counting" }] } });
	component.refresh();
	assert.deepEqual(body(), ["> count files", "Counting"]);
	emit({ type: "message_end", message: reply });
	component.refresh();
	assert.deepEqual(body(), ["> count files", "Counting now", "\u2192 bash: ls | wc -l"]);
	seedOf(files, [...LEAD, prompt, message("s2", { ...reply })]);
	component.refresh();
	assert.deepEqual(body(), ["> count files", "Counting now", "\u2192 bash: ls | wc -l"]);
});
