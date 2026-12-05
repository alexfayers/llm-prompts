import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, test } from "node:test";
import { tempDir, useEnv } from "./helpers.ts";
import { Slots } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/background.ts";

describe("Slots cache deadlines", () => {
	let dir: string;
	useEnv(() => ({ PI_CONTEXT_SLOTS_DIR: (dir = tempDir("slots")) }));
	afterEach(() => fs.rmSync(dir, { recursive: true }));

	test("waiting forks start in order of their live cache deadline, and forks without one or with an expired one start last", async () => {
		const root = new Slots(() => 1);
		const started: string[] = [];
		const [soon, late] = [Date.now() + 60_000, Date.now() + 120_000];
		let end!: () => void;
		const first = root.run(() => new Promise<void>((resolve) => (end = resolve)));
		const job = (name: string) => async () => void started.push(name);
		const runs = [root.run(job("expired"), undefined, false, 1), root.run(job("cold")), root.run(job("late"), undefined, false, late), root.run(job("soon"), undefined, false, soon)];
		const waitFile = fs.readdirSync(dir).find((name) => name.startsWith("wait-")) ?? "";
		assert.equal(fs.readFileSync(path.join(dir, waitFile), "utf8"), `${process.pid} ${soon}`);
		end();
		await Promise.all([first, ...runs]);
		assert.deepEqual(started, ["soon", "late", "expired", "cold"]);
	});

	test("a freed slot goes to this process's waiter at once when another process's waiter has a later deadline", async () => {
		const root = new Slots(() => 1);
		fs.writeFileSync(path.join(dir, "wait-other"), `${process.pid} ${Date.now() + 120_000}`);
		let end!: () => void;
		const first = root.run(() => new Promise<void>((resolve) => (end = resolve)));
		const soon = root.run(async () => Date.now(), undefined, false, Date.now() + 60_000);
		const freed = (end(), Date.now());
		await first;
		assert.ok((await soon) - freed < 500);
	});
});
