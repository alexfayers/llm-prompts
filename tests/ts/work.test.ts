import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, test } from "node:test";
import { loadExtension, renderWidget, tempDir, useEnv } from "./helpers.ts";

const storedFile = (agentDir: string, sessionId: string) =>
	path.join(agentDir, "work", fs.readdirSync(path.join(agentDir, "work"), { recursive: true }).map(String).find((name) => name.endsWith(`${sessionId}.json`))!);

async function load(maxWork = 2, agentDir = tempDir("work-agent"), pi?: object) {
	fs.mkdirSync(path.join(agentDir, "pi-context"), { recursive: true });
	fs.writeFileSync(path.join(agentDir, "pi-context", "forks.json"), JSON.stringify({ maxWork }));
	const ext = await loadExtension("work", { agentDir, pi });
	const widgets: unknown[] = [];
	const cwd = tempDir("work-repo");
	const ctxFor = (sessionId: string) => ext.makeCtx({ cwd, ui: { notify: () => {}, setWidget: (_key: string, content?: unknown) => widgets.push(content) }, sessionManager: { getSessionId: () => sessionId, getBranch: () => [] } as any });
	const ctx = ctxFor("s1");
	const work = async (params: object, at = ctx) => (await ext.callTool("work", params, at)).content[0].text as string;
	return { ext, ctx, ctxFor, work, widgets, lastWidget: (width?: number) => renderWidget(widgets.at(-1), width), agentDir, cwd };
}

