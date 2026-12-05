import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { afterEach, beforeEach, describe, mock, test } from "node:test";
import { tempDir } from "./helpers.ts";
import { Background, registerBackgroundHooks } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";
import { LiveView, registerLiveView } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/live-view.ts";
import { MEMBERS_FILE, Registry, type Run } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";

delete process.env.PI_CONTEXT_CHILD;
delete process.env.PI_CACHE_RETENTION;

const PLAIN_PAINT = { fg: (_color: string, text: string) => text, bold: (text: string) => text };
const run = (patch: Partial<Run> = {}): Run => ({ id: "r1", name: "scout", role: "reader", state: "running", task: "t", startedAt: 1_000, ...patch });

test("the widget follows a background fork's events and clears when it ends", () => {
	const registry = new Registry();
	const background = new Background({ sendMessage: () => undefined } as any, registry);
	background.view = new LiveView(registry);
	const widgets: unknown[] = [];
	background.view.bind({ hasUI: true, ui: { setWidget: (_key: string, widget?: unknown) => widgets.push(widget) } } as any);
	const listeners: ((record: any) => void)[] = [];
	registry.start(run({ target: "/repo/worktrees/feature-branch" }));
	background.attach("r1", { steer: async () => undefined, watch: (listener) => (listeners.push(listener), () => listeners.splice(0)) });
	for (const record of [
		{ type: "message_end", message: { role: "assistant", content: [{ type: "text", text: "looking" }], usage: { input: 1_000, cacheRead: 40_000, cacheWrite: 1_000, output: 500 } } },
		{ type: "tool_execution_start", toolName: "bash", args: { command: "cd /repo/worktrees/feature-branch && git diff --stat" } },
	]) listeners.forEach((listener) => listener(record));
	const paint = { fg: (color: string, text: string) => `<${color}>${text}`, bold: (text: string) => `*${text}*` };
	const rendered = (widgets.at(-1) as any)(undefined, paint).render(200);
	assert.equal(rendered[0], "<dim>Background forks");
	background.view.window = 1_000_000;
	assert.equal(background.view.lines(66_000, paint)?.[1], "<accent>\u25d1 <accent>*scout* <warning>[reader] <dim>1m05s \u00b7 1 turn \u00b7 feature-branch<dim> \u00b7 ctx 43k/1M  <muted>bash: git diff --stat");
	listeners.forEach((listener) => listener({ type: "message_end", message: { role: "assistant", content: [], usage: { input: 30_000, cacheRead: 10_000 } } }));
	assert.match(background.view.lines(66_000, paint)?.[1] ?? "", /<error> \u00b7 cache 25%/);
	listeners.forEach((listener) => listener({ type: "message_end", message: { role: "assistant", content: [], usage: { input: 100_000, cacheRead: 500_000 } } }));
	assert.match(background.view.lines(66_000, paint)?.[1] ?? "", /<warning> \u00b7 ctx 600k\/1M/);
	assert.ok(background.view.lines(66_000, paint, 20)?.every((line) => line.length < 40));
	registry.start(run({ id: "r2", name: "cold-one", model: "prov/anthropic.claude-opus-5-5:medium" }));
	assert.match(background.view.lines(66_000, paint)?.[2] ?? "", /<mdLink>\[reader \u00b7 opus\]/);
	registry.start(run({ id: "r3", name: "typed", agent: "reasoner", model: "prov/anthropic.claude-opus-5-5:medium" }));
	assert.match(background.view.lines(66_000, paint)?.[3] ?? "", /<mdLink>\[reasoner \u00b7 opus\]/);
	registry.update("r3", { state: "done" });
	registry.update("r2", { state: "done" });
	registry.update("r1", { state: "done" });
	assert.equal(widgets.at(-1), undefined);
	assert.equal(listeners.length, 0);
});

