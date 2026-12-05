import assert from "node:assert/strict";
import { describe, test } from "node:test";
import { askEvent, askLines, openAsks, type AskEvent } from "../../src/llm_prompts/prompts/pi/extensions/core/asks.js";
import { usageRow } from "../../src/llm_prompts/prompts/pi/extensions/core/status.js";

const pin = (events: AskEvent[], text: string): AskEvent[] => [...events, askEvent(events, { action: "add", text }).event];

describe("shared ask store", () => {
	test("add assigns ids and resolve closes an ask", () => {
		const events = pin(pin([], "pick a name"), "ok to push?");
		assert.deepEqual(askLines(openAsks(events)), ["a1: pick a name", "a2: ok to push?"]);
		const resolved = askEvent(events, { action: "resolve", id: "a1" });
		assert.equal(resolved.confirmation, "ask a1 resolved");
		assert.deepEqual(askLines(openAsks([...events, resolved.event])), ["a2: ok to push?"]);
		assert.equal(askEvent([...events, resolved.event], { action: "add", text: "third" }).event.id, "a3");
	});

	test("invalid calls throw", () => {
		const events = pin([], "x");
		assert.throws(() => askEvent(events, { action: "add" }), /add needs text/);
		assert.throws(() => askEvent(events, { action: "add", text: "y", id: "a1" }), /add assigns its own id/);
		assert.throws(() => askEvent(events, { action: "resolve", id: "zz" }), /unknown ask "zz"/);
		assert.throws(() => askEvent(events, { action: "resolve", id: "a1", options: [{ title: "t" }] }), /options are only for add/);
	});
});

describe("shared usage row", () => {
	test("shows the context percent and the cache state", () => {
		assert.equal(usageRow({ context: { percent: 12 }, promptCache: { isWarm: true, expiresAt: 150_000 } }, 0), "ctx 12% | cache: warm 3m");
		assert.equal(usageRow({ context: {} }, 0), "ctx - | cache: none");
		assert.equal(usageRow({ context: { percent: 1 }, promptCache: { isWarm: false } }, 0), "ctx 1% | cache: cold");
	});
});
