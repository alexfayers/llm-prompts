import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { tempDir } from "./helpers.ts";

const SCRIPT = join(import.meta.dirname, "temp-root.mjs");

function run(code: string) {
	const root = tempDir("temp-root");
	const result = spawnSync(process.execPath, [SCRIPT, process.execPath, "-e", code], { encoding: "utf8", env: { ...process.env, TMPDIR: root } });
	return { ...result, left: fs.readdirSync(root).filter((name) => !["jiti", "node-compile-cache"].includes(name)) };
}

test("a run that cleans up passes and leaves nothing in the temp root", () => {
	const result = run(`const fs = require("fs"); const os = require("os"); fs.rmSync(fs.mkdtempSync(os.tmpdir() + "/x-"), { recursive: true });`);
	assert.equal(result.status, 0, result.stderr);
	assert.deepEqual(result.left, []);
});

test("a run that leaves a temp entry fails, names it, and the entry is still removed", () => {
	const result = run(`require("fs").writeFileSync(require("os").tmpdir() + "/leaky", "")`);
	assert.equal(result.status, 1);
	assert.match(result.stderr, /left these entries in its temp dir: leaky/);
	assert.deepEqual(result.left, []);
});

test("the command's own exit code wins over a leak", () => {
	const result = run(`require("fs").writeFileSync(require("os").tmpdir() + "/leaky", ""); process.exit(3)`);
	assert.equal(result.status, 3);
	assert.deepEqual(result.left, []);
});
