import assert from "node:assert/strict";
import { join } from "node:path";
import { after, beforeEach, describe, mock, test } from "node:test";
import { promisify } from "node:util";
import { loadExtension, restoreMocks, useEnv, useMemoryFs } from "./helpers.ts";

const NOW = 2_000_000_000_000;
const MS_PER_SECOND = 1000;
const AGED_SECONDS = 1_577_836_800;
const WORKSPACE = "w1";
const HOUR_MS = 60 * 60 * 1000;
const NODE_DEFAULT_MAX_BUFFER = 1024 * 1024;
const GH_LIST = "pr list --state merged --base main --limit 5000 --json headRefName,headRefOid";
const LISTING_MS = 10 * 60 * 1000;
const SUBJECT_REASON = "its commit subjects are on main but its changes differ, so check it and remove it by hand";
const mergedFor = (...branches: string[]) => JSON.stringify(branches.map((headRefName) => ({ headRefName, headRefOid: `head-${headRefName.split("/").at(-1)}` })));

type Json = Record<string, any>;
type Worktree = { path: string; branch: string; head: string; dirty: boolean; reflog: number; merged: boolean; landed?: boolean; held?: boolean; conflict?: boolean; cherry?: boolean; behind?: boolean; subjects?: string; upstream?: string; tip: number };
type World = { panes: Json[]; workspaces: Json[]; worktrees: Worktree[]; mainLine: string; remote?: string; gh?: string; ps?: string; herdr: string[]; ghCalls: string[]; gitCalls: string[]; cwds: string[]; refused?: string; sources?: string; others: Record<string, Worktree[]>; removedIn: string[]; linkedTo?: string; originTip?: string; failing?: string; mainSubjects: string };

const REGISTRY = Symbol.for("pi-context.registry");
const liveForks = (...runs: Json[]) => ((globalThis as any)[REGISTRY] = { live: () => runs });

let world: World;
let statusLocks: (string | undefined)[] = [];
let gitCommands: string[] = [];
let sourceTriggers: (string | undefined)[] = [];
const memory = useMemoryFs();
const root = memory.root;

