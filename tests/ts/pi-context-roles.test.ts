import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, describe, test } from "node:test";
import { loadExtension, useEnv } from "./helpers.ts";
import { ROLES, checkReadMcp, decide, forwardCall, readOnlyMcp, rewriteForWorktree, withReadMcp } from "../../src/llm_prompts/prompts/pi/extensions/pi-context/roles.ts";

describe("decide", () => {
	test("a reader reads but may not edit, write or fork", () => {
		assert.equal(decide(ROLES.reader, "read", { path: "a.ts" }), undefined);
		assert.equal(decide(ROLES.reader, "codemode", { code: "1" }), undefined);
		assert.deepEqual(decide(ROLES.reader, "edit", { path: "a.ts" }), { block: true, reason: "role reader may not use edit" });
		assert.match(decide(ROLES.reader, "fork", {})?.reason ?? "", /may not use fork/);
	});

	test("readers and writers may compact and consult", () => {
		for (const role of [ROLES.reader, ROLES.writer]) for (const tool of ["compact_now", "consult"]) assert.equal(decide(role, tool, {}, "/wt"), undefined);
	});

	test("only a team may fork, and its fork tools are the only ones a role adds to a writer", () => {
		for (const tool of ["fork", "fork_resume", "fork_cancel", "fork_steer"]) {
			assert.equal(decide(ROLES.team, tool, {}, "/wt", "/repo"), undefined);
			assert.match(decide(ROLES.writer, tool, {})?.reason ?? "", /may not use fork/);
		}
		assert.deepEqual(ROLES.team.tools.filter((tool) => !ROLES.writer.tools.includes(tool)), ["fork", "fork_resume", "fork_cancel", "fork_steer"]);
		assert.equal(ROLES.team.writes, true);
	});

	test("a writer may use every tool main has but fork, asks and ask_user", () => {
		for (const tool of ["sleep", "tower_do_patch", "reload_now", "some_extension_tool"]) assert.equal(decide(ROLES.writer, tool, {}, "/wt"), undefined);
		for (const tool of ["asks", "ask_user", "fork"]) assert.equal(decide(ROLES.writer, tool, {}, "/wt")?.block, true);
	});

	test("MCP tools follow the role's allowlist, including nested calls", () => {
		assert.equal(decide(ROLES.reader, "mcp__memory__search_nodes", {}), undefined);
		assert.match(decide(ROLES.reader, "mcp__memory__create_entities", {})?.reason ?? "", /may not use mcp__memory__create_entities/);
		assert.match(decide(ROLES.reader, "tower_do", {})?.reason ?? "", /may not use tower_do/);
	});

	test("a writer or team may call every MCP tool main can, with any arguments", () => {
		for (const role of [ROLES.writer, ROLES.team]) {
			assert.equal(decide(role, "mcp__memory__create_entities", {}), undefined);
			assert.equal(decide(role, "mcp__posthog__exec", { command: "call dashboard-update {}" }), undefined);
			assert.equal(decide(role, "mcp__reviews__ReviewReadActions", { action: "get-cr-info" }), undefined);
		}
	});

	test("readOnlyMcp adds a tool with the word read in its name, but never one with write in it", () => {
		const tools = [
			{ name: "mcp__chat__create_thread" },
			{ name: "mcp__sheets__delete_spreadsheet" },
			{ name: "mcp__mail__mark_read" },
			{ name: "mcp__mail__mark_as_read" },
			{ name: "mcp__mail__set_read_status" },
			{ name: "mcp__mail__ReadAndSend" },
			{ name: "mcp__mail__move_read" },
			{ name: "mcp__mail__archive_read" },
			{ name: "mcp__mail__clear_read" },
			{ name: "mcp__mail__reset_read" },
			{ name: "mcp__mail__toggle_read" },
			{ name: "mcp__mail__save_read" },
			{ name: "mcp__mail__upsert_read" },
			{ name: "mcp__mail__patch_read" },
			{ name: "mcp__mail__modify_read" },
			{ name: "mcp__mail__submit_read" },
			{ name: "mcp__reviews__ReviewReadActions" },
			{ name: "mcp__builder__GetPipelineHealth" },
			{ name: "mcp__builder__GetPipelineDetails" },
			{ name: "mcp__builder__SearchSoftwareRecommendations" },
			{ name: "mcp__builder__CodeReviewReadActions" },
			{ name: "mcp__builder__TicketingReadActions" },
			{ name: "mcp__builder__SimSearchIssues" },
			{ name: "mcp__builder__GetAndDeleteThing" },
			{ name: "mcp__builder__StartSearch" },
			{ name: "mcp__builder__RunListJob" },
			{ name: "mcp__builder__ApproveAndList" },
			{ name: "mcp__builder__GetOrStartBuild" },
			{ name: "mcp__builder__get_or_create" },
			{ name: "mcp__builder__ReadRemoteTestRun" },
			{ name: "mcp__builder__ReadInternalWebsites" },
			{ name: "mcp__aws__email_search" },
			{ name: "mcp__starforge__starforge_list_tools" },
			{ name: "mcp__slack__get_messages" },
			{ name: "mcp__builder__CodeReviewWriteActions" },
			{ name: "mcp__caps__READ_logs" },
			{ name: "mcp__caps__v2Read" },
			{ name: "mcp__caps__XMLRead" },
			{ name: "mcp__caps__read-file" },
			{ name: "mcp__reviews__ReviewWriteActions" },
			{ name: "mcp__docs__readwrite" },
			{ name: "mcp__docs__write_page", annotations: { readOnlyHint: true } },
			{ name: "mcp__docs__read_page", annotations: { readOnlyHint: false } },
		];
		assert.deepEqual(readOnlyMcp(ROLES.reader, tools), ["mcp__reviews__ReviewReadActions", "mcp__builder__GetPipelineHealth", "mcp__builder__GetPipelineDetails", "mcp__builder__SearchSoftwareRecommendations", "mcp__builder__CodeReviewReadActions", "mcp__builder__TicketingReadActions", "mcp__builder__SimSearchIssues", "mcp__builder__ReadRemoteTestRun", "mcp__builder__ReadInternalWebsites", "mcp__aws__email_search", "mcp__starforge__starforge_list_tools", "mcp__slack__get_messages", "mcp__caps__READ_logs", "mcp__caps__v2Read", "mcp__caps__XMLRead", "mcp__caps__read-file"].map((tool) => ({ tool })));
		const reader = withReadMcp(ROLES.reader, [{ tool: "mcp__docs__write_page" }]);
		assert.equal(decide(reader, "mcp__docs__write_page", {}), undefined);
	});

	test("readOnlyMcp adds the read-only tools of MCP servers that no glob names, except the tools the readMcp setting names", () => {
		const tools = [
			{ name: "mcp__analytics__exec", annotations: { readOnlyHint: true } },
			{ name: "mcp__chat__post", annotations: { readOnlyHint: false } },
			{ name: "mcp__chat__list_channels" },
			{ name: "mcp__chat__get_x", annotations: { readOnlyHint: false } },
			{ name: "mcp__chat__delete" },
			{ name: "mcp__memory__create_entities", annotations: { readOnlyHint: true } },
			{ name: "mcp__named__run", annotations: { readOnlyHint: true } },
			{ name: "mcp__named__list_items" },
			{ name: "read" },
		];
		const role = withReadMcp(ROLES.reader, [{ tool: "mcp__named__list_*" }]);
		assert.deepEqual(readOnlyMcp(role, tools), [{ tool: "mcp__analytics__exec" }, { tool: "mcp__chat__list_channels" }, { tool: "mcp__named__run" }]);
		const reader = withReadMcp(ROLES.reader, readOnlyMcp(ROLES.reader, tools));
		assert.equal(decide(reader, "mcp__analytics__exec", {}), undefined);
		assert.match(decide(reader, "mcp__chat__post", {})?.reason ?? "", /may not use mcp__chat__post/);
	});

	test("the readMcp setting adds MCP tools whose argsMatch passes", () => {
		const role = withReadMcp(ROLES.reader, [{ tool: "mcp__demo__exec", argsMatch: { command: "read .*" } }, { tool: "mcp__demo__list_*" }, { tool: "mcp__memory__search_nodes", argsMatch: { query: "x" } }, { tool: "edit" }]);
		assert.equal(decide(role, "mcp__demo__exec", { command: "read x" }), undefined);
		assert.equal(decide(role, "mcp__demo__list_items", { page: 2 }), undefined);
		assert.equal(decide(role, "mcp__memory__search_nodes", { query: "y" }), undefined);
		for (const input of [{ command: "write x" }, { command: "unread x" }, { command: "read x\n" }, {}, { command: 1 }]) assert.deepEqual(decide(role, "mcp__demo__exec", input), { block: true, reason: "role reader may call mcp__demo__exec only with arguments the llmPrompts.forks.readMcp setting allows" });
		assert.match(decide(role, "mcp__demo__write", {})?.reason ?? "", /may not use mcp__demo__write/);
		assert.match(decide(role, "edit", {})?.reason ?? "", /may not use edit/);
		assert.match(decide(ROLES.reader, "mcp__demo__exec", { command: "read x" })?.reason ?? "", /may not use mcp__demo__exec/);
	});

	test("a reader's MCP globs never allow a tool with write in its name, unless readMcp names it", () => {
		assert.equal(decide(ROLES.reader, "mcp__semble__search", {}), undefined);
		assert.match(decide(ROLES.reader, "mcp__semble__write_index", {})?.reason ?? "", /may not use mcp__semble__write_index/);
		assert.equal(decide(withReadMcp(ROLES.reader, [{ tool: "mcp__semble__write_index" }]), "mcp__semble__write_index", {}), undefined);
		assert.equal(decide(ROLES.writer, "mcp__semble__write_index", {}, "/wt"), undefined);
	});

	test("a writer's readMcp argsMatch does not limit its MCP calls", () => {
		const writer = withReadMcp(ROLES.writer, [{ tool: "mcp__demo__exec", argsMatch: { command: "read .*" } }]);
		assert.equal(decide(writer, "mcp__demo__exec", { command: "write x" }, "/wt"), undefined);
	});

	test("checkReadMcp keeps the valid readMcp entries and returns the rest as dropped", () => {
		const good = { tool: "mcp__demo__exec", argsMatch: { command: "read .*" } };
		const bad = [{ tool: "mcp__demo__a", argsMatch: { command: "(" } }, { tool: 1 }, { tool: "mcp__demo__b", argsMatch: { command: 1 } }, null];
		assert.deepEqual(checkReadMcp([good, ...bad]), { valid: [good], dropped: bad });
		assert.deepEqual(checkReadMcp({ tool: "mcp__demo__exec" }), { valid: [], dropped: [{ tool: "mcp__demo__exec" }] });
		assert.deepEqual(checkReadMcp(undefined), { valid: [], dropped: [] });
	});

	test("a writer may edit and write only inside its worktree", () => {
		const wt = "/wt/a";
		assert.equal(decide(ROLES.writer, "edit", { path: "/wt/a/src/x.ts" }, wt), undefined);
		assert.equal(decide(ROLES.writer, "write", { file_path: "/wt/a" }, wt), undefined);
		assert.match(decide(ROLES.writer, "write", { path: "/main/x.ts" }, wt)?.reason ?? "", /only inside \/wt\/a/);
		assert.match(decide(ROLES.writer, "edit", { path: "/wt/a/../b/x.ts" }, wt)?.reason ?? "", /only inside/);
		assert.match(decide(ROLES.writer, "edit", { path: "/wt/ab/x.ts" }, wt)?.reason ?? "", /only inside/);
	});

	test("a writer may not reach outside its worktree through ~", () => {
		for (const target of ["~/x.ts", "~", "~/../x.ts"]) {
			assert.match(decide(ROLES.writer, "edit", { path: target }, "/wt/a")?.reason ?? "", /only inside/);
		}
		assert.equal(decide(ROLES.writer, "edit", { path: "~/wt/x.ts" }, path.join(os.homedir(), "wt")), undefined);
	});
});