test("a queued fork's row says queued in place of its running time", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run({ queued: { message: "m", resume: false } }));
	const paint = { fg: (color: string, text: string) => `<${color}>${text}`, bold: (text: string) => `*${text}*` };
	assert.equal(view.lines(66_000, paint)?.[1], "<dim>\u25cb <accent>*scout* <warning>[reader] <dim>queued");
});

test("finished forks fold into one summary row, each count in its outcome's color, while live forks keep their own rows", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	for (const id of ["l1", "l2", "l3"]) registry.start(run({ id, name: id }));
	const states: Run["state"][] = ["done", "done", "done", "done", "done", "done", "done", "done", "found-it", "found-it", "blocked", "failed"];
	states.forEach((state, index) => registry.start(run({ id: `f${index}`, name: `f${index}`, state, lastRequestAt: 1_000 + index * 10_000, unread: "r" })));
	const lines = view.lines(62_000) ?? [];
	assert.equal(lines.length, 5);
	assert.equal(lines[4], "8 done \u00b7 2 found-it \u00b7 1 blocked \u00b7 1 failed \u00b7 cache 4-6m");
	const paint = { fg: (color: string, text: string) => `<${color}>${text}`, bold: (text: string) => `*${text}*` };
	assert.equal(view.lines(62_000, paint)?.[4], "<success>8 done<dim> \u00b7 <success>2 found-it<dim> \u00b7 <warning>1 blocked<dim> \u00b7 <error>1 failed<dim> \u00b7 cache 4-6m");
});

test("a widget whose session ended stops listening, so a reload's stale context cannot break the next fork", () => {
	const registry = new Registry();
	const handlers = new Map<string, (...args: any[]) => void>();
	registerLiveView({ on: (event: string, handler: any) => handlers.set(event, handler), registerShortcut: () => undefined } as any, new LiveView(registry));
	let stale = false;
	handlers.get("session_start")?.({}, { hasUI: true, ui: { setWidget: () => { if (stale) throw new Error("stale ctx"); } } });
	stale = true;
	handlers.get("session_shutdown")?.({});
	assert.doesNotThrow(() => registry.start(run()));
});

test("a fork leaves the widget once its result reaches main, whatever its outcome, and returns while an aborted run re-announces it", () => {
	const registry = new Registry();
	const background = new Background({ sendMessage: () => undefined, appendEntry: () => undefined } as any, registry);
	const view = new LiveView(registry, (run) => background.received(run));
	const ctx = { isIdle: () => false, hasUI: false, sessionManager: { getBranch: () => [] } } as any;
	for (const [name, state] of [["d", "done"], ["f", "found-it"], ["b", "blocked"], ["x", "failed"]] as const) {
		registry.start(run({ id: name, name }));
		background.finish(ctx, name, { state, lastRequestAt: Date.now() }, `OUTCOME ${state} ref:rc`);
	}
	assert.equal(view.lines()?.length, 2);
	background.digestMessage()?.content;
	assert.equal(view.lines(), undefined);
	background.settle(true);
	assert.equal(view.lines()?.length, 2);
	assert.equal(background.digestMessage()?.content?.split("\n").length, 5);
	assert.equal(view.lines(), undefined);
	background.settle(false);
	assert.equal(view.lines(), undefined);
});

test("a result reaches main once, also when its fork finishes again before or after main settles", () => {
	const registry = new Registry();
	const background = new Background({ sendMessage: () => undefined, appendEntry: () => undefined } as any, registry);
	const ctx = { isIdle: () => false } as any;
	registry.start(run());
	for (const note of ["first", "second", "third"]) {
		registry.update("r1", { state: "running" });
		background.finish(ctx, "r1", { state: "done", ref: "rc" }, "OUTCOME done ref:rc", note);
		if (note === "third") background.settle(false);
		assert.equal(background.digestMessage()?.content, `[fork scout done] ${note} ref rc\n0 forks still running.`);
	}
	background.settle(false);
	assert.equal(background.digestMessage()?.content, undefined);
});

