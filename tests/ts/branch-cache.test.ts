import assert from "node:assert/strict";
import { test } from "node:test";
import { SessionManager } from "@earendil-works/pi-coding-agent";
import { branchOf, entriesOf, projectedOf } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/branch.ts";

function counted() {
	const manager = SessionManager.inMemory();
	const calls = { branch: 0, entries: 0 };
	const getBranch = manager.getBranch.bind(manager);
	const getEntries = manager.getEntries.bind(manager);
	manager.getBranch = (fromId?: string) => (calls.branch++, getBranch(fromId));
	manager.getEntries = () => (calls.entries++, getEntries());
	const add = (text: string) => manager.appendMessage({ role: "user", content: text, timestamp: 0 });
	return { manager, calls, add };
}

const texts = (entries: readonly object[]) => entries.map((entry) => (entry as { message?: { content?: unknown } }).message?.content);

test("branchOf walks the session once and extends the cached branch as entries are added", () => {
	const { manager, calls, add } = counted();
	add("a");
	add("b");
	assert.deepEqual(texts(branchOf(manager)), ["a", "b"]);
	assert.deepEqual(texts(branchOf(manager)), ["a", "b"]);
	add("c");
	assert.deepEqual(texts(branchOf(manager)), ["a", "b", "c"]);
	assert.equal(calls.branch, 0);
	assert.deepEqual(branchOf(manager), manager.getBranch());
});

test("branchOf follows a leaf moved to an earlier entry", () => {
	const { manager, add } = counted();
	const a = add("a");
	add("b");
	branchOf(manager);
	manager.branch(a);
	add("c");
	assert.deepEqual(texts(branchOf(manager)), ["a", "c"]);
});

test("entriesOf reads the entries again only after the session changes", () => {
	const { manager, calls, add } = counted();
	add("a");
	entriesOf(manager);
	entriesOf(manager);
	assert.equal(calls.entries, 1);
	add("b");
	assert.deepEqual(texts(entriesOf(manager)), ["a", "b"]);
	assert.equal(calls.entries, 2);
});

test("branchOf follows a leaf moved with no new entry", () => {
	const { manager, add } = counted();
	const a = add("a");
	add("b");
	branchOf(manager);
	manager.branch(a);
	assert.deepEqual(texts(branchOf(manager)), ["a"]);
});

test("the caches start again after a new session on the same manager", () => {
	const { manager, add } = counted();
	add("a");
	branchOf(manager);
	entriesOf(manager);
	projectedOf(manager);
	manager.newSession();
	add("b");
	assert.deepEqual(texts(branchOf(manager)), ["b"]);
	assert.deepEqual(texts(entriesOf(manager)), ["b"]);
	assert.deepEqual(projectedOf(manager), manager.buildSessionProjection().entries);
});

test("projectedOf builds the projection again only after the session changes", () => {
	const { manager, add } = counted();
	let builds = 0;
	const build = manager.buildSessionProjection.bind(manager);
	manager.buildSessionProjection = () => (builds++, build());
	add("a");
	projectedOf(manager);
	projectedOf(manager);
	assert.equal(builds, 1);
	add("b");
	assert.equal(projectedOf(manager).length, 2);
	assert.equal(builds, 2);
});
