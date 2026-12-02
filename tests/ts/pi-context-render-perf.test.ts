import assert from "node:assert/strict";
import { test } from "node:test";
import { Background } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";
import { LiveView } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/live-view.ts";
import { Registry } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";

delete process.env.PI_CONTEXT_CHILD;

const ENTRIES = 25_000;
const FINISHED_RUNS = 500;
const FRAMES = 20;

const message = (index: number) => ({ type: "message", message: { role: "assistant", usage: { input: 1, output: 1, totalTokens: index } } });

/** A session of 25,000 entries with 500 finished runs that counts how often the branch is read. */
const session = () => {
	const registry = new Registry();
	const runs = Array.from({ length: FINISHED_RUNS }, (_, index) => ({ id: `r${index}`, name: `run${index}`, role: "reader", background: true, state: "done" as const, task: "t", startedAt: 1_000, endedAt: 2_000 + index, unread: `[fork run${index}] done` }));
	runs.forEach((run) => registry.start(run));
	const entries: object[] = [...Array.from({ length: ENTRIES }, (_, index) => message(index))];
	const widgets: any[] = [];
	const state = { scans: 0, leaf: "a" };
	const view = new LiveView(registry);
	view.bind({ hasUI: true, ui: { setWidget: (_key: string, widget?: unknown) => widgets.push(widget) }, sessionManager: { getLeafId: () => state.leaf, getBranch: () => (state.scans++, entries) } } as any);
	return { registry, view, widgets, state };
};

test("the widget never scans the session across many frames, run updates and branch changes", () => {
	const { registry, view, widgets, state } = session();
	const paint = { fg: (_color: string, text: string) => text, bold: (text: string) => text };
	for (let frame = 0; frame < FRAMES; frame++) {
		registry.update(`r${frame}`, { unread: `[fork run${frame}] again` });
		widgets.at(-1)(undefined, paint).render(200);
	}
	assert.equal(widgets.at(-1)(undefined, paint).render(200).length, 2);
	state.leaf = "b";
	view.refresh();
	assert.equal(state.scans, 0);
	view.release();
});

test("the results digest never scans the session across many digests", () => {
	const { registry, view, state } = session();
	const background = new Background({ sendMessage: () => undefined } as any, registry);
	background.view = view;
	const digested = background.digestMessage()?.content;
	assert.equal(digested?.split("\n").length, FINISHED_RUNS + 1);
	for (let digest = 0; digest < FRAMES; digest++) {
		registry.update(`r${digest}`, { unread: `[fork run${digest}] again` });
		background.digestMessage()?.content;
	}
	assert.equal(state.scans, 0);
	view.release();
});

test("a render builds the widget lines once", () => {
	const { view, widgets } = session();
	const lines = view.lines.bind(view);
	let built = 0;
	view.lines = (...args) => (built++, lines(...args));
	view.refresh();
	widgets.at(-1)(undefined, { fg: (_color: string, text: string) => text, bold: (text: string) => text });
	assert.equal(built, 1);
	view.release();
});

test("the widget reads each run's owner a bounded number of times however many runs it draws", () => {
	const registry = new Registry();
	let reads = 0;
	for (let index = 0; index < FINISHED_RUNS; index++) {
		const run: any = { id: `r${index}`, name: `run${index}`, role: "reader", state: "running", task: "t", startedAt: 1_000, from: index ? `run${index - 1}` : undefined };
		Object.defineProperty(run, "owner", { get: () => (reads++, undefined), set: () => undefined, enumerable: true });
		registry.start(run);
	}
	new LiveView(registry).lines(2_000);
	assert.ok(reads < FINISHED_RUNS * FRAMES, `${reads} owner reads`);
});