describe("work", () => {
	useEnv({ PI_CONTEXT_CHILD: undefined });

	test("add starts asks up to the cap, then queues with the cap line", async () => {
		const { work, lastWidget } = await load();
		assert.match(await work({ action: "add", key: "a", text: "fix a" }), /started a \(1\/2\)/);
		await work({ action: "add", key: "b", text: "fix b" });
		assert.equal(await work({ action: "add", key: "c", text: "fix c" }), "We're already working on 2 things: a, b. I've queued c and will start it when one finishes.");
		assert.deepEqual(lastWidget(), ["Work \u00b7 2/2", " doing   a \u00b7 b", " queued  c"]);
	});

	test("the widget wraps keys only between keys, with no dot at a line end", async () => {
		const { work, lastWidget } = await load(3);
		for (const key of ["first-key", "second-key", "third-key"]) await work({ action: "add", key, text: key });
		assert.deepEqual(lastWidget(36), ["Work \u00b7 3/3", " doing  first-key \u00b7 second-key", "        third-key"]);
	});

	test("the widget cuts a key longer than a line with an ellipsis, and drops the label column when narrow", async () => {
		const { work, lastWidget } = await load(2);
		for (const key of ["a-very-long-key-name", "b"]) await work({ action: "add", key, text: key });
		assert.deepEqual(lastWidget(24), ["Work \u00b7 2/2", " doing  a-very-long-k...", "        b"]);
		assert.deepEqual(lastWidget(10), ["Work \u00b7 2/2", " doing", "   a-ve...", "   b"]);
	});

	test("the widget paints the header and queued rows dim, as the fork widget does", async () => {
		const { work, widgets } = await load(1);
		for (const key of ["a", "b"]) await work({ action: "add", key, text: key });
		const theme = { fg: (color: string, text: string) => `<${color}>${text}`, bold: (text: string) => text };
		const lines = (widgets.at(-1) as any)({}, theme).render(80);
		assert.match(lines[0], /^<dim>Work/);
		assert.match(lines[2], /<dim>queued/);
	});

	test("done frees a slot and names the next queued ask, and start claims it", async () => {
		const { work, widgets } = await load(1);
		await work({ action: "add", key: "a", text: "fix a" });
		await work({ action: "add", key: "b", text: "fix b" });
		assert.match(await work({ action: "done", key: "a" }), /done a\. Next queued: b/);
		assert.match(await work({ action: "start", key: "b" }), /started b \(1\/1\)/);
		await assert.rejects(work({ action: "add", key: "b", text: "again" }), /already/);
		await work({ action: "done", key: "b" });
		assert.equal(widgets.at(-1), undefined);
	});

	test("start of a queued ask at the cap fails, wait frees the slot, and start of a waiting ask at the cap queues it first", async () => {
		const { work, lastWidget } = await load(1);
		await work({ action: "add", key: "a", text: "fix a" });
		await work({ action: "add", key: "b", text: "fix b" });
		await work({ action: "add", key: "c", text: "fix c" });
		await assert.rejects(work({ action: "start", key: "b" }), /cap/);
		assert.match(await work({ action: "wait", key: "a" }), /waiting on the user: a\. Next queued: b/);
		assert.match(await work({ action: "wait", key: "a", on: "pr" }), /^waiting on CI, review or merge: a\./);
		await work({ action: "start", key: "b" });
		assert.deepEqual(lastWidget(), ["Work \u00b7 1/1", " doing    b", " queued   c", " waiting  a"]);
		assert.equal(await work({ action: "start", key: "a" }), "We're already working on 1 things: b. I've queued a and will start it when one finishes.");
		assert.match(await work({ action: "done", key: "b" }), /done b\. Next queued: a/);
	});

	test("drop of a doing ask names the next queued ask, and done of a queued ask at the cap names none", async () => {
		const { work } = await load(1);
		for (const key of ["a", "b", "c"]) await work({ action: "add", key, text: `fix ${key}` });
		assert.equal(await work({ action: "done", key: "b" }), "done b.");
		assert.match(await work({ action: "drop", key: "a" }), /dropped a\. Next queued: c/);
	});

	test("move puts a queued ask first, or before another queued ask, and done then names it next", async () => {
		const { work, lastWidget } = await load(1);
		for (const key of ["a", "b", "c", "d"]) await work({ action: "add", key, text: `fix ${key}` });
		assert.equal(await work({ action: "move", key: "d" }), "queue: d, b, c");
		assert.equal(await work({ action: "move", key: "b", before: "d" }), "queue: b, d, c");
		assert.equal(await work({ action: "move", key: "b", before: "c" }), "queue: d, b, c");
		assert.deepEqual(lastWidget(), ["Work \u00b7 1/1", " doing   a", " queued  d \u00b7 b \u00b7 c"]);
		assert.match(await work({ action: "done", key: "a" }), /Next queued: d\./);
		await assert.rejects(work({ action: "move", key: "a" }), /a is done, not queued/);
		await assert.rejects(work({ action: "move", key: "b", before: "a" }), /a is done, not queued/);
		await assert.rejects(work({ action: "move", key: "b", before: "b" }), /itself/);
	});

	test("the cap is per session", async () => {
		const { work, ctxFor } = await load(1);
		await work({ action: "add", key: "a", text: "fix a" });
		assert.match(await work({ action: "add", key: "b", text: "fix b" }, ctxFor("s2")), /started b/);
	});

	test("a new session is told of the open asks of an ended session, and start adopts them", async () => {
		const { ext, work, ctxFor, agentDir } = await load();
		await work({ action: "add", key: "a", text: "fix a" });
		await work({ action: "add", key: "b", text: "fix b" });
		await work({ action: "add", key: "c", text: "fix c" });
		const stored = storedFile(agentDir, "s1");
		fs.writeFileSync(stored, JSON.stringify({ ...JSON.parse(fs.readFileSync(stored, "utf8")), pid: 2 ** 22 + 1 }));
		const next = ctxFor("s2");
		await ext.fire("session_start", { reason: "startup" }, next);
		const message = (await ext.fire("before_agent_start", { prompt: "hi" }, next))?.message;
		assert.match(message.content, /Open work of ended sessions: doing a, b \| queued c/);
		assert.equal(await ext.fire("before_agent_start", { prompt: "again" }, next), undefined);
		assert.match(await work({ action: "start", key: "a" }, next), /started a/);
		assert.doesNotMatch(await work({ action: "list" }, next), /fix b/);
		assert.match(await work({ action: "start", key: "c" }, next), /started c/);
	});

	test("every turn flags a doing ask with no fork on it, and says nothing without one", async () => {
		const { ext, work, ctx } = await load();
		await ext.fire("session_start", { reason: "startup" }, ctx);
		assert.equal(await ext.fire("before_agent_start", { prompt: "hi" }, ctx), undefined);
		await work({ action: "add", key: "a", text: "fix a" });
		for (const prompt of ["one", "two"]) assert.match((await ext.fire("before_agent_start", { prompt }, ctx))?.message.content, /Stale asks.*a \(no live fork or process on it\)/);
	});

	test("a live background process that names an ask backs it, and a finished one does not", async () => {
		let processes = [{ name: "a", command: "sleep 9", status: "running" }];
		const events = { emit: (_event: string, payload: any) => payload.reply(processes), on: () => () => {} };
		const { ext, work, ctx } = await load(2, tempDir("work-agent"), { events });
		await work({ action: "add", key: "a", text: "fix a" });
		assert.equal(await ext.fire("before_agent_start", { prompt: "one" }, ctx), undefined);
		processes = [{ name: "a", command: "sleep 9", status: "exited" }];
		assert.match((await ext.fire("before_agent_start", { prompt: "two" }, ctx))?.message.content, /a \(no live fork or process on it\)/);
	});

	test("the reply and the note flag a doing ask whose forks all finished and a waiting ask a fork finished for", async () => {
		const { ext, work, ctx } = await load(3);
		const registry = Symbol.for("pi-context.registry");
		const fork = (name: string, state: string, endedAt?: number) => ({ name, state, task: "", endedAt });
		let runs = [fork("a", "running")];
		(globalThis as any)[registry] = { all: () => runs, live: () => runs.filter((run) => run.state === "running") };
		try {
			await work({ action: "add", key: "a", text: "fix a" });
			await work({ action: "add", key: "b", text: "fix b" });
			assert.doesNotMatch(await work({ action: "list" }), /Stale/);
			await work({ action: "wait", key: "b" });
			runs = [fork("a", "done", Date.now()), fork("b", "done", Date.now() + 1)];
			const reply = await work({ action: "list" });
			assert.match(reply, /Stale asks.*a \(its forks finished\), b \(a fork finished since it waited\)/);
			assert.match(ext.module.workNote(ctx), /\| stale: a \(its forks finished\), b/);
			await work({ action: "done", key: "a" });
			assert.doesNotMatch(await work({ action: "list" }), /a \(its forks/);
		} finally {
			delete (globalThis as any)[registry];
		}
	});

	test("done and drop end an ended session's asks", async () => {
		const { ext, work, ctxFor } = await load();
		await work({ action: "add", key: "a", text: "fix a" });
		await work({ action: "add", key: "b", text: "fix b" });
		const next = ctxFor("s2");
		assert.match(await work({ action: "done", key: "a" }, next), /^done a\./);
		assert.match(await work({ action: "drop", key: "b" }, next), /^dropped b\./);
		await ext.fire("session_start", { reason: "new" }, ctxFor("s3"));
		assert.equal(await ext.fire("before_agent_start", { prompt: "hi" }, ctxFor("s3")), undefined);
		assert.match(await work({ action: "list" }, next), /^done a: fix a$/);
	});

	test("a session file without a pid counts as ended", async () => {
		const { ext, work, ctxFor, agentDir } = await load();
		await work({ action: "add", key: "a", text: "fix a" });
		const stored = storedFile(agentDir, "s1");
		fs.writeFileSync(stored, JSON.stringify({ rows: JSON.parse(fs.readFileSync(stored, "utf8")).rows }));
		const next = ctxFor("s2");
		await ext.fire("session_start", { reason: "startup" }, next);
		assert.match((await ext.fire("before_agent_start", { prompt: "hi" }, next))?.message.content, /Open work of ended sessions: doing a/);
	});

	test("a live session's asks are not offered for adoption", async () => {
		const { ext, work, ctxFor, agentDir } = await load();
		await work({ action: "add", key: "a", text: "fix a" });
		const stored = storedFile(agentDir, "s1");
		fs.writeFileSync(stored, JSON.stringify({ ...JSON.parse(fs.readFileSync(stored, "utf8")), pid: process.ppid }));
		const next = ctxFor("s2");
		await ext.fire("session_start", { reason: "startup" }, next);
		assert.equal(await ext.fire("before_agent_start", { prompt: "hi" }, next), undefined);
		await assert.rejects(work({ action: "start", key: "a" }, next), /unknown/);
	});

	test("an earlier session of this process counts as ended", async () => {
		const { ext, work, ctxFor } = await load();
		await work({ action: "add", key: "a", text: "fix a" });
		const next = ctxFor("s2");
		await ext.fire("session_start", { reason: "new" }, next);
		assert.match((await ext.fire("before_agent_start", { prompt: "hi" }, next))?.message.content, /doing a/);
	});

	test("workNote gives the doing count, the cap and the queued asks, and workFull says when the cap is reached", async () => {
		const { ext, work, ctx } = await load(1);
		assert.equal(ext.module.workNote(ctx), "");
		assert.equal(ext.module.workFull(ctx), false);
		await work({ action: "add", key: "a", text: "fix a" });
		assert.equal(ext.module.workFull(ctx), true);
		await work({ action: "add", key: "b", text: "fix b" });
		assert.equal(ext.module.workNote(ctx), "[work: 1/1 | queued: b | stale: a (no live fork or process on it)]");
	});

	test("a fork's work key staffs that ask alone, whatever its name and task say", async () => {
		const { ext, work, ctx } = await load(3);
		const registry = Symbol.for("pi-context.registry");
		const runs = [{ name: "helper", state: "running", task: "check things", work: "a" }, { name: "b", state: "running", task: "fix c", work: "a" }];
		(globalThis as any)[registry] = { all: () => runs, live: () => runs };
		try {
			for (const key of ["a", "b", "c"]) await work({ action: "add", key, text: `fix ${key}` });
			assert.equal(ext.module.workNote(ctx), "[work: 3/3 | stale: b (no live fork or process on it), c (no live fork or process on it)]");
		} finally {
			delete (globalThis as any)[registry];
		}
	});

	test("a delegate tracks no asks", async () => {
		process.env.PI_CONTEXT_CHILD = "/handshake.json";
		const { ext } = await load();
		assert.equal(ext.tools.work, undefined);
	});
});
