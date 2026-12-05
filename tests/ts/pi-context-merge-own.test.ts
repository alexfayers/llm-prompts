import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { describe, test } from "node:test";
import { createWorktree, land, restoreWorktree, resumeWorktree } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/merge.ts";
import { commit, done, git, newRepo, scratch } from "./merge-helpers.ts";

describe("a writer that starts its own branch from a base ref", () => {
	function originRepo(name: string) {
		const repo = newRepo();
		const remote = path.join(scratch, `${name}.git`);
		git(scratch, "init", "-q", "--bare", remote);
		git(repo, "remote", "add", "origin", remote);
		git(repo, "push", "-q", "origin", "main");
		git(repo, "fetch", "-q", "origin");
		commit(repo, "local.txt", "1", "local only");
		return repo;
	}
	const own = (repo: string, name: string) => createWorktree(repo, path.join(scratch, "worktrees"), name, { base: "origin/main", branch: "feature/own" });

	test("starts on the named branch from the base, not the current branch", async () => {
		const repo = originRepo("start");
		const tree = await own(repo, "own-start");
		assert.equal(tree.branch, "feature/own");
		assert.equal(git(tree.path, "symbolic-ref", "--short", "HEAD"), "feature/own");
		assert.equal(git(tree.path, "rev-parse", "HEAD"), git(repo, "rev-parse", "origin/main"));
	});

	test("lands by the branch push without escalating", async () => {
		const repo = originRepo("pushed");
		const tree = await own(repo, "own-pushed");
		commit(tree.path, "a.txt", "1", "pr work");
		git(tree.path, "push", "-q", "origin", "HEAD");
		const before = git(repo, "rev-parse", "HEAD");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "landed");
		assert.match(landing.note ?? "", /landed on origin\/feature\/own by push/);
		assert.equal(git(repo, "rev-parse", "HEAD"), before);
	});

	async function stacked(name: string) {
		const repo = originRepo(name);
		git(repo, "push", "-q", "origin", "main:stack");
		git(repo, "fetch", "-q", "origin");
		const tree = await createWorktree(repo, path.join(scratch, "worktrees"), `own-${name}`, { base: "origin/stack", branch: "feature/own" });
		commit(tree.path, "a.txt", "1", "pr work");
		return { repo, tree };
	}

	test("lands by the branch push when a merge deleted the base branch on the remote", async () => {
		const { repo, tree } = await stacked("base-gone");
		git(tree.path, "push", "-q", "origin", "HEAD");
		git(repo, "push", "-q", "origin", "--delete", "stack");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "landed", landing.reason);
		assert.match(landing.note ?? "", /landed on origin\/feature\/own by push/);
	});

	test("lands by push to its base and removes the branch", async () => {
		const { repo, tree } = await stacked("base-pushed");
		git(tree.path, "push", "-q", "origin", "HEAD:stack");
		const sha = git(tree.path, "rev-parse", "HEAD");
		assert.deepEqual(await land({ tree, first: done }), { state: "landed", sha, note: "landed on origin/stack by push" });
		assert.equal(git(repo, "branch", "--list", tree.branch), "");
	});

	test("removes a branch whose commits are only on the remote when nothing is left to land", async () => {
		const { repo, tree } = await stacked("base-moved");
		git(tree.path, "push", "-q", "origin", "HEAD:stack");
		git(tree.path, "branch", "-q", "--unset-upstream");
		assert.deepEqual(await land({ tree: { ...tree, start: undefined }, first: done }), { state: "landed", note: undefined });
		assert.equal(git(repo, "branch", "--list", tree.branch), "");
	});

	test("keeps a worktree with untracked files when nothing is left to land", async () => {
		const repo = originRepo("untracked");
		const tree = await own(repo, "own-untracked");
		fs.writeFileSync(path.join(tree.path, "notes.txt"), "keep me");
		assert.deepEqual(await land({ tree, first: done }), { state: "landed", note: `kept: untracked files: worktree kept at ${tree.path} on branch ${tree.branch}` });
		assert.equal(fs.readFileSync(path.join(tree.path, "notes.txt"), "utf8"), "keep me");
		assert.notEqual(git(repo, "branch", "--list", tree.branch), "");
	});

	test("lands a pushed branch it switched to when its own branch holds a patch main already has", async () => {
		const repo = originRepo("squashed");
		const tree = await own(repo, "own-squashed");
		commit(tree.path, "a.txt", "1", "pr work");
		git(tree.path, "switch", "-q", "-c", "squashed", "origin/main");
		git(tree.path, "cherry-pick", "feature/own");
		git(tree.path, "commit", "-q", "--amend", "-m", "pr work (#1)");
		git(tree.path, "push", "-q", "origin", "HEAD:main");
		git(tree.path, "switch", "-q", "-c", "feature/other", "origin/main");
		commit(tree.path, "b.txt", "1", "other work");
		git(tree.path, "push", "-q", "origin", "HEAD");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "landed", landing.reason);
		assert.equal(landing.note, "landed on origin/feature/other by push");
		assert.equal(git(repo, "branch", "--list", "feature/own"), "");
	});

	test("escalates and keeps the work when the base branch was deleted on the remote and the branch was not pushed", async () => {
		const { repo, tree } = await stacked("base-gone-unpushed");
		git(repo, "push", "-q", "origin", "--delete", "stack");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "escalated");
		assert.match(landing.reason ?? "", /feature\/own was not pushed/);
		assert.equal(landing.removed, false);
		assert.ok(fs.existsSync(tree.path));
		assert.equal(git(repo, "rev-parse", "--verify", "--quiet", "refs/heads/feature/own"), git(tree.path, "rev-parse", "HEAD"));
	});

	test("escalates and keeps the work when the branch was not pushed", async () => {
		const repo = originRepo("unpushed");
		const tree = await own(repo, "own-unpushed");
		commit(tree.path, "a.txt", "1", "pr work");
		const before = git(repo, "rev-parse", "HEAD");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "escalated");
		assert.match(landing.reason ?? "", /feature\/own was not pushed/);
		assert.equal(git(repo, "rev-parse", "HEAD"), before);
		assert.ok(fs.existsSync(tree.path));
	});

	test("pushes with a plain git push", async () => {
		const repo = originRepo("plain");
		const tree = await own(repo, "own-plain");
		commit(tree.path, "a.txt", "1", "pr work");
		git(tree.path, "-c", "push.default=simple", "push", "-q");
		assert.equal(git(repo, "rev-parse", "origin/feature/own"), git(tree.path, "rev-parse", "HEAD"));
	});

	test("fetches the base and refuses a branch that exists on origin", async () => {
		const repo = originRepo("fetch");
		const other = path.join(scratch, "fetch-other");
		git(scratch, "clone", "-q", "-b", "main", path.join(scratch, "fetch.git"), other);
		commit(other, "up.txt", "1", "upstream moved");
		git(other, "push", "-q", "origin", "HEAD:main");
		const tree = await own(repo, "own-fetch");
		assert.equal(git(tree.path, "rev-parse", "HEAD"), git(other, "rev-parse", "HEAD"));
		git(other, "push", "-q", "origin", "HEAD:feature/taken");
		await assert.rejects(createWorktree(repo, path.join(scratch, "worktrees"), "own-taken", { base: "origin/main", branch: "feature/taken" }), /feature\/taken/);
	});

	test("continues a branch that exists on origin and lands by a force-push to it", async () => {
		const repo = originRepo("existing");
		git(repo, "push", "-q", "origin", "HEAD:feature/pr");
		const tree = await createWorktree(repo, path.join(scratch, "worktrees"), "own-existing", { branch: "feature/pr" });
		assert.equal(git(tree.path, "rev-parse", "HEAD"), git(repo, "rev-parse", "origin/feature/pr"));
		git(tree.path, "reset", "-q", "--hard", "HEAD~1");
		commit(tree.path, "a.txt", "1", "rewritten");
		git(tree.path, "push", "-q", "--force-with-lease");
		const landing = await land({ tree, first: done });
		assert.equal(landing.state, "landed", landing.reason);
		assert.equal(git(repo, "rev-parse", "origin/feature/pr"), landing.sha);
	});

	test("a restored worktree continues from the pushed branch", async () => {
		const repo = originRepo("restore");
		const tree = await own(repo, "own-restore");
		commit(tree.path, "a.txt", "1", "pr work");
		git(tree.path, "push", "-q");
		assert.equal((await land({ tree, first: done })).state, "landed");
		await restoreWorktree(tree);
		assert.equal(git(tree.path, "rev-parse", "HEAD"), git(repo, "rev-parse", "origin/feature/own"));
	});

	test("a continued run resumes on the pushed branch and pushes again as a fast-forward", async () => {
		const repo = originRepo("resume");
		const root = path.join(scratch, "worktrees");
		const first = await own(repo, "own-resume");
		commit(first.path, "a.txt", "1", "first round");
		git(first.path, "push", "-q");
		assert.equal((await land({ tree: first, first: done })).state, "landed");
		assert.ok(!fs.existsSync(first.path));
		const tree = await resumeWorktree(first, root, "own-resume");
		assert.equal(git(tree.path, "rev-parse", "HEAD"), git(repo, "rev-parse", "origin/feature/own"));
		commit(tree.path, "b.txt", "1", "fix round");
		git(tree.path, "push", "-q");
		assert.equal(git(repo, "rev-parse", "origin/feature/own"), git(tree.path, "rev-parse", "HEAD"));
		assert.equal((await land({ tree, first: done })).state, "landed");
	});

	test("a continued run keeps the unpushed commits of a kept worktree", async () => {
		const repo = originRepo("kept");
		const first = await own(repo, "own-kept");
		commit(first.path, "a.txt", "1", "unpushed");
		assert.equal((await land({ tree: first, first: done })).state, "escalated");
		const tree = await resumeWorktree(first, path.join(scratch, "worktrees"), "own-kept");
		assert.equal(tree.path, first.path);
		assert.equal(git(tree.path, "log", "-1", "--format=%s"), "unpushed");
	});

	test("a worktree restored on a new branch pushes with a plain git push", async () => {
		const repo = originRepo("restore-new");
		const tree = await own(repo, "own-restore-new");
		assert.equal((await land({ tree, first: { type: "fork-blocked", reason: "needs input" } })).removed, true);
		await restoreWorktree(tree);
		commit(tree.path, "a.txt", "1", "pr work");
		git(tree.path, "-c", "push.default=simple", "push", "-q");
		assert.equal(git(repo, "rev-parse", "origin/feature/own"), git(tree.path, "rev-parse", "HEAD"));
	});

	test("takes a free directory when an old worktree of the same name is left", async () => {
		const repo = originRepo("dir-left");
		const first = await own(repo, "own-dir-left");
		const tree = await createWorktree(repo, path.join(scratch, "worktrees"), "own-dir-left", { base: "origin/main", branch: "feature/second" });
		assert.equal(tree.path, `${first.path}-2`);
		assert.equal(git(tree.path, "symbolic-ref", "--short", "HEAD"), "feature/second");
	});

	test("deletes the new branch when the worktree cannot be added", async () => {
		const repo = originRepo("add-fails");
		const root = path.join(scratch, "root-is-a-file");
		fs.writeFileSync(root, "");
		await assert.rejects(createWorktree(repo, root, "own-add-fails", { base: "origin/main", branch: "feature/own" }));
		assert.equal(git(repo, "branch", "--list", "feature/own"), "");
	});

	test("reuses a kept local branch that the base contains", async () => {
		const repo = originRepo("kept-branch");
		git(repo, "branch", "feature/own", "origin/main");
		git(repo, "push", "-q", "origin", "main");
		const tree = await own(repo, "own-kept-branch");
		assert.equal(git(tree.path, "rev-parse", "HEAD"), git(repo, "rev-parse", "origin/main"));
	});

	test("names a kept local branch with commits the base lacks and leaves it alone", async () => {
		const repo = originRepo("kept-ahead");
		git(repo, "branch", "feature/own");
		const tip = git(repo, "rev-parse", "feature/own");
		await assert.rejects(own(repo, "own-kept-ahead"), /local branch feature\/own has commits/);
		assert.equal(git(repo, "rev-parse", "feature/own"), tip);
	});

	test("rejects a base without a branch", async () => {
		await assert.rejects(createWorktree(originRepo("nobranch"), path.join(scratch, "worktrees"), "own-nobranch", { base: "origin/main" }), /branch/);
	});
});