describe("rewriteForWorktree", () => {
	const wt = "/wt/a";
	const main = "/main";
	const rewrite = (toolName: string, input: Record<string, unknown>) => (rewriteForWorktree(toolName, input, wt, main), input);

	test("bash runs in the worktree and main paths in the command point at it", () => {
		assert.equal(rewrite("bash", { command: "cat /main/src/x.ts && ls /mainly /main" }).command, "cd '/wt/a' && cat /wt/a/src/x.ts && ls /mainly /wt/a");
		const again = rewrite("bash", { command: "cd '/wt/a' && ls" });
		assert.equal(again.command, "cd '/wt/a' && ls");
	});

	test("file paths move to the worktree and relative ones resolve against it", () => {
		assert.equal(rewrite("edit", { path: "/main/src/x.ts" }).path, "/wt/a/src/x.ts");
		assert.equal(rewrite("read", { file_path: "src/x.ts" }).file_path, "/wt/a/src/x.ts");
		assert.equal(rewrite("grep", { cwd: "/main" }).cwd, "/wt/a");
		assert.equal(rewrite("write", { path: "/elsewhere/x" }).path, "/elsewhere/x");
		assert.equal(decide(ROLES.writer, "write", rewrite("write", { path: "/main/x" }), wt), undefined);
	});

	test("~ paths resolve against the home directory before they are remapped", () => {
		const home = path.join(os.homedir(), "proj");
		const input = { path: "~/proj/src/x.ts" };
		rewriteForWorktree("edit", input, wt, home);
		assert.equal(input.path, "/wt/a/src/x.ts");
		const outside = { path: "~/other.ts" };
		rewriteForWorktree("write", outside, wt, home);
		assert.equal(outside.path, path.join(os.homedir(), "other.ts"));
		assert.match(decide(ROLES.writer, "write", outside, wt)?.reason ?? "", /only inside/);
	});

	test("a worktree under the main directory is not remapped twice", () => {
		const input = { command: "ls /main/.wt/a/x /main/y" };
		rewriteForWorktree("bash", input, "/main/.wt/a", main);
		assert.equal(input.command, "cd '/main/.wt/a' && ls /main/.wt/a/x /main/.wt/a/y");
	});

	test("the target of an ln command keeps naming the main checkout", () => {
		assert.equal(rewrite("bash", { command: "ln -s /main/node_modules node_modules && ln -sf /main/a /main/b" }).command, "cd '/wt/a' && ln -s /main/node_modules node_modules && ln -sf /main/a /wt/a/b");
	});

	test("bash remaps ~, $HOME and symlink aliases of the main directory", () => {
		const home = path.join(os.homedir(), "proj");
		const input = { command: "ls ~/proj/a $HOME/proj ${HOME}/proj/b ~/proj2 ~/projx/c" };
		rewriteForWorktree("bash", input, wt, home);
		assert.equal(input.command, "cd '/wt/a' && ls /wt/a/a /wt/a /wt/a/b ~/proj2 ~/projx/c");
		const real = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-alias-")));
		const link = `${real}-link`;
		fs.symlinkSync(real, link);
		const viaReal = { command: `cat ${real}/x ${link}/y` };
		rewriteForWorktree("bash", viaReal, wt, link);
		const edit = { path: `${real}/z` };
		rewriteForWorktree("edit", edit, wt, link);
		fs.rmSync(link);
		fs.rmSync(real, { recursive: true });
		assert.equal(viaReal.command, "cd '/wt/a' && cat /wt/a/x /wt/a/y");
		assert.equal(edit.path, "/wt/a/z");
	});

	test("the process tool starts inside the worktree, with a main directory remapped into it", () => {
		assert.equal(rewrite("process", { action: "start", command: "ls" }).cwd, "/wt/a");
		assert.equal(rewrite("process", { action: "start", command: "ls", cwd: "/main/sub" }).cwd, "/wt/a/sub");
		assert.equal(rewrite("process", { action: "start", command: "cat /main/x" }).command, "cat /wt/a/x");
		assert.equal(rewrite("process", { action: "list" }).cwd, undefined);
	});
});