function run(command: string, args: string[], cwd?: string): string {
	const line = args.join(" ");
	if (command === "herdr") {
		world.herdr.push(line);
		if (line === "pane list") return JSON.stringify({ result: { panes: world.panes } });
		if (line === "pane current --current") return JSON.stringify({ result: { pane: { workspace_id: WORKSPACE } } });
		if (line === "workspace list") return JSON.stringify({ result: { workspaces: world.workspaces } });
		return "{}";
	}
	if (command === "ps") return world.ps ?? "";
	if (command === "lsof") return world.cwds.map((cwd) => `p1\nn${cwd}`).join("\n");
	if (command === "gh") {
		world.ghCalls.push(line);
		if (world.gh === undefined) throw new Error("gh failed");
		return world.gh;
	}
	if (command === "llm-prompts") {
		if (world.sources === undefined) throw new Error("llm-prompts failed");
		return world.sources;
	}
	if (command === "git" && (args[0] === "worktree" && args[1] === "remove" || args[0] === "branch" || args[0] === "update-ref")) {
		world.gitCalls.push(line);
		world.removedIn.push(cwd!);
		if (world.refused && line.startsWith(world.refused)) throw new Error("refused");
		if (args[1] === "remove") world.worktrees = world.worktrees.filter((w) => w.path !== args[2]);
		return "";
	}
	if (command === "git" && world.failing && line.startsWith(world.failing)) throw new Error("git failed");
	const all = () => [...world.worktrees, ...Object.values(world.others).flat()];
	const at = (head: string) => all().find((worktree) => worktree.head === head || worktree.path === head)!;
	const linked = join(root, "linked");
	if (world.linkedTo && (cwd === "." || cwd === linked)) cwd = args[1] === "--show-toplevel" ? linked : world.linkedTo;
	const repoOf = (dir: string) => Object.keys(world.others).find((repo) => dir.startsWith(repo)) ?? root;
	switch (args[0]) {
		case "rev-parse":
			if (args.includes("--git-common-dir")) return `${repoOf(cwd!)}/.git\n`;
			return args[1] === "--show-toplevel" ? (cwd === join(root, "linked") ? cwd : repoOf(cwd!)) : "ok";
		case "merge-base":
			if (args[1] === "--is-ancestor" && !at(args[2]).behind) throw new Error("not an ancestor");
			return "floor";
		case "diff":
			if (args[1] === "--name-only") return "changed.txt\n";
			if (!at(args[2]).landed) throw new Error("differs");
			return "";
		case "worktree":
			if (world.others[cwd!]) return [`worktree ${cwd}\nHEAD aaa\nbranch refs/heads/main`, ...world.others[cwd!].map((w) => `worktree ${w.path}\nHEAD ${w.head}\nbranch refs/heads/${w.branch}`)].join("\n\n");
			return [`worktree ${root}\nHEAD aaa\n${world.mainLine}`, ...world.worktrees.map((w) => `worktree ${w.path}\nHEAD ${w.head}\n${w.branch ? `branch refs/heads/${w.branch}` : "detached"}`)].join("\n\n");
		case "merge-tree":
			if (at(args[3]).conflict) throw new Error("conflict");
			return at(args[3]).held ? "main-tree\n" : "other-tree\n";
		case "remote":
			if (!world.remote) throw new Error("no origin");
			return world.remote;
		case "status":
			return at(cwd!).dirty ? " M base" : "";
		case "reflog":
			return Array(all().find((w) => `refs/heads/${w.branch}` === args.at(-1))!.reflog).fill("a").join("\n");
		case "for-each-ref":
			if (args[1] === "--format=%(upstream)") return all().find((w) => `refs/heads/${w.branch}` === args[2])!.upstream ?? "";
			if (args[1] !== "--contains") return `refs/heads/main aaa\nrefs/remotes/origin/main ${world.originTip ?? "aaa"}\n`;
			return at(args[2]).merged ? "refs/heads/main\n" : "";
		case "log":
			if (args[1] === "--right-only") {
				const own = at(args.at(-1)!.split("...")[1]);
				return own.subjects === "" ? "" : own.cherry ? "=\n=\n" : "+\n";
			}
			if (args[1] === "--reverse") return "main-later main-tree\n";
			if (args[1] === "--no-merges") return args.at(-1)!.endsWith("main") ? world.mainSubjects : (at(args.at(-1)!.split("..")[1]).subjects ?? "100 feat: own work\n");
			return String(at(cwd!).tip);
	}
	throw new Error(`unexpected ${command} ${line}`);
}

const execFile = Object.assign(() => {}, {
	[promisify.custom]: async (command: string, args: string[], options: { cwd?: string; maxBuffer?: number; env?: NodeJS.ProcessEnv }) => {
		if (command === "git" && args[0] === "status") statusLocks.push(options.env?.GIT_OPTIONAL_LOCKS);
		if (command === "git") gitCommands.push(args[0]);
		if (command === "llm-prompts") sourceTriggers.push(options.env?.LLM_PROMPTS_TRIGGER);
		const stdout = run(command, args, options.cwd);
		if (stdout.length > (options.maxBuffer ?? NODE_DEFAULT_MAX_BUFFER)) throw new RangeError("stdout maxBuffer length exceeded");
		return { stdout, stderr: "" };
	},
});

const load = () => loadExtension("pane-reaper", { agentDir: join(root, "agent"), mocks: { "node:child_process": { execFile } } });

function pane(id: string, tab: string, { cwd, workspace = "w1" }: { cwd?: string; workspace?: string } = {}): Json {
	return { pane_id: id, tab_id: tab, workspace_id: workspace, ...(cwd && { cwd }) };
}

function addWorktree(name: string, options: Partial<Worktree> & { fresh?: boolean } = {}): Worktree {
	const { fresh, ...rest } = options;
	const worktree = { path: join(root, "worktrees", name), branch: `feat/${name}`, head: `head-${name}`, dirty: false, reflog: 2, merged: true, tip: AGED_SECONDS, ...rest };
	memory.mkdir(worktree.path, fresh ? Date.now() : AGED_SECONDS * MS_PER_SECOND);
	world.worktrees.push(worktree);
	return worktree;
}

