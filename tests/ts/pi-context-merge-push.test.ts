import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, describe, test } from "node:test";
import { type Event, createWorktree, land } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/merge.ts";

const scratch = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-merge-push-"));
after(() => fs.rmSync(scratch, { recursive: true }));

const git = (cwd: string, ...args: string[]) => execFileSync("git", ["-c", "user.name=t", "-c", "user.email=t@example.com", ...args], { cwd, encoding: "utf8", stdio: "pipe" }).trim();
const done: Event = { type: "fork-done" };

function commit(dir: string, file: string, message: string) {
	fs.writeFileSync(path.join(dir, file), message);
	git(dir, "add", file);
	git(dir, "commit", "-q", "-m", message);
}

/** A writer on its own branch from `origin/stack`, a remote branch ahead of the local main, with one commit. */
async function stacked(name: string) {
	const repo = path.join(scratch, name);
	const remote = path.join(scratch, `${name}.git`);
	fs.mkdirSync(repo);
	git(repo, "init", "-q", "-b", "main");
	commit(repo, "shared.txt", "shared");
	git(scratch, "init", "-q", "--bare", remote);
	git(repo, "remote", "add", "origin", remote);
	git(repo, "push", "-q", "origin", "main", "main:stack");
	git(repo, "fetch", "-q", "origin");
	const tree = await createWorktree(fs.realpathSync(repo), path.join(scratch, "worktrees"), name, { base: "origin/stack", branch: `feature/${name}` });
	commit(tree.path, "a.txt", "pr work");
	return { repo, tree };
}

describe("a writer that pushed to its base branch", () => {
	test("lands there by push and removes its branch", async () => {
		const { repo, tree } = await stacked("base-pushed");
		git(tree.path, "push", "-q", "origin", "HEAD:stack");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "landed", landing.reason);
		assert.equal(landing.note, "landed on origin/stack by push");
		assert.equal(git(repo, "branch", "--list", tree.branch), "");
	});

	test("removes a branch whose commits are only on the remote when nothing is left to land", async () => {
		const { repo, tree } = await stacked("base-moved");
		git(tree.path, "push", "-q", "origin", "HEAD:stack");
		git(tree.path, "branch", "-q", "--unset-upstream");
		const landing = await land({ tree: { ...tree, start: undefined }, first: done });
		assert.equal(landing.state, "landed", landing.reason);
		assert.equal(landing.note, undefined);
		assert.equal(git(repo, "branch", "--list", tree.branch), "");
	});
});
