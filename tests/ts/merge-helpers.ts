import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after } from "node:test";
import { type Event, createWorktree } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/merge.ts";

export const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-merge-"));
after(() => fs.rmSync(scratch, { recursive: true }));

export const git = (cwd: string, ...args: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd, encoding: "utf8", stdio: "pipe" }).trim();
let repoCount = 0;

export function newRepo() {
	const repo = path.join(scratch, `repo${repoCount++}`);
	fs.mkdirSync(repo);
	git(repo, "init", "-b", "main");
	git(repo, "config", "user.email", "t@example.com");
	git(repo, "config", "user.name", "t");
	commit(repo, "shared.txt", "one\ntwo\nthree\n");
	return fs.realpathSync(repo);
}

export function commit(dir: string, file: string, text: string, message = `edit ${file}`) {
	fs.writeFileSync(path.join(dir, file), text);
	git(dir, "add", file);
	git(dir, "commit", "-m", message);
}

export const subjects = (dir: string, range: string) => git(dir, "log", "--format=%s", range).split("\n").filter(Boolean);

export const writer = (repo: string, name: string) => createWorktree(repo, path.join(scratch, "worktrees"), name);
export const done: Event = { type: "fork-done" };