test("forks whose source is gone show as plain rows", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	const fork = (patch: Partial<Run>) => registry.start(run({ role: "reader", model: "prov/cheap:low", from: "stub-ab12", startedAt: 20_000, ...patch }));
	fork({ id: "a", name: "api-scan" });
	fork({ id: "b", name: "docs-scan" });
	fork({ id: "c", name: "fix-widget", role: "writer", model: undefined, from: undefined, startedAt: 5_000, target: "/repo/worktrees/fix-widget" });
	fork({ id: "d", name: "tests-scan", state: "failed", lastRequestAt: 60_000, unread: "r" });
	fork({ id: "e", name: "review", state: "done", model: undefined, from: undefined, lastRequestAt: 60_000, unread: "r" });
	assert.deepEqual(view.lines(125_000), [
		"Background forks",
		"\u25d3 api-scan [reader \u00b7 cheap:low] 1m45s \u00b7 0 turns",
		"\u25d3 docs-scan [reader \u00b7 cheap:low] 1m45s \u00b7 0 turns",
		"\u25d3 fix-widget [writer] 2m00s \u00b7 0 turns \u00b7 fix-widget",
		"1 done \u00b7 1 failed \u00b7 cache 4m",
	]);
});

test("forks started from a source are children of its row, which is dimmed once finished, and a source with no live child folds into the summary", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run({ id: "s", name: "stub-ab12", state: "done", stub: true, model: "prov/cheap:low", unread: "r", lastRequestAt: 90_000 }));
	registry.start(run({ id: "l", name: "old-fork", state: "done", unread: "r", lastRequestAt: 90_000 }));
	for (const id of ["a", "b"]) registry.start(run({ id, name: `kid-${id}`, from: "stub-ab12", cacheKey: "3f9a2c11", model: "prov/cheap:low", startedAt: 20_000 }));
	assert.deepEqual(view.lines(125_000), [
		"Background forks",
		"\u2713 stub-ab12 [reader \u00b7 cheap:low] done",
		"  \u251c \u25d3 kid-a [reader \u00b7 cheap:low] 1m45s \u00b7 0 turns",
		"  \u2514 \u25d3 kid-b [reader \u00b7 cheap:low] 1m45s \u00b7 0 turns",
		"1 done \u00b7 cache 5m",
	]);
	registry.update("a", { state: "done" });
	registry.update("b", { state: "done" });
	assert.equal(view.lines(125_000)?.length, 2);
});

test("a team's members show under its row from the file the team writes in its run dir", () => {
	const dir = tempDir("team");
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run({ id: "t", name: "lead-team", role: "team", files: dir, startedAt: 5_000 }));
	assert.deepEqual(view.lines(65_000)?.slice(1), ["\u25d3 lead-team [team] 1m00s \u00b7 0 turns"]);
	const member = (patch: Partial<Run>) => run({ owner: "t", startedAt: 35_000, ...patch });
	fs.writeFileSync(path.join(dir, MEMBERS_FILE), JSON.stringify([member({ id: "m1", name: "builder", role: "writer" }), member({ id: "m2", name: "checker", model: "prov/anthropic.claude-sonnet-5:low" }), member({ id: "m3", name: "gone", state: "done" })]));
	assert.deepEqual(view.lines(65_000)?.slice(1), [
		"\u25d3 lead-team [team] 1m00s \u00b7 0 turns",
		"  \u251c \u25d3 builder [writer] 30s",
		"  \u2514 \u25d3 checker [reader \u00b7 sonnet] 30s",
	]);
});

test("a team writes its members' state to its run dir", () => {
	const dir = tempDir("team");
	const file = path.join(dir, MEMBERS_FILE);
	const registry = new Registry(file);
	registry.start(run({ id: "m1", name: "builder", owner: "t" }));
	registry.update("m1", { state: "done" });
	assert.deepEqual(JSON.parse(fs.readFileSync(file, "utf8")).map((member: Run) => [member.name, member.state]), [["builder", "done"]]);
});