const declareWorkspace = (id: string, worktree: Worktree) => world.workspaces.push({ workspace_id: id, worktree: { checkout_path: worktree.path } });
const sweepWorktrees = async () => (await load()).module.sweepWorktrees();
const settle = () => new Promise(setImmediate);
const notices = (ext: Awaited<ReturnType<typeof load>>) => ext.ctx.notices;

function setEnv(overrides: Record<string, string | undefined> = {}) {
	for (const [name, value] of Object.entries({ HERDR_ENV: "1", ...overrides })) {
		if (value === undefined) delete process.env[name];
		else process.env[name] = value;
	}
}

async function start(ext: Awaited<ReturnType<typeof load>>, times = 1) {
	for (let i = 0; i < times; i++) {
		await ext.fire("session_start");
		await settle();
	}
	await ext.fire("session_shutdown");
}

async function command(ext: Awaited<ReturnType<typeof load>>, ...args: string[]) {
	const ctx = ext.makeCtx();
	for (const arg of args) await ext.runCommand("pane-reaper", arg, ctx);
	return ctx.notices;
}

useEnv({ PI_SUBAGENT_CHILD: undefined, HERDR_ENV: undefined });
beforeEach(() => {
	world = { panes: [], workspaces: [], worktrees: [], mainLine: "branch refs/heads/main", herdr: [], ghCalls: [], gitCalls: [], cwds: [], others: {}, removedIn: [], mainSubjects: "" };
	delete (globalThis as any)[REGISTRY];
	statusLocks = [];
	gitCommands = [];
	sourceTriggers = [];
});
after(restoreMocks);

describe("sweepWorktrees", () => {
	test("reports a merged clean worktree with a pane-less workspace as a candidate without opening or removing anything", async () => {
		const done = addWorktree("done");
		declareWorkspace("w9", done);
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => [w.path, w.branch]), [[done.path, "feat/done"]]);
		assert.deepEqual(result.kept, []);
		assert.deepEqual(world.herdr, ["pane list", "workspace list"]);
	});

	for (const [label, overrides, reason] of [
		["tracked or untracked file present", { dirty: true }, "has uncommitted or untracked files"],
		["branch has an unmerged commit", { merged: false }, "branch is not merged into main"],
		["head is detached", { branch: "" }, "head is detached"],
		["branch is main", { branch: "main" }, "branch is main"],
		["fresh branch with no commit of its own", { reflog: 1, merged: false, fresh: true }, "changed in the last 24 hours"],
		["tip committed recently", { tip: Math.floor(Date.now() / 1000) - 3600 }, "changed in the last 24 hours"],
		["directory touched recently", { fresh: true }, "changed in the last 24 hours"],
	] as const) {
		test(`keeps a worktree: ${label}`, async () => {
			const wip = addWorktree("wip", overrides);
			declareWorkspace("w9", wip);
			const result = await sweepWorktrees();
			assert.deepEqual(result.candidates, []);
			assert.deepEqual(result.kept.map((w: Json) => [w.path, w.reason]), [[wip.path, reason]]);
		});
	}

	test("runs overlapping sweeps one after the other", async () => {
		addWorktree("done");
		const { module } = await load();
		const listingsWhenFirstEnds = module.sweepWorktrees().then(() => gitCommands.filter((name) => name === "worktree").length);
		const second = module.sweepWorktrees();
		assert.equal(await listingsWhenFirstEnds, 1);
		assert.deepEqual((await second).candidates.map((w: Json) => w.branch), ["feat/done"]);
	});

	test("reads a worktree's status without taking git's optional index lock", async () => {
		addWorktree("done");
		await sweepWorktrees();
		assert.deepEqual(statusLocks, ["0"]);
	});

	test("reports a clean, idle branch with no commit of its own as a candidate", async () => {
		const empty = addWorktree("empty", { reflog: 1, merged: false });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [empty.path]);
		assert.deepEqual(result.kept, []);
	});

	for (const mainLine of ["branch refs/heads/other", "detached"]) {
		test(`judges the worktree on its own state with main checkout "${mainLine}"`, async () => {
			world.mainLine = mainLine;
			const done = addWorktree("done");
			const result = await sweepWorktrees();
			assert.deepEqual(result.candidates.map((w: Json) => w.path), [done.path]);
			assert.deepEqual(result.kept, []);
		});
	}

	for (const [label, setup, reason] of [
		["agent cwd is in a subdirectory", (busy: Worktree) => (world.panes = [pane("w1:p2", "w1:t2", { cwd: join(busy.path, "src") })]), "a pane is still inside it"],
		["a process has it as its working directory", (busy: Worktree) => (world.cwds = ["/elsewhere", join(busy.path, "src")]), "a process is still inside it"],
		["a live fork targets it", (busy: Worktree) => liveForks({ target: busy.path }), "a live fork uses it"],
		["a live writer fork works in it", (busy: Worktree) => liveForks({ tree: { path: busy.path } }), "a live fork uses it"],
		["workspace has a pane elsewhere", (busy: Worktree) => ((world.panes = [pane("w9:p1", "w9:t1", { workspace: "w9", cwd: root })]), declareWorkspace("w9", busy)), "its Herdr workspace is still open"],
	] as const) {
		test(`keeps a worktree in use: ${label}`, async () => {
			const busy = addWorktree("busy");
			setup(busy);
			const result = await sweepWorktrees();
			assert.deepEqual(result.candidates, []);
			assert.deepEqual(result.kept.map((w: Json) => [w.path, w.reason]), [[busy.path, reason]]);
		});
	}

});

