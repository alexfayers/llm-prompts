import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { afterEach, beforeEach, describe, mock, test } from "node:test";
import { initTheme } from "@earendil-works/pi-coding-agent";
import { tempDir, useEnv } from "./helpers.ts";
import { openAsks } from "../../src/llm_prompts/prompts/pi/extensions/pending-asks.ts";
import { afkOn, Background, RECENT_RUNS_KEPT, registerBackgroundHooks, renderResults, Slots, TEAM_LIMIT_ERROR } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";
import { LiveView } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/live-view.ts";
import { AUTO_RESUME_LIMIT, canResume, Registry, type Run } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/registry.ts";

const run = (id: string, patch: Partial<Run> = {}): Run => ({ id, name: id, role: "reader", state: "running", task: "t", startedAt: 1, ...patch });
const done = (code = "done") => ({ state: "done" as const, outcome: code, ref: "rc" });

useEnv({ PI_CONTEXT_RUN_ID: undefined, PI_CONTEXT_ROLE: undefined });
let sent: [{ customType: string; content: string }, Record<string, unknown>][];
let appended: { type: string; customType: string; data: any }[];
let registry: Registry;
let background: Background;
const ctx = (idle = true) => ({ isIdle: () => idle }) as any;
const finishHeld = (...args: Parameters<Background["finish"]>) => {
	void background.hold();
	background.finish(...args);
};
beforeEach(() => {
	sent = [];
	appended = [];
	registry = new Registry();
	background = new Background({ sendMessage: (message: any, options: any) => sent.push([message, options]), appendEntry: (customType: string, data: any) => appended.push({ type: "custom", customType, data }) } as any, registry);
	registry.start(run("a"));
	registry.start(run("b"));
});

