// Usage: node temp-root.mjs <command> [args...]
// Runs the command with TMPDIR set to a new directory under the temp root, then removes that directory.
// It fails when the command left entries there, so a test that does not clean up its temp files fails the run.
// The jiti and Node compile caches stay shared across runs through links to the temp root.
import { spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const SHARED_CACHES = ["jiti", "node-compile-cache"];
const LEAK_EXIT_CODE = 1;
const [command, ...args] = process.argv.slice(2);

const root = os.tmpdir();
const dir = fs.mkdtempSync(path.join(root, "llm-prompts-ts-"));
for (const name of SHARED_CACHES) {
	fs.mkdirSync(path.join(root, name), { recursive: true });
	fs.symlinkSync(path.join(root, name), path.join(dir, name));
}

const child = spawn(command, args, { stdio: "inherit", env: { ...process.env, TMPDIR: dir } });
for (const signal of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(signal, () => child.kill(signal));
const finish = (code) => {
	const leaked = fs.readdirSync(dir).filter((name) => !SHARED_CACHES.includes(name));
	fs.rmSync(dir, { recursive: true, force: true });
	if (leaked.length) console.error(`temp-root: the run left these entries in its temp dir: ${leaked.sort().join(", ")}`);
	process.exit(code || (leaked.length ? LEAK_EXIT_CODE : 0));
};
child.on("error", (error) => {
	console.error(`temp-root: ${error.message}`);
	finish(1);
});
child.on("exit", (code, signal) => finish(code ?? (signal ? 128 + os.constants.signals[signal] : 1)));