describe("child mode", () => {
	const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-roles-"));
	after(() => fs.rmSync(dir, { recursive: true }));
	const handshake = (data: unknown) => {
		const file = path.join(dir, `h${fs.readdirSync(dir).length}.json`);
		fs.writeFileSync(file, typeof data === "string" ? data : JSON.stringify(data));
		return file;
	};
	const call = async (file: string | undefined, toolName: string, input: Record<string, unknown>) => {
		if (file) process.env.PI_CONTEXT_CHILD = file;
		const ext = await loadExtension("pi-context/index", { ctx: { cwd: "/main" } });
		return { ext, result: (await ext.fire("tool_call", { toolName, input })) as unknown };
	};
	useEnv({ PI_CONTEXT_CHILD: undefined, PI_CONTEXT_ROLE: undefined });
	const useRole = (role: string) => void (process.env.PI_CONTEXT_ROLE = role);

	test("without PI_CONTEXT_CHILD no call is guarded", async () => {
		assert.equal((await call(undefined, "edit", { path: "/other/x" })).result, undefined);
		assert.equal((await call(undefined, "fork", {})).result, undefined);
	});

	test("a writer's calls are rewritten into its worktree and blocked outside the role", async () => {
		const file = handshake({ role: "writer", worktree: "/wt/a" });
		const input = { command: "ls /main" };
		assert.equal((await call(file, "bash", input)).result, undefined);
		assert.equal(input.command, "cd '/wt/a' && ls /wt/a");
		assert.deepEqual((await call(file, "edit", { path: "/other/x" })).result, { block: true, reason: "role writer may write only inside /wt/a" });
		assert.match(String(((await call(file, "fork", {})).result as any).reason), /may not use fork/);
		assert.match(String(((await call(handshake({ role: "writer" }), "write", { path: "x" })).result as any).reason), /no worktree/);
	});

	test("a writer whose directory is its worktree may not change or name the main checkout", async () => {
		const file = handshake({ role: "writer", worktree: "/wt/a", repo: "/repo" });
		process.env.PI_CONTEXT_CHILD = file;
		const ext = await loadExtension("pi-context/index", { ctx: { cwd: "/wt/a" } });
		const fire = (toolName: string, input: Record<string, unknown>) => ext.fire("tool_call", { toolName, input }) as unknown;
		assert.deepEqual(await fire("edit", { path: "/repo/src/x.md" }), { block: true, reason: "role writer may not change the main checkout /repo. Use /wt/a/src/x.md in your worktree instead" });
		assert.equal(await fire("edit", { path: "/wt/a/src/x.md" }), undefined);
		assert.match(String(((await fire("bash", { command: "cd /repo && git status" })) as any).reason), /may not name the main checkout \/repo in a command, even to read it. Use your worktree \/wt\/a/);
	});

	test("only a team session registers the hooks that deliver its members' results", async () => {
		useRole("writer");
		assert.equal((await call(handshake({ role: "writer" }), "read", {})).ext.handlers.agent_settled, undefined);
		useRole("team");
		assert.equal((await call(handshake({ role: "team" }), "read", {})).ext.handlers.agent_settled?.length, 1);
	});

	test("a reader cannot edit and its bash command is unchanged", async () => {
		const file = handshake({ role: "reader" });
		const input = { command: "ls /main" };
		assert.equal((await call(file, "bash", input)).result, undefined);
		assert.equal(input.command, "ls /main");
		assert.match(String(((await call(file, "edit", { path: "x" })).result as any).reason), /may not use edit/);
	});

	test("a delegate may call an MCP tool its handshake's readMcp allows", async () => {
		const file = handshake({ role: "reader", readMcp: [{ tool: "mcp__demo__exec", argsMatch: { command: "read .*" } }, { tool: "mcp__demo__bad", argsMatch: { command: "(" } }] });
		assert.equal((await call(file, "mcp__demo__exec", { command: "read x" })).result, undefined);
		assert.match(String(((await call(file, "mcp__demo__exec", { command: "write x" })).result as any).reason), /llmPrompts\.forks\.readMcp/);
		assert.match(String(((await call(file, "mcp__demo__bad", { command: "x" })).result as any).reason), /may not use mcp__demo__bad/);
		assert.match(String(((await call(handshake({ role: "reader", readMcp: "x" }), "mcp__demo__exec", { command: "read x" })).result as any).reason), /may not use mcp__demo__exec/);
	});

	test("a writer's process starts only in its worktree", async () => {
		const file = handshake({ role: "writer", worktree: "/wt/a" });
		const input = { action: "start", command: "ls /main", cwd: "/other" };
		assert.equal((await call(file, "process", input)).result, undefined);
		assert.deepEqual(input, { action: "start", command: "ls /wt/a", cwd: "/wt/a" });
		assert.equal((await call(file, "process", { action: "list" })).result, undefined);
		assert.match(decide(ROLES.writer, "process", { action: "start", cwd: "/other" }, "/wt/a")?.reason ?? "", /only inside/);
		assert.match(String(((await call(handshake({ role: "writer" }), "process", { action: "start", command: "ls" })).result as any).reason), /no worktree/);
	});

	test("an unreadable or unknown-role handshake blocks every call", async () => {
		for (const file of [path.join(dir, "missing.json"), handshake("{"), handshake({ role: "root" })]) {
			assert.match(String(((await call(file, "read", {})).result as any).reason), /handshake/);
		}
	});
});

