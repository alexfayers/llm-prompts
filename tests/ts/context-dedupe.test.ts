import assert from "node:assert/strict";
import { afterEach, describe, test } from "node:test";
import { loadExtension, makeEvents } from "./helpers.ts";

type Message = Record<string, any>;
const NOTE = "Memory hook: write the decision you just made to memory before your next tool call, with its provenance. Record only what code and git cannot show: a decision, a gotcha or a preference.";
const PARAGRAPH = "Schema hint: pass project, entityName and observations as a list of strings, with provenance set to user, observed or inferred.";
const system = { role: "system", content: "prompt" };
const note = (at: number, text = NOTE, customType = "cline-hooks"): Message => ({ role: "custom", customType, content: text, display: false, timestamp: at });
const user = (at: number, text = "hi"): Message => ({ role: "user", content: text, timestamp: at });
const NOW = Date.now();
const reply = (at: number): Message => ({ role: "assistant", content: [{ type: "text", text: "ok" }], timestamp: NOW + at });
const result = (at: number, text: string, toolName = "mcp__memory__search_nodes", ...more: string[]): Message => ({ role: "toolResult", toolCallId: `c${at}`, toolName, content: [text, ...more].map((part) => ({ type: "text", text: part })), timestamp: at });
const nudge = (calls: number) => `[checkpoint] ${calls} calls, ~${calls}K tokens since the last checkpoint.`;
const texts = (message: Message) => message.content.map((block: Message) => block.text);
const receipt = (id: string) => `unchanged since entry ${id}, still in context above. If that entry is gone, run the call again`;
const noteReceipt = (id: string) => `[same note as entry ${id}, still in context above]`;

/** Loads the extension with each message as one projected entry named e<index>, cloned as pi clones what it hands extensions, and returns a function that sends the messages through context_with_system. */
async function load(mode = "on") {
	process.env.CONTEXT_DEDUPE = mode;
	const events = makeEvents();
	const ext = await loadExtension("context-dedupe", { pi: { events } as any });
	let visible: Message[] = [];
	const ctx = ext.makeCtx({ sessionManager: { buildSessionProjection: () => ({ entries: visible.map((message, at) => ({ sourceEntry: { id: `e${at}` }, messages: [structuredClone(message)] })) }) } as any });
	const send = async (messages: Message[]) => {
		visible = messages.filter((message) => message.role !== "system");
		const out = await ext.fire("context_with_system", { messages: structuredClone(messages) }, ctx);
		return (out?.messages ?? messages) as Message[];
	};
	return { ext, events, send };
}

afterEach(() => {
	delete process.env.CONTEXT_DEDUPE;
	delete process.env.CONTEXT_DEDUPE_REFRESH_TOKENS;
});