describe("Background", () => {
	test("a digest message carries the forks and footer its collapsed view shows, next to the full text", () => {
		background.finish(ctx(), "a", done(), "OUTCOME done ref:rc\nbody");
		assert.equal(sent[0][0].content, "[fork a done] body ref rc\n1 fork still running.");
		assert.deepEqual((sent[0][0] as any).details, { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }], footer: "1 running" });
	});

	test("the digest footer counts queued forks apart from running ones", () => {
		registry.start(run("c", { queued: { message: "m", resume: false } }));
		background.capacity = { limit: () => 2 };
		background.finish(ctx(), "a", done(), "OUTCOME done ref:rc");
		assert.equal(sent[0][0].content, "[fork a done] ref rc\n1 fork still running, 1 queued. [slots: 1 free]");
		assert.equal((sent[0][0] as any).details.footer, "1 running \u00b7 1 queued");
	});

	test("the asks of a finished run are left in its digest line and not pinned, as they are for main", () => {
		background.finish(ctx(), "a", { state: "blocked", outcome: "blocked-on-user", ref: "rc" }, "OUTCOME blocked-on-user ref:rc\nASK: A or B?\nASK: keep it?");
		assert.deepEqual(openAsks(appended), []);
		assert.equal(sent[0][0].content, "[fork a blocked-on-user] ASK: A or B?\nASK: keep it? ref rc\n1 fork still running.");
	});

	test("each finished run wakes an idle main at once, while another run is still live", () => {
		background.finish(ctx(), "a", done(), "OUTCOME done ref:rc");
		assert.deepEqual(sent, [[{ customType: "pi-context-results", content: "[fork a done] ref rc\n1 fork still running.", display: true, details: { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }], footer: "1 running" } }, { deliverAs: "steer", triggerTurn: true }]]);
		background.finish(ctx(), "b", done(), "OUTCOME done ref:rc\nASK: keep it?");
		assert.equal(sent[1][0].content, "[fork b done] ASK: keep it? ref rc\n0 forks still running.");
		assert.equal(background.digestMessage()?.content, undefined);
	});

	test("a run that finishes while main is busy or compacting starts no turn and waits in the digest", () => {
		background.finish(ctx(false), "a", done(), "OUTCOME done ref:rc");
		assert.deepEqual(sent, []);
		assert.equal(background.digestMessage()?.content, "[fork a done] ref rc\n1 fork still running.");
	});

	test("a run that needs main wakes it at once and the digest keeps what it asks", () => {
		background.finish(ctx(), "a", { state: "blocked", outcome: "blocked-on-user", ref: "rc" }, "OUTCOME blocked-on-user ref:rc\nASK: A or B?");
		assert.equal(sent.length, 1);
		assert.equal(sent[0][0].content, "[fork a blocked-on-user] ASK: A or B? ref rc\n1 fork still running.");
	});

	test("a digest not yet sent is handed over once", () => {
		finishHeld(ctx(), "a", done(), "OUTCOME done ref:rc", "[merge: landed abc]");
		assert.equal(background.digestMessage()?.content, "[fork a done] [merge: landed abc] ref rc\n1 fork still running.");
		assert.equal(background.digestMessage()?.content, undefined);
	});

	test("with a capacity, the digest names the free fork slots", () => {
		background.capacity = { limit: () => 4 };
		finishHeld(ctx(), "a", done(), "OUTCOME done ref:rc");
		assert.equal(background.digestMessage()?.content, "[fork a done] ref rc\n1 fork still running. [slots: 3 free]");
		background.capacity = { limit: () => 1 };
		finishHeld(ctx(), "b", done(), "OUTCOME done ref:rc");
		assert.equal(background.digestMessage()?.content, "[fork b done] ref rc\n0 forks still running. [slots: 1 free]");
	});

	test("while AFK is on, the slots note tells main to staff open work, or at the work cap to free asks that wait on CI", () => {
		const note = (name: string, capacity: typeof background.capacity) => ((background.capacity = capacity), registry.get(name) ?? registry.start(run(name)), finishHeld(ctx(), name, done(), "OUTCOME done ref:rc"), background.digestMessage()?.content);
		assert.equal(note("a", { limit: () => 4, afk: () => true }), "[fork a done] ref rc\n1 fork still running. [slots: 3 free: staff open work per the afk skill]");
		assert.equal(note("b", { limit: () => 0, afk: () => true }), "[fork b done] ref rc\n0 forks still running. [slots: 0 free]");
		const full = "[slots: 4 free, work full: `work wait` with on pr each ask whose fork finished and whose PR only waits on CI, review or merge]";
		assert.equal(note("c", { limit: () => 4, afk: () => true, workFull: () => true }), `[fork c done] ref rc\n0 forks still running. ${full}`);
	});

	test("AFK is on from a read of the afk skill until the user says they are back", () => {
		const read = (p: string) => ({ type: "message", message: { role: "assistant", content: [{ type: "toolCall", id: p, name: "read", arguments: { path: p } }] } });
		const user = (text: string) => ({ type: "message", message: { role: "user", content: [{ type: "text", text }] } });
		assert.equal(afkOn([read("/a/skills/lead/SKILL.md")] as any), false);
		assert.equal(afkOn([user("going afk"), read("/a/skills/afk/SKILL.md")] as any), true);
		assert.equal(afkOn([read("/a/skills/afk/SKILL.md"), user("I'm back")] as any), false);
		assert.equal(afkOn([read("/a/skills/afk/SKILL.md"), user("back"), read("/a/skills/afk/SKILL.md")] as any), true);
		assert.equal(afkOn([read("/a/skills/afk/SKILL.md"), user("back in 5, keep going")] as any), true);
		assert.equal(afkOn([user('<skill name="afk" location="/a/skills/afk/SKILL.md">\nx\n</skill>')] as any), true);
	});

	test("with a work note, the digest footer ends with it", () => {
		background.capacity = { limit: () => 4, workNote: () => "[work: 1/3 | queued: c]" };
		finishHeld(ctx(), "a", done(), "OUTCOME done ref:rc");
		assert.equal(background.digestMessage()?.content, "[fork a done] ref rc\n1 fork still running. [slots: 3 free] [work: 1/3 | queued: c]");
	});

	test("cancel aborts the run, and a later finish of it is ignored", () => {
		const signal = background.track("a");
		assert.equal(background.cancel("a")?.state, "cancelled");
		assert.equal(signal.aborted, true);
		background.finish(ctx(), "a", done(), "OUTCOME done ref:rc");
		assert.equal(registry.all().find((r) => r.id === "a")?.state, "cancelled");
		assert.equal(background.digestMessage()?.content, undefined);
		assert.equal(background.cancel("nope"), undefined);
	});

	test("steers before the child is attached are held and passed on in order when it is", async () => {
		assert.equal(await background.steer("a", "one"), "held the message for fork a until it starts.");
		await background.steer("a", "two");
		const steered: string[] = [];
		background.attach("a", { steer: async (text) => void steered.push(text), watch: () => () => undefined });
		assert.deepEqual(steered, ["one", "two"]);
	});

	test("held steers stay in the run while the child holds its first prompt, and clear once it takes it", async () => {
		await background.steer("a", "one");
		let take!: () => void;
		const child = { holding: true, taken: new Promise<void>((resolve) => (take = resolve)), steer: async () => undefined, watch: () => () => undefined };
		background.attach("a", child);
		assert.equal(await background.steer("a", "two"), "held the message for fork a until it starts.");
		await Promise.resolve();
		assert.deepEqual(registry.get("a")?.held, ["one", "two"]);
		child.holding = false;
		take();
		await child.taken;
		await Promise.resolve();
		assert.equal(registry.get("a")?.held, undefined);
	});

	test("held steers are kept in the run, so the session after a reload passes them on", async () => {
		await background.steer("a", "one");
		assert.deepEqual(registry.get("a")?.held, ["one"]);
		const steered: string[] = [];
		new Background({ sendMessage: () => undefined, appendEntry: () => undefined }, registry).attach("a", { steer: async (text) => void steered.push(text), watch: () => () => undefined });
		assert.deepEqual(steered, ["one"]);
	});

	test("the first reply of a child clears its run's automatic resume count", () => {
		registry.update("a", { autoResumes: 2 });
		let listener: ((record: any) => void) | undefined;
		background.attach("a", { steer: async () => undefined, watch: (watcher) => ((listener = watcher), () => (listener = undefined)) });
		listener!({ type: "message_end", message: { role: "user" } });
		assert.equal(registry.get("a")?.autoResumes, 2);
		for (const stopReason of ["error", "aborted"]) listener!({ type: "message_end", message: { role: "assistant", stopReason } });
		assert.equal(registry.get("a")?.autoResumes, 2);
		listener!({ type: "message_end", message: { role: "assistant" } });
		assert.equal(registry.get("a")?.autoResumes, undefined);
		assert.equal(listener, undefined);
	});

	test("finish and cancel name the held steers that the run did not take", async () => {
		await background.steer("a", "one");
		await background.steer("a", "two");
		background.finish(ctx(), "a", { state: "failed" }, "boom");
		assert.match(sent[0][0].content, /\[held steers not delivered: "one", "two"\]/);
		background.attach("b", { steer: async () => undefined, holding: true, dropped: ["three"], watch: () => () => undefined });
		assert.equal(background.cancel("b")?.dropped, '[held steers not delivered: "three"]');
	});

	test("hold ends when a run finishes and sends no wake of its own", async () => {
		const hold = background.hold();
		background.finish(ctx(), "a", done(), "OUTCOME done ref:rc");
		await hold;
		assert.deepEqual(sent, []);
		assert.equal(background.digestMessage()?.content, "[fork a done] ref rc\n1 fork still running.");
		assert.equal((background as any).holding, false);
	});

	test("hold also ends when a run needs main, and when the live runs are cancelled", async () => {
		const failing = background.hold();
		background.finish(ctx(), "a", { state: "failed", outcome: "failed", ref: "rc" }, "OUTCOME failed ref:rc");
		await failing;
		const cancelled = background.hold();
		background.cancel("b");
		await cancelled;
	});

	test("hold waits past a stub that ended done for the child it starts", async () => {
		background.cancel("a");
		background.cancel("b");
		registry.start(run("stub", { stub: true }));
		let held = true;
		const hold = background.hold().then(() => (held = false));
		background.finish(ctx(), "stub", { state: "done" }, "");
		registry.start(run("child"));
		await new Promise((resolve) => setImmediate(resolve));
		assert.equal(held, true);
		background.finish(ctx(), "child", done(), "OUTCOME done ref:rc");
		await hold;
		assert.equal(background.digestMessage()?.content, "[fork child done] ref rc\n0 forks still running.");
	});

	test("hold ends after its maximum time even while a run is live", async () => {
		await background.hold(10);
		assert.equal(registry.live().length, 2);
		assert.equal((background as any).holding, false);
	});

	test("shutdown stops every live background run and marks it lost", () => {
		const signal = background.track("a");
		background.shutdown();
		assert.equal(signal.aborted, true);
		assert.deepEqual(registry.all().map((r) => r.state), ["lost", "lost"]);
	});
});