test("a fork row with a long command fits in 100 columns and shows the tool with a 40 character command", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	const listeners: ((record: any) => void)[] = [];
	const background = new Background({ sendMessage: () => undefined } as any, registry);
	background.view = view;
	registry.start(run({ id: "w", name: "w-795", model: "global.anthropic.claude-sonnet-5-5", target: "/repo/worktrees/audit-npm-log" }));
	background.attach("w", { steer: async () => undefined, watch: (listener) => (listeners.push(listener), () => undefined) });
	listeners.forEach((listener) => listener({ type: "tool_execution_start", toolName: "bash", args: { command: "git switch -c alexfayers/audit-npm-log -q && git add -A && git commit -m x" } }));
	const plain = (line?: string) => (line ?? "").replace(/\u001b\[[0-9;]*m/g, "");
	const row = plain(view.lines(276_000, undefined, 100)?.[1]);
	assert.ok(row.startsWith("\u25d0 w-795 [reader \u00b7 sonnet] 4m35s \u00b7 0 turns \u00b7 audit-npm-log  bash: git switch -c alexfa"));
	assert.equal(row.length, 100);
	assert.ok(row.endsWith("..."));
	assert.equal(plain(view.lines(276_000, undefined, 30)?.[1]), "\u25d0 w-795 [reader \u00b7 sonnet] 4...");
});

test("a restored team writes its lost members to its run dir, so its lead's widget drops them", () => {
	const dir = tempDir("team");
	const file = path.join(dir, MEMBERS_FILE);
	const registry = new Registry(file);
	registry.restore([run({ id: "m1", name: "builder", owner: "t" })]);
	assert.deepEqual(JSON.parse(fs.readFileSync(file, "utf8")).map((member: Run) => [member.name, member.state]), [["builder", "lost"]]);
});

test("a fork running for over an hour shows its hours", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run());
	assert.match(view.lines(1_000 + 3_725_000)?.[1] ?? "", / 1h02m /);
});

test("the collapsed fork list counts queued forks apart from running ones", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	for (let index = 0; index < 9; index++) registry.start(run({ id: `r${index}`, name: `r${index}`, ...(index < 2 && { queued: { message: "m", resume: false } }) }));
	assert.deepEqual(view.lines(62_000), ["7 forks running: 7 readers \u00b7 2 queued \u00b7 ctrl+shift+b expands"]);
});

test("a fork list taller than its row limit collapses until its shortcut expands it", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	for (let index = 0; index < 9; index++) registry.start(run({ id: `r${index}`, name: `r${index}` }));
	assert.deepEqual(view.lines(62_000), ["9 forks running: 9 readers \u00b7 ctrl+shift+b expands"]);
	view.toggle();
	assert.equal(view.lines(62_000)?.length, 10);
	view.toggle();
	assert.equal(view.lines(62_000)?.length, 1);
});

test("the widget is set only when it shows or hides, and in between repaints in place at most once a clock tick, only when its lines change", (t) => {
	t.mock.timers.enable({ apis: ["setInterval", "Date"], now: 0 });
	const registry = new Registry();
	const view = new LiveView(registry);
	const widgets: unknown[] = [];
	view.bind({ hasUI: true, ui: { setWidget: (_key: string, widget?: unknown) => widgets.push(widget) } } as any);
	registry.start(run({ startedAt: 0 }));
	const count = widgets.length;
	let repaints = 0;
	const widget = (widgets.at(-1) as any)({ requestRender: () => repaints++ }, PLAIN_PAINT);
	const listeners: ((record: any) => void)[] = [];
	view.watch("r1", { watch: (listener) => (listeners.push(listener), () => listeners.splice(0)) });
	for (let index = 0; index < 50; index++) listeners.forEach((listener) => listener({ type: "tool_execution_start", toolName: "bash", args: { command: `echo ${index}` } }));
	registry.update("r1", { task: "t2" });
	assert.equal(repaints, 0);
	t.mock.timers.tick(1000);
	assert.equal(repaints, 1);
	assert.match(widget.render(200)[1], /bash: echo 49/);
	view.refresh();
	assert.equal(repaints, 1);
	assert.equal(widgets.length, count);
	registry.update("r1", { state: "done" });
	assert.equal(widgets.at(-1), undefined);
	view.release();
});

