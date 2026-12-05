import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chmodSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { loadExtension, tempDir, useEnv } from "./helpers.ts";
import { paneAgentName, restartScript, systemdArgv } from "../../src/llm_prompts/prompts/pi/extensions/restart.ts";

const bin = tempDir("restart-test");
for (const name of ["herdr", "systemd-run"]) {
	writeFileSync(join(bin, name), "#!/bin/sh\n");
	chmodSync(join(bin, name), 0o755);
}

useEnv({ TMPDIR: tempDir("restart-tmpdir"), PI_CODING_AGENT_DIR: process.env.PI_CODING_AGENT_DIR, PI_CONTEXT_CHILD: "", HERDR_ENV: "", HERDR_PANE_ID: "", HERDR_BIN_PATH: "", PATH: process.env.PATH });

const PLAN = { pid: 42, log: "/t/r.log", pane: "w1:p2", name: "lead", args: ["--session", "/s/it's.jsonl"], herdr: "/bin/herdr" };
const idle = { isIdle: () => true };

describe("restartScript", () => {
	test("quotes every value", () => {
		assert.match(restartScript(PLAN), /agent start 'lead' --kind pi --pane 'w1:p2' -- '--session' '\/s\/it'\\''s\.jsonl'/);
	});

	test("under sh it waits for pi to exit, retries the start until Herdr accepts it, then prompts", () => {
		const dir = tempDir("restart-run");
		const herdr = join(dir, "herdr");
		writeFileSync(
			herdr,
			`#!/bin/sh\necho "$@" >> ${dir}/calls\n[ "$2" = get ] && exit 1\n[ "$2" = start ] && [ "$(grep -c start ${dir}/calls)" -lt 3 ] && exit 1\nexit 0\n`,
		);
		chmodSync(herdr, 0o755);
		const sleeper = execFileSync("sh", ["-c", "sleep 0.5 >/dev/null 2>&1 & echo $!"], { encoding: "utf8" }).trim();
		const started = Date.now();
		execFileSync("sh", ["-c", restartScript({ ...PLAN, pid: Number(sleeper), log: join(dir, "log"), herdr })]);
		assert.ok(Date.now() - started >= 400);
		const calls = readFileSync(join(dir, "calls"), "utf8").trim().split("\n");
		assert.equal(calls.filter((call) => call.startsWith("agent start lead")).length, 3);
		assert.match(calls.at(-1)!, /^agent prompt w1:p2 Restart finished/);
	});

	test("a busy pane means pi already started, so it prompts without another start", () => {
		const dir = tempDir("restart-run");
		const herdr = join(dir, "herdr");
		writeFileSync(herdr, `#!/bin/sh\necho "$@" >> ${dir}/calls\n[ "$2" = start ] && echo agent_pane_busy && exit 1\n[ "$2" = get ] && exit 1\nexit 0\n`);
		chmodSync(herdr, 0o755);
		execFileSync("sh", ["-c", restartScript({ ...PLAN, pid: 999_999_999, log: join(dir, "log"), herdr })]);
		const calls = readFileSync(join(dir, "calls"), "utf8").trim().split("\n");
		assert.equal(calls.filter((call) => call.startsWith("agent start")).length, 1);
		assert.match(calls.at(-1)!, /^agent prompt w1:p2/);
	});

	test("gives up when Herdr never accepts the start", () => {
		const dir = tempDir("restart-run");
		const herdr = join(dir, "herdr");
		writeFileSync(herdr, `#!/bin/sh\necho "$@" >> ${dir}/calls\nexit 1\n`);
		chmodSync(herdr, 0o755);
		const script = restartScript({ ...PLAN, pid: 999_999_999, log: join(dir, "log"), herdr }).replace("sleep 1", "sleep 0");
		assert.throws(() => execFileSync("sh", ["-c", script]));
		assert.equal(readFileSync(join(dir, "calls"), "utf8").includes("prompt"), false);
	});
});

describe("launch argv and names", () => {
	test("the unit gets PATH and the Herdr env only", () => {
		assert.deepEqual(systemdArgv("S", "/usr/bin/systemd-run", { PATH: "/p", HERDR_SOCKET_PATH: "/sock", HOME: "/h" }), [
			"/usr/bin/systemd-run",
			"--user",
			"--collect",
			"--quiet",
			"--setenv=PATH=/p",
			"--setenv=HERDR_SOCKET_PATH=/sock",
			"--",
			"sh",
			"-c",
			"S",
		]);
	});

	test("an unnamed pane gets a valid name from its pane id", () => {
		assert.equal(paneAgentName("w2:p28G"), "pi-w2-p28g");
		assert.match(paneAgentName("W".repeat(50)), /^[a-z][a-z0-9_-]{0,31}$/);
	});
});

describe("/restart", () => {
	const herdrEnv = () => {
		process.env.HERDR_ENV = "1";
		process.env.HERDR_PANE_ID = "w1:p2";
		process.env.HERDR_BIN_PATH = join(bin, "herdr");
		process.env.PATH = `${bin}:${process.env.PATH}`;
	};

	async function run(childProcess: Record<string, unknown>) {
		const ext = await loadExtension("restart", { mocks: { "node:child_process": childProcess } });
		let quit = 0;
		const ctx = ext.makeCtx({ ...idle, shutdown: () => quit++ } as any);
		await ext.runCommand("restart", "", ctx);
		return { ctx, quit };
	}

	test("without Herdr it tells the user how to resume by hand and does not quit", async () => {
		const { ctx, quit } = await run({});
		assert.equal(quit, 0);
		assert.match(ctx.notices[0][0], /pi '--session' '\/s\.jsonl'/);
	});

	test("the resume command keeps the agent dir, session dir and restriction flags pi started with", async () => {
		const argv = process.argv;
		process.argv = [argv[0], "pi", "-t", "read,bash", "--no-extensions", "--model", "m"];
		try {
			const ext = await loadExtension("restart", { agentDir: "/a" });
			const ctx = ext.makeCtx({ ...idle, sessionManager: { getSessionFile: () => "/s.jsonl", getCustomSessionDir: () => "/sd" } } as any);
			await ext.runCommand("restart", "", ctx);
			assert.match(ctx.notices[0][0], /pi '--agent-dir' '\/a' '--session-dir' '\/sd' '--session' '\/s\.jsonl' '-t' 'read,bash' '--no-extensions'$/);
		} finally {
			process.argv = argv;
		}
	});

	test("in Herdr it starts the helper in a user unit, then quits", async () => {
		herdrEnv();
		const calls: string[][] = [];
		const { quit } = await run({
			execFileSync: () => JSON.stringify({ result: { agent: { name: null } } }),
			spawnSync: (command: string, args: string[]) => (calls.push([command, ...args]), { status: 0 }),
			spawn: () => assert.fail("no fallback expected"),
		});
		assert.equal(quit, 1);
		assert.equal(calls[0][0], join(bin, "systemd-run"));
		assert.match(calls[0].at(-1)!, /agent start 'pi-w1-p2' --kind pi --pane 'w1:p2'/);
	});

	test("in Herdr it falls back to a detached sh when systemd-run fails", async () => {
		herdrEnv();
		const spawned: unknown[] = [];
		const { quit } = await run({
			execFileSync: () => JSON.stringify({ result: { agent: { name: "lead" } } }),
			spawnSync: () => ({ status: 1 }),
			spawn: (...args: unknown[]) => (spawned.push(args), { pid: 7, on: () => {}, unref: () => {} }),
		});
		assert.equal(quit, 1);
		assert.equal((spawned[0] as any[])[0], "sh");
		assert.equal((spawned[0] as any[])[2].detached, true);
	});

	test("in Herdr it does not quit when no helper starts", async () => {
		herdrEnv();
		const { ctx, quit } = await run({
			execFileSync: () => "{}",
			spawnSync: () => ({ status: 1 }),
			spawn: () => {
				throw new Error("ENOENT");
			},
		});
		assert.equal(quit, 0);
		assert.match(ctx.notices[0][0], /Could not start the restart helper.*pi '--session'/);
	});

	test("a busy session restarts once the turn settles", async () => {
		const ext = await loadExtension("restart");
		await ext.runCommand("restart", "", ext.makeCtx({ isIdle: () => false } as any));
		await ext.fire("agent_settled", { aborted: false });
		assert.deepEqual(ext.pi.sent, [["/restart", { expandPromptTemplates: true }]]);
	});

	test("a delegate cannot restart", async () => {
		process.env.PI_CONTEXT_CHILD = "/tmp/handshake.json";
		const ext = await loadExtension("restart");
		await assert.rejects(ext.callTool("restart"), /delegate/);
	});

	test("it refuses while background forks run", async () => {
		const key = Symbol.for("pi-context.registry");
		(globalThis as any)[key] = { live: () => [{ name: "a" }] };
		try {
			const { ctx, quit } = await run({});
			assert.equal(quit, 0);
			assert.match(ctx.notices[0][0], /background forks a are still running/);
		} finally {
			delete (globalThis as any)[key];
		}
	});

	test("it refuses when the session is not saved", async () => {
		const ext = await loadExtension("restart");
		await assert.rejects(
			ext.callTool("restart", {}, ext.makeCtx({ sessionManager: { getSessionFile: () => undefined } } as any)),
			/not saved/,
		);
	});

	test("the tool restarts after the turn settles", async () => {
		const ext = await loadExtension("restart");
		const result = await ext.callTool("restart");
		assert.equal(result.terminate, true);
		await ext.fire("agent_settled", { aborted: false });
		await ext.fire("agent_settled", { aborted: false });
		assert.deepEqual(ext.pi.sent, [["/restart", { expandPromptTemplates: true }]]);
	});
});