describe("context-dedupe", () => {
	test("a repeated hook note becomes a note receipt for its first copy, which stays in full", async () => {
		const { send } = await load();
		const out = await send([system, user(1), note(2), user(3), note(4)]);
		assert.equal(out[2].content, NOTE);
		assert.equal(out[4].content, noteReceipt("e1"));
		assert.deepEqual(out.slice(0, 2), [system, user(1)]);
	});

	test("two notes sent together with one timestamp each keep their own entry", async () => {
		const other = `${NOTE} Also check the plan.`;
		const { send } = await load();
		const out = await send([system, note(2), note(2, other, "no-yap"), user(3), note(4, other, "no-yap"), note(5)]);
		assert.deepEqual(out.slice(1).map((message) => message.content), [NOTE, other, "hi", noteReceipt("e1"), noteReceipt("e0")]);
	});

	test("a repeat stays in full when its receipt is not shorter, holds an image, or its first copy is gone or past the refresh distance", async () => {
		const { send } = await load();
		assert.deepEqual((await send([system, note(1, "short"), note(2, "short")])).map((message) => message.content), ["prompt", "short", "short"]);
		const image = { ...note(4), content: [{ type: "text", text: NOTE }, { type: "image", data: "x", mimeType: "image/png" }] };
		assert.deepEqual((await send([system, note(2), image]))[2], image);
		assert.equal((await send([system, user(3), note(4)]))[2].content, NOTE);
		process.env.CONTEXT_DEDUPE_REFRESH_TOKENS = "10";
		assert.equal((await send([system, note(2), user(3, "x".repeat(80)), note(4)]))[3].content, NOTE);
	});

	test("a repeated long paragraph in another tool's result becomes a receipt, and read or bash output stays whole", async () => {
		const { send } = await load();
		const out = await send([system, result(1, `found\n\n${PARAGRAPH}`), result(2, `none\n\n${PARAGRAPH}`), result(3, PARAGRAPH, "bash"), result(4, `${PARAGRAPH}\n\nshort`, "read")]);
		assert.deepEqual(out.slice(1).map(texts), [[`found\n\n${PARAGRAPH}`], [`none\n\n${receipt("e0")}`], [PARAGRAPH], [`${PARAGRAPH}\n\nshort`]]);
	});

	test("an older nudge goes when a newer one shares its request, and a sent copy stays after a reload", async () => {
		const first = [system, result(1, "a", "bash", nudge(5)), result(2, "b", "read", nudge(9)), reply(3)];
		const { send } = await load();
		const out = await send([...first, result(4, "c", "grep", nudge(12)), result(5, "d", "find", nudge(14))]);
		assert.deepEqual(out.slice(1).map((message) => message.content && texts(message)), [["a"], ["b", nudge(9)], ["ok"], ["c"], ["d", nudge(14)]]);
		const { send: reloaded } = await load();
		const later = await reloaded([...first, result(4, "c", "grep", nudge(12)), result(5, "d", "find", nudge(14)), user(6)]);
		assert.deepEqual(later.slice(0, 6), out);
	});

	test("an inline-guard block goes for a newer one, and checkpoint text at the start of a file read stays", async () => {
		const blocked = (at: number, calls: number) => ({ ...result(at, `${calls} work calls ran inline since the last fork or checkpoint rewind. Delegate this work.`, "codemode"), isError: true });
		const file = `${nudge(3)}\n\nmore of the file`;
		const { send } = await load();
		const out = await send([system, result(1, file, "read"), result(2, nudge(4), "read"), blocked(3, 3), blocked(4, 4)]);
		assert.deepEqual(out.slice(1).map(texts), [[file], [nudge(4)], ["[a newer copy of this note follows]"], [texts(blocked(4, 4))[0]]]);
	});

	test("an earlier receipt stays unchanged on the next request", async () => {
		const { send } = await load();
		const out = await send([system, note(1), reply(2), note(3)]);
		const later = await send([system, note(1), reply(2), note(3), user(4), note(5)]);
		assert.deepEqual(later.slice(0, 4), out);
		assert.equal(later[5].content, noteReceipt("e0"));
	});

	test("a receipt sent before a cold gap stays byte-identical on the cold request and the next warm one", async () => {
		const { send } = await load();
		const warm = await send([system, result(1, PARAGRAPH), reply(2), result(3, PARAGRAPH)]);
		assert.deepEqual(texts(warm[3]), [receipt("e0")]);
		const cold = await send([system, result(1, PARAGRAPH), reply(2), result(3, PARAGRAPH), { ...reply(4), timestamp: NOW - 2 * 3600_000 }, user(5)]);
		const next = await send([system, result(1, PARAGRAPH), reply(2), result(3, PARAGRAPH), { ...reply(4), timestamp: NOW - 2 * 3600_000 }, user(5), reply(6), user(7)]);
		assert.deepEqual(cold.slice(0, 4), warm);
		assert.deepEqual(next.slice(0, 6), cold);
	});

	test("after an idle fold stubs the first copy, its repeat goes in full on that request and the next", async () => {
		const { events, send } = await load();
		const stub = { ...result(1, "[folded]"), toolCallId: "c1" };
		const out = await send([system, result(1, PARAGRAPH), reply(2), result(3, PARAGRAPH)]);
		const folded = [out[0], stub, out[2], out[3]];
		events.emit("context-fold:idle", { messages: folded });
		assert.deepEqual(texts(folded[3]), [PARAGRAPH]);
		const next = await send([system, stub, reply(2), result(3, PARAGRAPH), user(4)]);
		assert.deepEqual(next.slice(0, 4), folded);
	});

	test("an idle fold of another request's messages leaves an aborted request's saving as it was", async () => {
		const { ext, events, send } = await load("dry");
		await send([system, user(1), note(2), user(3), note(4)]);
		events.emit("context-fold:idle", { messages: [system, user(1)] });
		await ext.fire("agent_end", {});
		assert.deepEqual(events.emitted.at(-1), ["context-dedupe:saved", { chars: NOTE.length - noteReceipt("e1").length, mode: "dry" }]);
	});

	test("two equal notes injected together name the first one, never their own entry", async () => {
		const { send } = await load();
		const out = await send([system, user(1), note(2), note(2)]);
		assert.deepEqual([out[2].content, out[3].content], [NOTE, noteReceipt("e1")]);
	});

	test("dry mode sends the context unchanged and reports the chars a run would save, and off does nothing", async () => {
		const { ext, events, send } = await load("dry");
		const messages = [system, user(1), note(2), user(3), note(4)];
		assert.deepEqual(await send(messages), messages);
		await ext.fire("agent_end", {});
		assert.deepEqual(events.emitted, [["context-dedupe:saved", { chars: NOTE.length - noteReceipt("e1").length, mode: "dry" }]]);
		const off = await load("off");
		assert.deepEqual(await off.send(messages), messages);
		await off.ext.fire("agent_end", {});
		assert.deepEqual(off.events.emitted, []);
	});
});