describe("hooks", () => {
	let handlers: Record<string, (event: any, ctx: any) => any>;
	let appended: [string, any][];
	const boot = () => {
		handlers = {};
		const pi = { on: (event: string, handler: any) => (handlers[event] = handler), sendMessage: (message: any, options: any) => sent.push([message, options]), appendEntry: (type: string, data: any) => appended.push([type, data]) };
		background = new Background(pi as any, registry);
		registerBackgroundHooks(pi as any, background, registry);
	};
	beforeEach(() => {
		appended = [];
		boot();
	});
	const session = (...data: Run[]) => ({ ...ctx(), hasUI: true, sessionManager: { getEntries: () => data.map((run) => ({ type: "custom", customType: "pi-context-run", data: run })) } });

	test("the next run starts with the digest of results that did not wake main, once", () => {
		finishHeld(ctx(), "a", done(), "OUTCOME done ref:rc");
		assert.deepEqual(handlers.before_agent_start({}, ctx()), { message: { customType: "pi-context-results", content: "[fork a done] ref rc\n1 fork still running.", display: true, details: { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }], footer: "1 running" } } });
		assert.equal(handlers.before_agent_start({}, ctx()), undefined);
	});

	test("runs that finish during one turn of a busy main reach it in one message at the turn's end, with the live fork count", () => {
		background.finish(ctx(false), "a", done(), "OUTCOME done ref:rc");
		background.finish(ctx(false), "b", done(), "OUTCOME done ref:rc");
		handlers.turn_end({ message: { role: "assistant", stopReason: "toolUse" } }, ctx(false));
		assert.deepEqual(sent, [[{ customType: "pi-context-results", content: "[fork a done] ref rc\n[fork b done] ref rc\n0 forks still running.", display: true, details: { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }, { name: "b", outcome: "done", state: "done", ref: "rc" }], footer: "0 running" } }, { deliverAs: "steer", triggerTurn: true }]]);
		handlers.turn_end({ message: { role: "assistant", stopReason: "toolUse" } }, ctx(false));
		assert.equal(sent.length, 1);
	});

	test("a result of a turn that ends aborted is not queued to steer, so the next run gets it once", () => {
		const main = { ...ctx(false), hasUI: true, sessionManager: { getBranch: () => [] } };
		background.finish(main, "a", done(), "OUTCOME done ref:rc");
		handlers.turn_end({ message: { role: "assistant", stopReason: "aborted" } }, main);
		handlers.agent_end({ messages: [{ role: "assistant", stopReason: "aborted" }] }, main);
		handlers.agent_settled({ aborted: true }, main);
		assert.deepEqual(sent, []);
		assert.equal(handlers.before_agent_start({}, ctx())?.message.content, "[fork a done] ref rc\n1 fork still running.");
	});

	test("a run that finishes after main's last turn ended, before it settles, wakes main once when it settles", () => {
		const main = { ...ctx(false), hasUI: true, sessionManager: { getBranch: () => [] } };
		handlers.turn_end({ message: { role: "assistant", stopReason: "stop" } }, main);
		background.finish(main, "a", done(), "OUTCOME done ref:rc");
		handlers.agent_end({ messages: [{ role: "assistant", stopReason: "stop" }] }, main);
		handlers.agent_settled({ aborted: false }, main);
		assert.deepEqual(sent, [[{ customType: "pi-context-results", content: "[fork a done] ref rc\n1 fork still running.", display: true, details: { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }], footer: "1 running" } }, { deliverAs: "steer", triggerTurn: true }]]);
		handlers.agent_settled({ aborted: false }, main);
		assert.equal(sent.length, 1);
	});

	test("a run that finishes after main's last turn ended in an error does not wake main when it settles", () => {
		const main = { ...ctx(false), hasUI: true, sessionManager: { getBranch: () => [] } };
		handlers.turn_end({ message: { role: "assistant", stopReason: "error" } }, main);
		background.finish(main, "a", done(), "OUTCOME done ref:rc");
		handlers.agent_end({ messages: [{ role: "assistant", stopReason: "error" }] }, main);
		handlers.agent_settled({ aborted: false }, main);
		assert.deepEqual(sent, []);
	});

	test("a session appends the digest when it settles and continues with it", async () => {
		finishHeld(ctx(), "a", done(), "OUTCOME done ref:rc");
		const settled = await handlers.agent_before_settle({ entries: [] }, { ...ctx(), hasUI: true });
		assert.deepEqual(settled, { entries: [{ type: "custom_message", customType: "pi-context-results", content: "[fork a done] ref rc\n1 fork still running.", display: true, details: { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }], footer: "1 running" } }], continue: true });
		assert.equal(await handlers.agent_before_settle({ entries: [] }, { ...ctx(), hasUI: true }), undefined);
	});

	test("a session without a UI waits for a live run to finish when it settles, then continues with its digest", async () => {
		const settling = handlers.agent_before_settle({ entries: [] }, { ...ctx(), hasUI: false });
		background.finish(ctx(), "a", done(), "OUTCOME done ref:rc");
		const settled = await settling;
		assert.equal(settled.continue, true);
		assert.equal(settled.entries[0].content, "[fork a done] ref rc\n1 fork still running.");
		assert.deepEqual(sent, []);
	});

	describe("in a team", () => {
		useEnv({ PI_CONTEXT_ROLE: "team", PI_CONTEXT_RUN_ID: "team1" });

		test("a session with a UI waits for a live member to finish when it settles", async () => {
			const settling = handlers.agent_before_settle({ entries: [] }, { ...ctx(), hasUI: true });
			background.finish(ctx(), "a", done(), "OUTCOME done ref:rc");
			assert.equal((await settling).entries[0].content, "[fork a done] ref rc\n1 fork still running.");
		});

		test("a shutdown stops every member, waits for each to end and releases the wait, so a cancelled team leaves none running", async () => {
			const signal = background.track("a");
			let ended = false;
			background.follow("a", new Promise<void>((resolve) => signal.addEventListener("abort", () => setTimeout(() => ((ended = true), resolve()), 20))));
			const settling = handlers.agent_before_settle({ entries: [] }, { ...ctx(), hasUI: true });
			await handlers.session_shutdown({ reason: "quit" }, ctx());
			assert.equal(ended, true);
			await settling;
			assert.equal(registry.get("a")?.state, "lost");
		});

		test("a team restores only the runs it started", () => {
			handlers.session_start({ reason: "startup" }, session(run("m1", { owner: "team1", state: "done", unread: "u" }), run("main-run", { state: "done", unread: "u" }), run("m2", { owner: "other", state: "done", unread: "u" })));
			assert.deepEqual(registry.all().map((each) => each.id).filter((id) => ["m1", "main-run", "m2"].includes(id)), ["m1"]);
		});
	});

	test("a run's every change is saved as an entry", () => {
		handlers.session_start({ reason: "startup" }, session());
		registry.start(run("a"));
		registry.update("a", { state: "landing" });
		assert.deepEqual(appended.map(([type, data]) => [type, data.id, data.state]), [["pi-context-run", "a", "running"], ["pi-context-run", "a", "landing"]]);
	});

	test("a new session restores only runs that are unread or can be continued", () => {
		const files = tempDir("bound");
		fs.writeFileSync(path.join(files, "seed.jsonl"), "");
		handlers.session_start({ reason: "startup" }, session(
			run("old", { state: "done" }),
			run("unread", { state: "done", unread: "u" }),
			run("asked", { state: "done" }),
			run("warm", { state: "done", files, lastRequestAt: Date.now() }),
		));
		fs.rmSync(files, { recursive: true });
		assert.deepEqual(registry.all().map((r) => r.id), ["unread", "warm"]);
	});

	test("a new session keeps only the newest finished runs, and archives older ones to continue", () => {
		const files = tempDir("bound");
		fs.writeFileSync(path.join(files, "seed.jsonl"), "");
		const newer = Array.from({ length: RECENT_RUNS_KEPT }, (_, index) => run(`n${index}`, { state: "done", files }));
		handlers.session_start({ reason: "startup" }, session(run("old", { state: "done", files }), ...newer));
		fs.rmSync(files, { recursive: true });
		assert.equal(registry.get("old"), undefined);
		assert.equal(registry.all().length, RECENT_RUNS_KEPT);
		registry.unarchive("old");
		assert.equal(registry.get("old")?.state, "done");
	});

	test("a session whose pi is stale stops saving and does not break the registry", () => {
		const pi = { on: (event: string, handler: any) => (handlers[event] = handler), appendEntry: () => { throw new Error("stale"); } };
		registerBackgroundHooks(pi as any, background, registry);
		handlers.session_start({ reason: "startup" }, session());
		registry.start(run("c"));
		assert.doesNotThrow(() => registry.update("c", { state: "done" }));
	});

	test("a new session rebuilds the runs and tells main once about those that were still live", () => {
		handlers.session_start({ reason: "startup" }, session(run("x"), run("y", { state: "done", unread: "u" }), run("x", { state: "landing" })));
		assert.deepEqual(registry.all().map((r) => [r.id, r.state]), [["y", "done"]]);
		assert.deepEqual(appended.map(([, data]) => [data.id, data.state]), [["x", "lost"]]);
		assert.deepEqual(sent.map(([message, options]) => [message.content, options]), [["[fork x lost] its session ended before it finished. Task: t", { deliverAs: "nextTurn" }]]);
	});

	describe("check-in note", () => {
		const MINUTE = 60_000;
		let listeners: ((record: any) => void)[];
		const emit = (record: object) => listeners.forEach((listener) => listener(record));
		const call = (command: string) => emit({ type: "tool_execution_start", toolName: "bash", args: { command } });
		const notes = () => handlers.tool_result({ content: [{ type: "text", text: "out" }] }, ctx())?.content.slice(1).map((block: { text: string }) => block.text);
		beforeEach(() => {
			mock.timers.enable({ apis: ["Date"], now: 100 * MINUTE });
			listeners = [];
			background.view = new LiveView(registry);
			registry.update("a", { startedAt: 100 * MINUTE });
			registry.update("b", { state: "done" });
			background.attach("a", { steer: async () => undefined, watch: (listener) => (listeners.push(listener), () => undefined) });
			emit({ type: "message_end", message: { role: "assistant", content: [] } });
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

		test("the llmPrompts.forks.checkInMinutes setting sets the interval", () => {
			const pi = { on: (event: string, handler: any) => (handlers[event] = handler), getSettings: () => ({ llmPrompts: { forks: { checkInMinutes: 2 } } }) };
			registerBackgroundHooks(pi as any, background, registry);
			mock.timers.setTime(103 * MINUTE);
			assert.match(notes()?.[0], /after 3m/);
		});
	});

	test("a result stays unread until a turn that delivered it settles, so an aborted or failed turn loses none", () => {
		const main = { ...ctx(), hasUI: false, sessionManager: { getBranch: () => [] } };
		finishHeld(main, "a", done(), "OUTCOME done ref:rc");
		const settle = (aborted: boolean, ...messages: unknown[]) => {
			assert.equal(background.digestMessage()?.content, `${registry.get("a")?.unread}\n1 fork still running.`);
			handlers.agent_end({ messages }, main);
			handlers.agent_settled({ aborted }, main);
		};
		settle(true);
		settle(false, { role: "assistant", stopReason: "error" });
		assert.equal(registry.get("a")?.unread, "[fork a done] ref rc");
		settle(false, { role: "assistant", stopReason: "stop" });
		assert.equal(registry.get("a")?.unread, undefined);
	});

	test("a result that arrived while main was busy reaches the session that restarts after a quit", () => {
		handlers.session_start({ reason: "startup" }, session());
		registry.start(run("late"));
		background.finish(ctx(false), "late", done(), "OUTCOME done ref:rc");
		handlers.session_shutdown({ reason: "quit" }, ctx());
		registry = new Registry();
		boot();
		handlers.session_start({ reason: "resume" }, session(...appended.map(([, data]) => data)));
		assert.match(handlers.before_agent_start({}, ctx())?.message.content ?? "", /^\[fork late done\] ref rc\n0 forks still running\.$/);
		assert.equal(handlers.before_agent_start({}, ctx()), undefined);
	});

	test("a run a reload cut off is reported as lost to the reload, with its kept worktree", () => {
		handlers.session_start({ reason: "startup" }, session());
		registry.start(run("w", { worktree: "/wt/w" }));
		handlers.session_shutdown({ reason: "reload" }, ctx());
		assert.deepEqual(appended.slice(1).map(([, data]) => [data.id, data.state, data.endedBy]), [["w", undefined, "reload"]]);
		sent = [];
		handlers.session_start({ reason: "reload" }, session(...appended.map(([, data]) => data)));
		assert.deepEqual(sent.map(([message]) => message.content), ["[fork w lost] a /reload ended it before it finished. Its worktree /wt/w is kept. Task: t"]);
	});

	for (const [ended, reason] of [["reload", "reload"], ["quit", "startup"], ["quit", "resume"], [undefined, "startup"]] as const)
		test(`a run that can resume is not reported as lost when ${ended ?? "a crash"} ends its session and ${reason} starts the next`, () => {
			const files = tempDir("resume");
			fs.writeFileSync(path.join(files, "seed.jsonl"), "");
			handlers.session_start({ reason: "startup" }, session());
			registry.start(run("w", { files }));
			appended = [];
			if (ended) handlers.session_shutdown({ reason: ended }, ctx());
			else registry.update("w", {});
			sent = [];
			handlers.session_start({ reason }, session(...appended.map(([, data]) => data)));
			assert.deepEqual(sent, []);
		});

	test("a run that can resume is reported as lost after a new or forked session, or past the automatic resume limit", () => {
		const files = tempDir("resume");
		fs.writeFileSync(path.join(files, "seed.jsonl"), "");
		const lost = run("w", { files, endedBy: "reload" });
		for (const reason of ["new", "fork"]) {
			sent = [];
			handlers.session_start({ reason }, session(lost));
			assert.equal(sent.length, 1);
		}
		sent = [];
		handlers.session_start({ reason: "reload" }, session({ ...lost, autoResumes: AUTO_RESUME_LIMIT }));
		assert.deepEqual(sent.map(([message]) => message.content), [`[fork w lost] a /reload ended it before it finished. It stopped resuming by itself after ${AUTO_RESUME_LIMIT} tries without a reply. fork_resume w continues it. Task: t`]);
	});

	test("a steer held while the child holds its first prompt reaches the child of the next session", async () => {
		const files = tempDir("resume");
		fs.writeFileSync(path.join(files, "seed.jsonl"), "");
		handlers.session_start({ reason: "startup" }, session());
		registry.start(run("w", { files }));
		background.attach("w", { holding: true, steer: async () => undefined, watch: () => () => undefined });
		await background.steer("w", "one");
		await handlers.session_shutdown({ reason: "reload" }, ctx());
		const saved = appended.map(([, data]) => data);
		boot();
		handlers.session_start({ reason: "reload" }, session(...saved));
		registry.update("w", { state: "running" });
		const steered: string[] = [];
		background.attach("w", { steer: async (text) => void steered.push(text), watch: () => () => undefined });
		assert.deepEqual(steered, ["one"]);
	});

	test("a run another live pi process still runs is noted as running there, not saved or restored as lost", () => {
		const files = tempDir("resume");
		fs.writeFileSync(path.join(files, "seed.jsonl"), "");
		handlers.session_start({ reason: "startup" }, session(run("w", { files, pid: process.ppid })));
		assert.deepEqual(sent.map(([message]) => message.content), [`fork w is running in pid ${process.ppid}.`]);
		assert.deepEqual(appended, []);
		assert.deepEqual(registry.takeRestored(), []);
		assert.equal(canResume({ ...registry.get("w")!, state: "lost" }), false);
	});

	test("finishing a run clears its automatic resume count", () => {
		registry.start(run("w", { autoResumes: 2 }));
		background.finish(ctx(), "w", done(), "OUTCOME done ref:rc");
		assert.equal(registry.get("w")?.autoResumes, undefined);
	});

	test("shutdown marks the live runs lost without saving that, so the next session reports them", () => {
		handlers.session_start({ reason: "startup" }, session());
		registry.start(run("a"));
		registry.start(run("b"));
		appended = [];
		handlers.session_shutdown({ reason: "quit" }, ctx());
		assert.deepEqual(registry.all().map((r) => r.state), ["lost", "lost"]);
		assert.deepEqual(appended.map(([, data]) => [data.state, data.endedBy]), [[undefined, "quit"], [undefined, "quit"]]);
		appended = [];
		registry.start(run("late"));
		assert.deepEqual(appended, []);
	});
});