describe("sweepWorktrees confirms squash merges on GitHub only", () => {
	const squashed = () => addWorktree("squashed", { merged: false });

	for (const remote of ["https://github.com/owner/repo.git", "git@github.com:owner/repo.git", "ssh://git@github.com/owner/repo.git"]) {
		test(`GitHub remote ${remote} with a merged pull request is a candidate`, async () => {
			world.remote = remote;
			world.gh = mergedFor("feat/squashed");
			const branch = squashed();
			const result = await sweepWorktrees();
			assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
			assert.deepEqual(result.kept, []);
			assert.deepEqual(world.ghCalls, [GH_LIST]);
		});
	}

	test("a pull request headed <login>/contribute/<branch> counts as merged", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("someone/contribute/feat/squashed");
		const branch = squashed();
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
	});

	test("a branch that moved on after its merged pull request is kept", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("feat/squashed");
		const branch = squashed();
		branch.head = "head-later";
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates, []);
		assert.deepEqual(result.kept.map((w: Json) => w.reason), ["branch is not merged into main"]);
	});

	test("a branch behind its merged pull request's head is a candidate", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("feat/squashed");
		const branch = addWorktree("squashed", { merged: false, behind: true, head: "head-earlier" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
	});

	for (const remote of [undefined, "https://example.com/github.com/owner/repo", "https://notgithub.com/owner/repo"]) {
		test(`other remote ${remote} never calls gh and the branch is kept unmerged`, async () => {
			world.remote = remote;
			world.gh = mergedFor("feat/squashed");
			squashed();
			const result = await sweepWorktrees();
			assert.deepEqual(result.candidates, []);
			assert.deepEqual(result.kept.map((w: Json) => w.reason), ["branch is not merged into main"]);
			assert.deepEqual(world.ghCalls, []);
		});
	}

	test("one gh call covers every worktree and matches branches locally", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("feat/a", "feat/c");
		const [a, b, c] = ["a", "b", "c"].map((name) => addWorktree(name, { merged: false }));
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [a.path, c.path]);
		assert.deepEqual(result.kept.map((w: Json) => w.path), [b.path]);
		assert.deepEqual(world.ghCalls, [GH_LIST]);
	});

	test("a merged branch is remembered across sweeps without another gh call", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("feat/squashed");
		squashed();
		const ext = await load();
		await ext.module.sweepWorktrees();
		world.gh = undefined;
		const result = await ext.module.sweepWorktrees();
		assert.equal(result.candidates.length, 1);
		assert.equal(world.ghCalls.length, 1);
	});

	test("a not-merged branch is rechecked only after an hour", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = "[]";
		squashed();
		const now = mock.method(Date, "now", () => NOW);
		const ext = await load();
		await ext.module.sweepWorktrees();
		now.mock.mockImplementation(() => NOW + HOUR_MS - 1);
		await ext.module.sweepWorktrees();
		assert.equal(world.ghCalls.length, 1);
		now.mock.mockImplementation(() => NOW + HOUR_MS);
		await ext.module.sweepWorktrees();
		assert.equal(world.ghCalls.length, 2);
	});

	test("a second sweep with nothing changed reads only each worktree's status", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = "[]";
		addWorktree("done");
		addWorktree("open", { merged: false });
		const ext = await load();
		const first = await ext.module.sweepWorktrees();
		gitCommands = [];
		const second = await ext.module.sweepWorktrees();
		assert.deepEqual(second, first);
		assert.deepEqual(gitCommands.filter((name) => !["rev-parse", "worktree", "for-each-ref"].includes(name)), ["status", "status"]);
		assert.equal(gitCommands.filter((name) => name === "for-each-ref").length, 1);
	});

	test("a branch that gains commits of its own at the same head is kept", async () => {
		const branch = addWorktree("reset", { reflog: 1, merged: false });
		const ext = await load();
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates.map((w: Json) => w.path), [branch.path]);
		branch.reflog = 3;
		assert.deepEqual((await ext.module.sweepWorktrees()).kept.map((w: Json) => [w.path, w.reason]), [[branch.path, "branch is not merged into main"]]);
	});

	test("a git call that failed is run again on the next sweep", async () => {
		const done = addWorktree("done");
		world.failing = "for-each-ref --contains";
		const ext = await load();
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates, []);
		world.failing = undefined;
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates.map((w: Json) => w.path), [done.path]);
	});

	test("a branch whose head moved is judged again at its new head", async () => {
		const branch = addWorktree("open", { merged: false });
		const ext = await load();
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates, []);
		Object.assign(branch, { head: "head-moved", merged: true });
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates.map((w: Json) => w.path), [branch.path]);
	});

	test("a main that moved rechecks an unmerged branch's content after the hour", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = "[]";
		const branch = addWorktree("open", { merged: false });
		const now = mock.method(Date, "now", () => NOW);
		const ext = await load();
		await ext.module.sweepWorktrees();
		branch.landed = true;
		now.mock.mockImplementation(() => NOW + HOUR_MS);
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates, []);
		world.originTip = "bbb";
		now.mock.mockImplementation(() => NOW + 2 * HOUR_MS);
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates.map((w: Json) => w.path), [branch.path]);
	});

	test("a gh error is not remembered as not merged and is retried only after ten minutes", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = undefined;
		addWorktree("a", { merged: false });
		addWorktree("b", { merged: false });
		const now = mock.method(Date, "now", () => NOW);
		const ext = await load();
		await ext.module.sweepWorktrees();
		assert.equal(world.ghCalls.length, 1);
		world.gh = mergedFor("feat/a");
		now.mock.mockImplementation(() => NOW + LISTING_MS - 1);
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates, []);
		assert.equal(world.ghCalls.length, 1);
		now.mock.mockImplementation(() => NOW + LISTING_MS);
		const result = await ext.module.sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.branch), ["feat/a"]);
		assert.equal(world.ghCalls.length, 2);
	});

	test("the merged pull request listing serves a new branch for ten minutes", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = "[]";
		addWorktree("a", { merged: false });
		const now = mock.method(Date, "now", () => NOW);
		const ext = await load();
		await ext.module.sweepWorktrees();
		addWorktree("b", { merged: false });
		now.mock.mockImplementation(() => NOW + LISTING_MS - 1);
		await ext.module.sweepWorktrees();
		assert.equal(world.ghCalls.length, 1);
		addWorktree("c", { merged: false });
		now.mock.mockImplementation(() => NOW + LISTING_MS);
		await ext.module.sweepWorktrees();
		assert.equal(world.ghCalls.length, 2);
	});

	test("a squash-merged branch whose files main holds as the branch has them is a candidate without gh", async () => {
		const branch = addWorktree("squashed", { merged: false, landed: true, head: "head-later" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
		assert.deepEqual(world.ghCalls, []);
	});

	test("a branch whose content a later main commit once held is a candidate without gh", async () => {
		const branch = addWorktree("held", { merged: false, held: true, head: "head-later" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
		assert.deepEqual(world.ghCalls, []);
	});

	test("a branch whose merge into each later main commit conflicts is kept", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = "[]";
		addWorktree("clash", { merged: false, conflict: true, head: "head-later" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates, []);
		assert.deepEqual(result.kept.map((w: Json) => w.reason), ["branch is not merged into main"]);
	});

	test("a branch whose every commit main holds as a cherry-pick is a candidate without diffing or gh", async () => {
		const branch = addWorktree("picked", { merged: false, cherry: true, head: "head-later" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
		assert.deepEqual(world.ghCalls, []);
	});

	test("a branch whose every commit subject a later main commit has, with no upstream, is kept and reported without gh", async () => {
		world.mainSubjects = "200 feat: own work (#12)\n";
		const branch = addWorktree("rebased", { merged: false, head: "head-later" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates, []);
		assert.deepEqual(result.kept.map((w: Json) => [w.path, w.reason]), [[branch.path, SUBJECT_REASON]]);
		assert.deepEqual(world.ghCalls, []);
	});

	test("a subject-only branch with a merged pull request at its tip is a candidate", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("feat/rebased");
		world.mainSubjects = "200 feat: own work (#12)\n";
		const branch = addWorktree("rebased", { merged: false, head: "head-rebased" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.candidates.map((w: Json) => w.path), [branch.path]);
	});

	test("a subject-only branch is rechecked after an hour and then counts a merged pull request", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = "[]";
		world.mainSubjects = "200 feat: own work (#12)\n";
		const branch = addWorktree("rebased", { merged: false, head: "head-rebased" });
		const now = mock.method(Date, "now", () => NOW);
		const ext = await load();
		assert.deepEqual((await ext.module.sweepWorktrees()).kept.map((w: Json) => w.reason), [SUBJECT_REASON]);
		world.gh = mergedFor("feat/rebased");
		now.mock.mockImplementation(() => NOW + HOUR_MS - 1);
		assert.deepEqual((await ext.module.sweepWorktrees()).kept.map((w: Json) => w.reason), [SUBJECT_REASON]);
		now.mock.mockImplementation(() => NOW + HOUR_MS);
		assert.deepEqual((await ext.module.sweepWorktrees()).candidates.map((w: Json) => w.path), [branch.path]);
	});

	test("a branch whose own range holds only merge commits is kept", async () => {
		world.mainSubjects = "200 feat: own work\n";
		addWorktree("merges", { merged: false, head: "head-later", subjects: "" });
		const result = await sweepWorktrees();
		assert.deepEqual(result.kept.map((w: Json) => w.reason), ["branch is not merged into main"]);
	});

	for (const [label, mainSubjects, options] of [
		["a subject main lacks", "200 feat: other work\n", {}],
		["a main commit older than the branch's", "50 feat: own work\n", {}],
		["an upstream", "200 feat: own work\n", { upstream: "refs/remotes/origin/feat/rebased" }],
	] as const) {
		test(`a branch with matching subjects is kept with ${label}`, async () => {
			world.mainSubjects = mainSubjects;
			addWorktree("rebased", { merged: false, head: "head-later", ...options });
			const result = await sweepWorktrees();
			assert.deepEqual(result.kept.map((w: Json) => w.reason), ["branch is not merged into main"]);
		});
	}

	for (const [label, gh] of [["no merged pull request", "[]"], ["gh fails", undefined]] as const) {
		test(`GitHub branch is kept: ${label}`, async () => {
			world.remote = "https://github.com/owner/repo";
			world.gh = gh;
			squashed();
			const result = await sweepWorktrees();
			assert.deepEqual(result.candidates, []);
			assert.deepEqual(result.kept.map((w: Json) => w.reason), ["branch is not merged into main"]);
		});
	}
});

describe("session start", () => {
	for (const [label, env, config] of [
		["in a subagent", { PI_SUBAGENT_CHILD: "1" }, undefined],
		["outside Herdr", { HERDR_ENV: undefined }, undefined],
		["when disabled", {}, '{"enabled": false}'],
	] as const) {
		test(`does not sweep ${label}`, async () => {
			setEnv(env);
			if (config) memory.write(join(root, "agent/pane-reaper.json"), config);
			await start(await load());
			assert.deepEqual(world.herdr, []);
		});
	}

	test("removes a candidate once and reports the kept worktrees once per session", async () => {
		setEnv();
		addWorktree("wip", { merged: false });
		const settling = addWorktree("settling", { fresh: true });
		declareWorkspace("w9", settling);
		const ext = await load();
		await start(ext, 2);
		memory.touch(settling.path, AGED_SECONDS * MS_PER_SECOND);
		await start(ext, 2);
		assert.deepEqual(notices(ext).map(([text]) => text), [
			"pane-reaper kept 2 worktrees (see /pane-reaper)",
			"pane-reaper removed 1 worktree, kept 1 (see /pane-reaper)",
		]);
	});

	test("sweeps the worktrees of every prompt source repository and removes them there", async () => {
		setEnv();
		const other = join(root, "other");
		world.sources = `rules:\n  ${join(other, "rules", "a.md")}\n  ${join(root, "rules", "b.md")}\n`;
		const done = addWorktree("done");
		world.worktrees = [];
		world.others[other] = [done];
		await start(await load());
		assert.ok(world.gitCalls.includes(`worktree remove ${done.path}`));
		assert.deepEqual([...new Set(world.removedIn)], [other]);
		assert.deepEqual(sourceTriggers, ["hook"]);
	});

	test("sweeps a source repository once when the session runs in one of its linked worktrees", async () => {
		setEnv();
		const other = join(root, "other");
		world.sources = `rules:\n  ${join(other, "rules", "a.md")}\n`;
		world.linkedTo = other;
		const done = addWorktree("done");
		world.worktrees = [];
		world.others[other] = [done];
		await start(await load());
		assert.equal(world.gitCalls.filter((call) => call === `worktree remove ${done.path}`).length, 1);
	});
});

describe("/pane-reaper", () => {
	test("check now says when there is nothing to report", async () => {
		assert.deepEqual(await command(await load(), ""), [["pane-reaper: nothing to report", "info"]]);
	});

	test("check now removes a finished worktree and its branch, and lists the kept ones", async () => {
		const done = addWorktree("done");
		const wip = addWorktree("wip", { merged: false });
		declareWorkspace("w9", done);
		const result = await command(await load(), "");
		assert.deepEqual(world.gitCalls, [`worktree remove ${done.path}`, "update-ref -d refs/heads/feat/done head-done"]);
		assert.deepEqual(result.map(([, level]) => level), ["info", "info"]);
		assert.equal(result[0][0], `pane-reaper removed worktree ${done.path} (feat/done): merged into main and clean`);
		assert.match(result[1][0], new RegExp(`${wip.path}.*not merged`));
	});

	test("check now keeps the worktree of a branch landed only by its commit subjects", async () => {
		world.mainSubjects = "200 feat: own work\n";
		addWorktree("rebased", { merged: false, head: "head-later" });
		await command(await load(), "");
		assert.deepEqual(world.gitCalls, []);
	});

	test("check now reports a worktree git refuses to remove", async () => {
		const done = addWorktree("done");
		world.refused = "worktree remove";
		const result = await command(await load(), "");
		assert.deepEqual(world.gitCalls, [`worktree remove ${done.path}`]);
		assert.deepEqual(result, [[`pane-reaper could not remove worktree ${done.path} (feat/done): Error: refused`, "warning"]]);
	});

	test("check now deletes a squash-merged branch only at its merged pull request head", async () => {
		world.remote = "https://github.com/owner/repo";
		world.gh = mergedFor("feat/squashed");
		const squashed = addWorktree("squashed", { merged: false });
		const result = await command(await load(), "");
		assert.deepEqual(world.gitCalls, [`worktree remove ${squashed.path}`, "update-ref -d refs/heads/feat/squashed head-squashed"]);
		assert.deepEqual(result, [[`pane-reaper removed worktree ${squashed.path} (feat/squashed): merged into main and clean`, "info"]]);
	});

	test("a sweep that removes several worktrees adds one notice and /pane-reaper lists the details", async () => {
		setEnv();
		const first = addWorktree("first");
		addWorktree("second");
		addWorktree("wip", { merged: false });
		world.refused = "update-ref -d refs/heads/feat/second";
		const ext = await load();
		await start(ext);
		assert.deepEqual(notices(ext).map(([text]) => text), ["pane-reaper removed 2 worktrees, kept 1 (see /pane-reaper)"]);
		const details = (await command(ext, "")).map(([text]) => text);
		assert.equal(details[0], `pane-reaper removed worktree ${first.path} (feat/first): merged into main and clean`);
		assert.match(details[1], /Kept the branch: Error: refused/);
		assert.equal(details.length, 3);
	});

	test("check now reports the branch git refuses to delete", async () => {
		const done = addWorktree("done");
		world.refused = "update-ref";
		const result = await command(await load(), "");
		assert.deepEqual(result, [[`pane-reaper removed worktree ${done.path} (feat/done): merged into main and clean. Kept the branch: Error: refused`, "warning"]]);
	});

	test("on and off rewrite the config keeping other keys", async () => {
		const file = join(root, "agent/pane-reaper.json");
		memory.write(file, '{"intervalSeconds": 60}');
		const ext = await load();
		await command(ext, "off");
		assert.deepEqual(JSON.parse(memory.read(file)), { intervalSeconds: 60, enabled: false });
		await command(ext, "on");
		assert.deepEqual(JSON.parse(memory.read(file)), { intervalSeconds: 60, enabled: true });
	});
});

test("config interval is clamped", async () => {
	const { readConfig } = (await load()).module;
	const file = join(root, "pane-reaper.json");
	memory.write(file, JSON.stringify({ enabled: false, intervalSeconds: 1 }));
	assert.deepEqual(readConfig(file), { enabled: false, intervalSeconds: 10 });
});

test("a marked agent process whose pane is dead in this workspace is killed", async () => {
	const orphan = { pid: 445, uid: 501, ppid: 1, pgid: 4000, state: "S", cpuPercent: 0, cpuSeconds: 1, started: "Wed Oct 14 09:55:00 2026", command: "/usr/bin/some-mcp-server --stdio" };
	const deps = {
		list: async () => [orphan],
		recheck: async () => orphan,
		kill: () => {},
		marker: async () => ({ agent: true, paneId: "w1:p1" }),
		livePaneIds: async () => ["w1:p2"],
	};
	const result = await (await load()).module.sweepOrphans({ selfPids: [9000], uid: 501, workspaceId: WORKSPACE }, deps);
	assert.deepEqual(result.killed.map((killed: Json) => killed.proc.pid), [445]);
});

test("a process list larger than the default exec buffer is still read", async () => {
	world.panes = [pane("p1", "t1")];
	const line = "  445   999     1   445 Ss    0.0 0:00.01 Mon Jan  1 00:00:00 2024 node idle\n";
	world.ps = line.repeat(Math.ceil(NODE_DEFAULT_MAX_BUFFER / line.length) + 1);
	const result = await (await load()).module.sweepOrphans({ selfPids: [9000], uid: 501, workspaceId: WORKSPACE });
	assert.deepEqual(result.killed, []);
});