test("a team's run dir missing does not stop the registry from updating its runs", () => {
	const registry = new Registry(path.join(os.tmpdir(), "no-such-team-dir", MEMBERS_FILE));
	registry.start(run({ id: "m1", name: "builder", owner: "t" }));
	registry.update("m1", { state: "done" });
	assert.equal(registry.get("m1")?.state, "done");
});

test("forks whose sources start each other still show", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run({ id: "a", name: "fork-a", from: "fork-b", startedAt: 20_000 }));
	registry.start(run({ id: "b", name: "fork-b", from: "fork-a", startedAt: 20_000 }));
	assert.deepEqual(view.lines(125_000)?.slice(1).map((line) => line.match(/fork-[ab]/)?.[0]), ["fork-a", "fork-b"]);
});

test("a row two levels down keeps a rail under its non-last parent", () => {
	const dir = tempDir("team");
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run({ id: "t", name: "lead-team", role: "team", files: dir, startedAt: 5_000 }));
	const member = (patch: Partial<Run>) => run({ owner: "t", startedAt: 35_000, ...patch });
	fs.writeFileSync(path.join(dir, MEMBERS_FILE), JSON.stringify([member({ id: "s1", name: "stub-1" }), member({ id: "s2", name: "stub-2" }), member({ id: "k", name: "kid", from: "stub-1" })]));
	assert.ok(view.lines(65_000)?.[3].startsWith("  \u2502 \u2514 "));
});

test("a blocked fork row shows a warning glyph, not the failure cross", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	registry.start(run({ id: "s", name: "stuck", state: "blocked", stub: true, unread: "r", lastRequestAt: 60_000 }));
	registry.start(run({ id: "k", name: "kid", from: "stuck", startedAt: 20_000 }));
	assert.ok(view.lines(65_000)?.some((line) => line.startsWith("! stuck")));
});

test("the fork list collapses to one summary line on its shortcut and expands on the next press", () => {
	const registry = new Registry();
	const view = new LiveView(registry);
	const shortcuts = new Map<string, { handler: () => void }>();
	registerLiveView({ on: () => undefined, registerShortcut: (key: string, options: any) => shortcuts.set(key, options) } as any, view);
	registry.start(run({ id: "w1", name: "w1", role: "writer" }));
	for (const id of ["r1", "r2"]) registry.start(run({ id, name: id }));
	registry.start(run({ id: "a1", name: "a1", agent: "reasoner" }));
	registry.start(run({ id: "d1", name: "d1", state: "done", unread: "r" }));
	const full = view.lines(62_000) ?? [];
	assert.equal(full.length, 6);
	shortcuts.get("ctrl+shift+b")?.handler();
	assert.deepEqual(view.lines(62_000), ["4 forks running: 1 writer, 2 readers, 1 reasoner \u00b7 1 done \u00b7 ctrl+shift+b expands"]);
	shortcuts.get("ctrl+shift+b")?.handler();
	assert.deepEqual(view.lines(62_000), full);
	shortcuts.get("ctrl+shift+b")?.handler();
	for (const id of ["w1", "r1", "r2", "a1"]) registry.update(id, { state: "done" });
	assert.deepEqual(view.lines(62_000), ["1 done \u00b7 ctrl+shift+b expands"]);
});