test("every delegate card asks for a mark before each detour and a rewind once it is acted on", () => {
	for (const role of Object.values(ROLES)) assert.ok(role.card.includes("Mark before each detour (a test run, a debug loop, a large log or diff) and checkpoint rewind it once acted on."), role.name);
});

describe("orchestrate mode", () => {
	useEnv({ PI_CONTEXT_CHILD: undefined });
	const main = (flags: Record<string, boolean> = { orchestrate: true }, settings: object = {}) => loadExtension("pi-context/index", { flags, pi: { getSettings: () => settings }, ctx: { cwd: "/repo" } });
	const reason = async (ext: Awaited<ReturnType<typeof main>>, toolName: string, input: Record<string, unknown> = {}) => ((await ext.fire("tool_call", { toolName, input })) as { reason?: string } | undefined)?.reason;

	test("a delegate's forwarded MCP call passes once, only as a nested call of the tool call that forwards it with the same arguments", async () => {
		const ext = await main();
		const nested = (parentToolCallId: string, input: Record<string, unknown> = { query: "q" }) => ext.fire("tool_call", { toolName: "mcp__semble__search", toolCallId: `${parentToolCallId}/1`, parentToolCallId, input });
		const blocked = /role orchestrator may not use mcp__semble__search/;
		const during = await forwardCall("fork-1", "mcp__semble__search", { query: "q" }, async () => [await nested("codemode-1"), await nested("fork-1", { query: "other" }), await nested("fork-1"), await nested("fork-1")]);
		assert.deepEqual(during.map((result) => (result as { reason?: string } | undefined)?.reason?.match(blocked)?.[0]), [blocked.source, blocked.source, undefined, blocked.source]);
		await forwardCall("fork-1", "mcp__semble__search", { query: "q" }, async () => undefined);
		assert.match(String(((await nested("fork-1")) as { reason?: string }).reason), blocked);
	});

	test("without --orchestrate the top-level session is not guarded", async () => {
		const ext = await main({});
		for (const toolName of ["bash", "edit", "process"]) assert.equal(await reason(ext, toolName, { command: "ls", path: "/repo/x" }), undefined);
	});

	test("with --orchestrate a delegate keeps its own role", async () => {
		const file = path.join(fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-orchestrate-")), "h.json");
		fs.writeFileSync(file, JSON.stringify({ role: "writer", worktree: "/wt/a" }));
		process.env.PI_CONTEXT_CHILD = file;
		const ext = await main();
		assert.equal(await reason(ext, "bash", { command: "ls" }), undefined);
		assert.match(String(await reason(ext, "fork")), /role writer may not use fork/);
		fs.rmSync(path.dirname(file), { recursive: true });
	});

	test("with --orchestrate the top-level session may coordinate and call memory and the MCP tools llmPrompts.orchestrate.mcp names", async () => {
		const ext = await main({ orchestrate: true }, { llmPrompts: { orchestrate: { mcp: ["mcp__tracker__get_*"] } } });
		for (const toolName of ["fork", "fork_resume", "codemode", "sleep", "tower_do_status", "mcp__memory__create_entities", "mcp__tracker__get_task"]) assert.equal(await reason(ext, toolName), undefined);
		for (const toolName of ["mcp__semble__search", "mcp__tracker__update_task"]) assert.equal(await reason(ext, toolName), `role orchestrator may not use ${toolName}`);
		assert.equal(await reason(await main(), "mcp__tracker__get_task"), "role orchestrator may not use mcp__tracker__get_task");
	});

	test("with --orchestrate the top-level session may not run operational tools", async () => {
		const ext = await main();
		for (const toolName of ["bash", "edit", "write", "process"]) assert.equal(await reason(ext, toolName, { command: "ls", path: "/repo/x" }), `role orchestrator may not use ${toolName}`);
	});

	describe("reads", () => {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-orchestrate-"));
		after(() => fs.rmSync(dir, { recursive: true }));
		const agent = path.join(dir, "agent");
		const repo = path.join(dir, "repo");
		for (const file of ["agent/AGENTS.md", "agent/notes.md", "agent/rules/a.md", "agent/skills/tdd/SKILL.md", "agent/skills/tdd/tests.md", "agent/skills/tdd/run.sh", "repo/HANDOFF.md", "repo/README.md", "repo/SKILL.md", "repo/docs/a.md"]) {
			fs.mkdirSync(path.dirname(path.join(dir, file)), { recursive: true });
			fs.writeFileSync(path.join(dir, file), "x");
		}
		fs.symlinkSync(path.join(repo, "README.md"), path.join(agent, "skills/tdd/link.md"));
		const skills = [{ filePath: path.join(agent, "skills/tdd/SKILL.md"), baseDir: path.join(agent, "skills/tdd") }, { filePath: path.join(repo, "SKILL.md"), baseDir: repo }];
		const readsIn = async (cwd: string) => {
			const ext = await loadExtension("pi-context/index", { agentDir: agent, flags: { orchestrate: true }, ctx: { cwd } });
			await ext.fire("before_agent_start", { systemPromptOptions: { skills } });
			return async (target: string) => (await ext.fire("tool_call", { toolName: "read", input: { path: target } })) === undefined;
		};

		test("reach only the agent dir's AGENTS.md, rules and skills, the loaded skill files and HANDOFF.md", async () => {
			const may = await readsIn(repo);
			for (const target of ["HANDOFF.md", path.join(agent, "AGENTS.md"), path.join(agent, "rules/a.md"), path.join(agent, "skills/tdd/tests.md"), "SKILL.md"]) assert.equal(await may(target), true, target);
			for (const target of ["README.md", "docs/a.md", path.join(agent, "notes.md"), path.join(agent, "skills/tdd/run.sh"), path.join(agent, "skills/tdd/link.md"), path.join(agent, "skills/../../repo/README.md")]) assert.equal(await may(target), false, target);
		});

		test("reach no other file of a working directory inside the skills directory, and only the skills of an agent dir inside the working directory", async () => {
			const inSkill = await readsIn(path.join(agent, "skills/tdd"));
			assert.equal(await inSkill("SKILL.md"), true);
			assert.equal(await inSkill("tests.md"), false);
			const above = await readsIn(dir);
			assert.equal(await above(path.join(agent, "skills/tdd/tests.md")), true);
			assert.equal(await above("repo/README.md"), false);
		});
	});
});

describe("inline-work guard", () => {
	useEnv({ PI_CONTEXT_CHILD: undefined });
	const main = (settings: object = {}) => loadExtension("pi-context/index", { pi: { getSettings: () => settings }, ctx: { cwd: "/repo" } });
	type Ext = Awaited<ReturnType<typeof main>>;
	const blocked = async (ext: Ext, toolName: string, input: Record<string, unknown> = {}, extra: object = {}) => Boolean(((await ext.fire("tool_call", { toolName, input, ...extra })) as { block?: boolean } | undefined)?.block);
	const work = async (ext: Ext, count: number) => {
		for (let index = 0; index < count; index++) assert.equal(await blocked(ext, "bash", { command: "ls" }), false);
	};

	test("blocks the work call after the limit across user messages, until a fork or checkpoint call", async () => {
		const ext = await main();
		for (const toolName of ["read", "grep", "find"]) {
			await ext.fire("input", { text: "next", source: "interactive" });
			assert.equal(await blocked(ext, toolName, { path: "a.ts" }), false);
		}
		assert.equal(await blocked(ext, "ls"), true);
		assert.equal(await blocked(ext, "edit"), false);
		await blocked(ext, "fork");
		for (const toolName of ["codemode", "mcp__semble__search", "result_fetch"]) assert.equal(await blocked(ext, toolName), false, toolName);
		assert.equal(await blocked(ext, "web_search"), true);
		for (const reset of ["fork", "fork_resume", "fork_steer", "checkpoint", "ask_user"]) {
			await blocked(ext, reset);
			await work(ext, 3);
			assert.equal(await blocked(ext, "result_fetch"), true, reset);
		}
	});

	test("does not count exempt calls, nested calls or calls while a mark is open", async () => {
		const ext = await main();
		await ext.fire("input", { text: "look at @src/x/roles.ts", source: "interactive" });
		for (const command of ["git push origin HEAD", "cd /repo && gh pr view 1", "llm-prompts contribute", "gh pr create --title 'a; b' --body \"$(cat <<'EOF'\nline | two\n\"q\" && x\nEOF\n)\""]) assert.equal(await blocked(ext, "bash", { command }), false);
		assert.equal(await blocked(ext, "read", { path: "/repo/src/x/roles.ts" }), false);
		assert.equal(await blocked(ext, "read", { path: "src/x/roles.ts" }), false);
		assert.equal(await blocked(ext, "mcp__memory__create_entities"), false);
		assert.equal(await blocked(ext, "mcp__semble__search", {}, { parentToolCallId: "c1" }), false);
		await work(ext, 3);
		assert.equal(await blocked(ext, "bash", { command: "git push && rm -r x" }), true);
		assert.equal(await blocked(ext, "read", { path: "/other/roles.ts" }), true);
		await blocked(ext, "checkpoint");
		await ext.fire("tool_result", { toolName: "checkpoint", details: { action: "mark", name: "m1" }, content: [], isError: false });
		await work(ext, 5);
		await blocked(ext, "checkpoint");
		await ext.fire("tool_result", { toolName: "checkpoint", details: { action: "rewind" }, content: [], isError: false });
		await work(ext, 3);
		assert.equal(await blocked(ext, "bash", { command: "ls" }), true);
	});

	test("ends an open checkpoint mark at the next user message", async () => {
		const ext = await main();
		await blocked(ext, "checkpoint");
		await ext.fire("tool_result", { toolName: "checkpoint", details: { action: "mark", name: "m1" }, content: [], isError: false });
		await work(ext, 5);
		await ext.fire("input", { text: "next", source: "extension" });
		await work(ext, 5);
		await ext.fire("input", { text: "next", source: "interactive" });
		await work(ext, 3);
		assert.equal(await blocked(ext, "bash", { command: "ls" }), true);
	});

	test("does not count reads of the agent dir's rules and skills or the loaded skill files", async () => {
		const dir = fs.mkdtempSync(path.join(os.tmpdir(), "pi-context-inline-"));
		after(() => fs.rmSync(dir, { recursive: true }));
		const agent = path.join(dir, "agent");
		for (const file of ["agent/AGENTS.md", "agent/rules/a.md", "agent/skills/tdd/SKILL.md", "repo/README.md"]) {
			fs.mkdirSync(path.dirname(path.join(dir, file)), { recursive: true });
			fs.writeFileSync(path.join(dir, file), "x");
		}
		const ext = await loadExtension("pi-context/index", { agentDir: agent, ctx: { cwd: path.join(dir, "repo") } });
		await ext.fire("before_agent_start", { systemPromptOptions: { skills: [{ filePath: path.join(agent, "skills/tdd/SKILL.md"), baseDir: path.join(agent, "skills/tdd") }] } });
		await work(ext, 3);
		for (const target of [path.join(agent, "AGENTS.md"), path.join(agent, "rules/a.md"), path.join(agent, "skills/tdd/SKILL.md")]) assert.equal(await blocked(ext, "read", { path: target }), false, target);
		assert.equal(await blocked(ext, "read", { path: "README.md" }), true);
	});

	test("takes the limit and exemptions from llmPrompts.inlineGuard", async () => {
		const ext = await main({ llmPrompts: { inlineGuard: { limit: 1, commands: ["make"], mcp: [] } } });
		assert.equal(await blocked(ext, "bash", { command: "make all" }), false);
		await work(ext, 1);
		assert.equal(await blocked(ext, "mcp__memory__create_entities"), true);
	});
});