describe("renderResults", () => {
	initTheme();
	const theme = { fg: (_color: string, text: string) => text, bg: (_color: string, text: string) => text } as any;
	const options = (expanded: boolean) => ({ expanded, outputPad: 0, keyHint: (_key: string, text: string) => `ctrl+o ${text}`, keyText: () => "ctrl+o" }) as any;
	const message = (details?: unknown) => ({ role: "custom", customType: "pi-context-results", content: "[fork a done] long body ref rc\n1 fork still running.", display: true, details, timestamp: 1 }) as any;
	const details = { forks: [{ name: "a", outcome: "done", state: "done", ref: "rc" }], footer: "1 running" };
	const shown = (msg: any, expanded: boolean) => renderResults(msg, options(expanded), theme)?.render(60).map((line) => line.trimEnd());

	test("collapsed, a digest of done forks is one row with the footer and the expand hint", () => {
		assert.deepEqual(shown(message(details), false), ["a done \u00b7 1 running \u00b7 ctrl+o to expand"]);
	});

	test("a click opens a collapsed digest to its full text, and a second click closes it", () => {
		const msg = message(details);
		const click = () => renderResults(msg, options(false), theme)!.handleMouse!({ type: "click", button: "left", x: 0, y: 0, width: 40, height: 3 } as any);
		assert.deepEqual(click(), { handled: true });
		const opened = shown(msg, false)!;
		assert.ok(opened.some((line) => line.includes("[pi-context-results]")) && opened.some((line) => line.includes("long body")));
		click();
		assert.deepEqual(shown(msg, false), ["a done \u00b7 1 running \u00b7 ctrl+o to expand"]);
	});

	test("expanded, or without details, a digest falls back to pi's full-text view", () => {
		assert.equal(shown(message(details), true), undefined);
		assert.equal(shown(message(), false), undefined);
	});
});