describe("check-in note", () => {
	const MINUTE = 60_000;
	let handlers: Record<string, (event: any, ctx: any) => any>;
	let registry: Registry;
	let background: Background;
	let listeners: ((record: any) => void)[];
	const emit = (record: object) => listeners.forEach((listener) => listener(record));
	const call = (command: string) => emit({ type: "tool_execution_start", toolName: "bash", args: { command } });
	const turn = (count = 1) => { for (let i = 0; i < count; i++) emit({ type: "message_end", message: { role: "assistant", content: [] } }); };
	const register = (forks?: object) => registerBackgroundHooks({ on: (event: string, handler: any) => (handlers[event] = handler), getSettings: () => ({ llmPrompts: { forks } }) } as any, background, registry);
	const notes = () => handlers.tool_result({ content: [{ type: "text", text: "out" }] }, { isIdle: () => true })?.content.slice(1).map((block: { text: string }) => block.text);
	beforeEach(() => {
		mock.timers.enable({ apis: ["Date"], now: 100 * MINUTE });
		handlers = {};
		listeners = [];
		registry = new Registry();
		background = new Background({ sendMessage: () => undefined, appendEntry: () => undefined } as any, registry);
		background.view = new LiveView(registry);
		registry.start(run({ id: "a", name: "a", startedAt: 100 * MINUTE }));
		registry.start(run({ id: "b", name: "b", state: "done" }));
		register();
		background.attach("a", { steer: async () => undefined, watch: (listener) => (listeners.push(listener), () => undefined) });
		turn();
		call("git diff --stat");
	});
	afterEach(() => mock.timers.reset());

	test("a fork past the 15-minute default is named with its turns and last call on a tool result, once per interval", () => {
		mock.timers.setTime(110 * MINUTE);
		assert.equal(notes(), undefined);
		mock.timers.setTime(115 * MINUTE);
		assert.deepEqual(notes(), ["[fork a] still running after 15m, 1 turn, last call bash: git diff --stat. Check on it with fork_steer, or stop it with fork_cancel."]);
		assert.equal(notes(), undefined);
		mock.timers.setTime(130 * MINUTE);
		assert.match(notes()?.[0], /after 30m/);
	});

	test("a fork is named each time its turns pass a multiple of the 25-turn default, before the time interval", () => {
		mock.timers.setTime(102 * MINUTE);
		turn(23);
		assert.equal(notes(), undefined);
		turn();
		assert.deepEqual(notes(), ["[fork a] past 25 turns after 2m, last call bash: git diff --stat. Steer it with a turn budget through fork_steer, or split the task."]);
		turn(10);
		assert.equal(notes(), undefined);
		turn(15);
		assert.match(notes()?.[0], /past 50 turns/);
	});

	test("a queued fork is not noted while it waits for a slot", () => {
		registry.update("a", { queued: { message: "m", resume: false } });
		mock.timers.setTime(120 * MINUTE);
		assert.equal(notes(), undefined);
	});

	test("a fork is not noted while an llm-prompts watch call runs, and is again once it ends", () => {
		emit({ type: "tool_execution_start", toolCallId: "w1", toolName: "bash", args: { command: "timeout 540 llm-prompts watch gh-pr fayers-ai/prompts#1 --until merged" } });
		call("git status");
		mock.timers.setTime(120 * MINUTE);
		assert.equal(notes(), undefined);
		emit({ type: "tool_execution_end", toolCallId: "w1", toolName: "bash" });
		assert.match(notes()?.[0], /after 20m, 1 turn, last call bash: git status/);
	});

	test("the llmPrompts.forks checkInMinutes and checkInTurns settings set the interval and turn limit, and 0 turns each off", () => {
		register({ checkInMinutes: 2, checkInTurns: 0 });
		turn(30);
		mock.timers.setTime(103 * MINUTE);
		assert.match(notes()?.[0], /still running after 3m/);
		register({ checkInMinutes: 0, checkInTurns: 5 });
		mock.timers.setTime(200 * MINUTE);
		assert.match(notes()?.[0], /past 30 turns/);
	});
});
