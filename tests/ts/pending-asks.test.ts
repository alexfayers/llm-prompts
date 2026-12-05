import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { loadExtension, renderWidget } from "./helpers.ts";

async function load() {
	const ext = await loadExtension("pending-asks");
	const widgets: [string, unknown][] = [];
	const entries = () => ext.pi.appended.map(([customType, data]) => ({ type: "custom", customType, data }));
	const ctx = ext.makeCtx({
		ui: { notify: (message: string, level?: string) => ctx.notices.push([message, level]), setWidget: (key: string, content?: unknown) => widgets.push([key, content]) },
		sessionManager: { getBranch: entries } as any,
	});
	return { ext, ctx, widgets, lastWidget: (width?: number) => renderWidget(widgets.at(-1)?.[1], width) };
}

describe("pending asks", () => {
	test("add then resolve folds the queue and updates the widget", async () => {
		const { ext, ctx, lastWidget } = await load();
		assert.match((await ext.callTool("asks", { action: "add", text: "pick a name" }, ctx)).content[0].text, /a1 pinned/);
		await ext.callTool("asks", { action: "add", text: "ok to push?" }, ctx);
		assert.deepEqual(ext.module.openAsks(ext.pi.appended.map(([customType, data]) => ({ type: "custom", customType, data }))).map((ask: any) => ask.id), ["a1", "a2"]);
		assert.match(lastWidget()!.join("\n"), /a1.*pick a name[\s\S]*a2.*ok to push/);
		assert.match((await ext.callTool("asks", { action: "resolve", id: "a1" }, ctx)).content[0].text, /a1 resolved/);
		assert.doesNotMatch(lastWidget()!.join("\n"), /pick a name/);
		await ext.callTool("asks", { action: "add", text: "third" }, ctx);
		assert.match(lastWidget()!.join("\n"), /a3.*third/);
	});

	test("add with an id is rejected, as add assigns the id", async () => {
		const { ext, ctx, lastWidget } = await load();
		await assert.rejects(ext.callTool("asks", { action: "add", text: "ok to push?", id: "push" }, ctx), /add assigns its own id/);
		assert.equal(lastWidget(), undefined);
	});

	test("the ASK lines of a tool result pin nothing, as they are a delegate's questions for the lead", async () => {
		const { ext, ctx, lastWidget } = await load();
		for (const toolName of ["bash", "fork", "codemode"]) await ext.fire("tool_result", { toolCallId: toolName, toolName, content: [{ type: "text", text: "report\nASK: use A or B?" }], isError: false }, ctx);
		assert.equal(lastWidget(), undefined);
	});

	test("an answered ask_user call resolves the asks open before it, and a cancelled or failed one resolves none", async () => {
		const { ext, ctx, lastWidget } = await load();
		const askUser = async (toolCallId: string, details: object, isError = false) => {
			await ext.fire("tool_call", { toolCallId, toolName: "ask_user", input: {} }, ctx);
			await ext.fire("tool_result", { toolCallId, toolName: "ask_user", content: [{ type: "text", text: "answer" }], details, isError }, ctx);
		};
		await ext.callTool("asks", { action: "add", text: "pick a name" }, ctx);
		await askUser("u1", { cancelled: true });
		await askUser("u2", { cancelled: false }, true);
		assert.match(lastWidget()!.join("\n"), /pick a name/);
		await ext.fire("tool_call", { toolCallId: "u3", toolName: "ask_user", input: {} }, ctx);
		await ext.callTool("asks", { action: "add", text: "later" }, ctx);
		await ext.fire("tool_result", { toolCallId: "u3", toolName: "ask_user", content: [{ type: "text", text: "A" }], details: { cancelled: false }, isError: false }, ctx);
		assert.deepEqual(lastWidget(), ["Pending asks \u00b7 1 \u00b7 /answer", " a2  later"]);
	});

	test("each ask stays on one line, cut with an ellipsis, under a header that counts the asks", async () => {
		const { ext, ctx, lastWidget } = await load();
		await ext.callTool("asks", { action: "add", text: "relaunch this session\nwith the hook server on" }, ctx);
		await ext.callTool("asks", { action: "add", text: "ok?" }, ctx);
		assert.deepEqual(lastWidget(24), ["Pending asks \u00b7 2 \u00b7 /a...", " a1  relaunch this se...", " a2  ok?"]);
	});

	test("without a UI nothing is drawn", async () => {
		const { ext, widgets } = await load();
		const headless = ext.makeCtx({ hasUI: false, ui: { setWidget: () => widgets.push(["x", []]) } as any });
		await ext.callTool("asks", { action: "add", text: "q" }, headless);
		await ext.fire("session_start", {}, headless);
		assert.deepEqual(widgets, []);
	});

	test("without a UI the restate rule is injected once per branch", async () => {
		const { ext } = await load();
		const branch: unknown[] = [];
		const headless = ext.makeCtx({ hasUI: false, sessionManager: { getBranch: () => branch } as any });
		const first = await ext.fire("before_agent_start", { prompt: "hi" }, headless);
		assert.match(first.message.content, /MUST restate EVERY pending ask/);
		assert.equal(first.message.display, false);
		branch.push({ type: "custom_message", customType: first.message.customType });
		assert.equal(await ext.fire("before_agent_start", { prompt: "again" }, headless), undefined);
		assert.equal(await ext.fire("before_agent_start", { prompt: "hi" }, (await load()).ctx), undefined);
	});

	test("reminds the model of open asks once every 5 user turns", async () => {
		const { ext, ctx } = await load();
		const branch: any[] = [];
		const reminded = ext.makeCtx({ ui: ctx.ui, sessionManager: { getBranch: () => branch } as any });
		const turn = async () => {
			const result = await ext.fire("before_agent_start", { prompt: "hi" }, reminded);
			branch.push({ type: "message", message: { role: "user" } });
			if (result) branch.push({ type: "custom_message", customType: result.message.customType });
			return result?.message;
		};
		assert.equal(await turn(), undefined);
		await ext.callTool("asks", { action: "add", text: "pick a name" }, reminded);
		branch.push(...ext.pi.appended.map(([customType, data]) => ({ type: "custom", customType, data })));
		for (let quiet = 0; quiet < 4; quiet++) assert.equal(await turn(), undefined);
		const message = await turn();
		assert.equal(message.content, "[asks] still open: a1. Resolve any you have answered, re-ask through ask_user any that block work, and leave the rest.");
		assert.equal(message.display, false);
		assert.equal(await turn(), undefined);
	});

	test("/answer <id> <text> sends the answer and resolves the ask", async () => {
		const { ext, ctx, lastWidget } = await load();
		await ext.callTool("asks", { action: "add", text: "pick a name" }, ctx);
		await ext.runCommand("answer", "a1 call it  Nova", ctx);
		assert.deepEqual(ext.pi.sent, [["Answer to a1: call it  Nova", { deliverAs: "followUp" }]]);
		assert.equal(lastWidget(), undefined);
	});

	test("/answer offers an ask's options in a choice box, with a free-text choice", async () => {
		const { ext, ctx } = await load();
		const shown: string[][] = [];
		const picks = ["Nova - short and bright", "Type my own answer", undefined];
		Object.assign(ctx.ui, { select: async (_title: string, items: string[]) => (shown.push(items), picks.shift()), input: async () => "Orion" });
		const options = [{ title: "Nova", description: "short and bright" }, { title: "Vega" }];
		for (const text of ["name?", "other name?", "third?"]) await ext.callTool("asks", { action: "add", text, options }, ctx);
		for (const id of ["a1", "a2", "a3"]) await ext.runCommand("answer", id, ctx);
		assert.deepEqual(shown[0], ["Nova - short and bright", "Vega", "Type my own answer"]);
		assert.deepEqual(ext.pi.sent.map(([text]) => text), ["Answer to a1: Nova", "Answer to a2: Orion"]);
		assert.deepEqual(ext.module.openAsks(ext.pi.appended.map(([customType, data]) => ({ type: "custom", customType, data }))).map((ask: any) => ask.id), ["a3"]);
		await assert.rejects(ext.callTool("asks", { action: "resolve", id: "a3", options }, ctx), /options are only for add/);
	});

	test("the widget stays within pi's ten line cap", async () => {
		const { ext, ctx, lastWidget } = await load();
		for (let n = 1; n <= 12; n++) await ext.callTool("asks", { action: "add", text: `question ${n}?` }, ctx);
		const lines = lastWidget()!;
		assert.equal(lines.length, 10);
		assert.match(lines.at(-1)!, /^\.\.\. \(\d+ more\)$/);
		assert.deepEqual(lastWidget(8)!.filter((line) => line.length > 8), []);
	});
});