describe("Slots", () => {
	let dir: string;
	useEnv(() => ({ PI_CONTEXT_SLOTS_DIR: (dir = tempDir("slots")) }));
	afterEach(() => fs.rmSync(dir, { recursive: true }));

	test("a team member's fork takes a slot from the root session's limit, and the root's queued fork starts when it ends", async () => {
		const root = new Slots(() => 2);
		const team = new Slots(() => 2);
		let endTeam!: () => void;
		let endMember!: () => void;
		const teamRun = root.run(() => new Promise<void>((resolve) => (endTeam = resolve)));
		const memberRun = team.run(() => new Promise<void>((resolve) => (endMember = resolve)));
		assert.equal(root.full(), true);
		const queued = root.run(async () => "started");
		endMember();
		await memberRun;
		assert.equal(await queued, "started");
		endTeam();
		await teamRun;
	});

	test("a team member takes its own slot, and waits while the tree is at the limit", async () => {
		const root = new Slots(() => 2);
		const member = new Slots(() => 2);
		const ends: (() => void)[] = [];
		const team = root.run(() => new Promise<void>((resolve) => ends.push(resolve)), undefined, true);
		const reader = root.run(() => new Promise<void>((resolve) => ends.push(resolve)));
		assert.equal(member.live, 2);
		assert.equal(member.full(), true);
		let started = false;
		const memberRun = member.run(async () => void (started = true));
		await new Promise((resolve) => setTimeout(resolve, 50));
		assert.equal(started, false);
		ends[1]();
		await Promise.all([reader, memberRun]);
		assert.equal(started, true);
		ends[0]();
		await team;
	});

	test("teams never hold more than limit - 1 slots, so a member can always start", async () => {
		const root = new Slots(() => 3);
		const ends: (() => void)[] = [];
		const started: number[] = [];
		const teams = [0, 1, 2].map((n) => root.run(() => new Promise<void>((resolve) => (started.push(n), ends.push(resolve))), undefined, true));
		await new Promise((resolve) => setTimeout(resolve, 50));
		assert.deepEqual(started, [0, 1]);
		assert.equal(root.full(true), true);
		assert.equal(root.full(), false);
		assert.equal(await root.run(async () => "started"), "started");
		const member = new Slots(() => 3);
		assert.equal(member.full(), false);
		assert.equal(await member.run(async () => "started"), "started");
		ends[0]();
		await new Promise((resolve) => setTimeout(resolve, 50));
		assert.deepEqual(started, [0, 1, 2]);
		for (const end of ends.slice(1)) end();
		await Promise.all(teams);
	});

	test("a team slot file whose process exited is free again", async () => {
		fs.writeFileSync(path.join(dir, "0"), "2147483647 team");
		const root = new Slots(() => 2);
		assert.equal(root.live, 0);
		assert.equal(await root.run(async (slot) => fs.readFileSync(slot, "utf8"), undefined, true), `${process.pid} team`);
	});

	test("a fork queued behind a team that waits for the team cap starts when a slot frees", async () => {
		const root = new Slots(() => 3);
		const ends: (() => void)[] = [];
		const started: string[] = [];
		const job = (name: string) => () => new Promise<void>((resolve) => (started.push(name), ends.push(resolve)));
		const runs = [root.run(job("team0"), undefined, true), root.run(job("team1"), undefined, true), root.run(job("reader")), root.run(job("team2"), undefined, true), root.run(job("queued"))];
		await new Promise((resolve) => setTimeout(resolve, 50));
		assert.deepEqual(started, ["team0", "team1", "reader"]);
		ends[2]();
		await new Promise((resolve) => setTimeout(resolve, 50));
		assert.deepEqual(started, ["team0", "team1", "reader", "queued"]);
		for (const end of [ends[0], ends[1], ends[3]]) end();
		await new Promise((resolve) => setTimeout(resolve, 50));
		ends[4]();
		await Promise.all(runs);
		assert.deepEqual(started, ["team0", "team1", "reader", "queued", "team2"]);
	});

	test("a process whose only waiters are teams held by the team cap leaves no wait file, and writes it once a waiter could claim", async () => {
		const root = new Slots(() => 3);
		const ends: (() => void)[] = [];
		const job = () => new Promise<void>((resolve) => ends.push(resolve));
		const waitFiles = () => fs.readdirSync(dir).filter((name) => name.startsWith("wait-")).length;
		const runs = [root.run(job, undefined, true), root.run(job, undefined, true), root.run(job, undefined, true)];
		assert.equal(waitFiles(), 0);
		const reader = root.run(job);
		assert.equal(waitFiles(), 0);
		const queued = root.run(job);
		assert.equal(waitFiles(), 1);
		for (const end of ends) end();
		await new Promise((resolve) => setTimeout(resolve, 50));
		for (const end of ends) end();
		await Promise.all([...runs, reader, queued]);
	});

	test("a waiting team fails once the limit drops below 2", async () => {
		let limit = 3;
		const root = new Slots(() => limit);
		const ends: (() => void)[] = [];
		const runs = [0, 1].map(() => root.run(() => new Promise<void>((resolve) => ends.push(resolve)), undefined, true));
		const waiting = root.run(async () => "started", undefined, true);
		limit = 1;
		await assert.rejects(waiting, { message: TEAM_LIMIT_ERROR });
		for (const end of ends) end();
		await Promise.all(runs);
	});

	test("a slot file freed while teams are counted is not a team", () => {
		const slot = path.join(dir, "0");
		fs.writeFileSync(slot, `${process.pid} team`);
		const read = fs.readFileSync;
		let reads = 0;
		mock.method(fs, "readFileSync", (file: string, ...rest: [BufferEncoding]) => {
			const text = read(file, ...rest);
			if (file === slot && ++reads === 2) fs.rmSync(slot);
			return text;
		});
		try {
			assert.equal(new Slots(() => 3).full(true), false);
		} finally {
			mock.restoreAll();
		}
	});

	test("a slot file not yet holding a pid counts as held", () => {
		fs.writeFileSync(path.join(dir, "0"), "");
		assert.equal(new Slots(() => 1).full(), true);
	});

	test("a freed slot goes to another process's waiting job before the freeing process's own queue", async () => {
		const [first, other] = [new Slots(() => 1), new Slots(() => 1)];
		const started: string[] = [];
		let end!: () => void;
		const running = first.run(() => new Promise<void>((resolve) => (end = resolve)));
		const waits = [other.run(async () => void started.push("other")), first.run(async () => void started.push("own"))];
		end();
		await Promise.all([running, ...waits]);
		assert.deepEqual(started, ["other", "own"]);
	});
});
