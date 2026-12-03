import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { join } from "node:path";
import { test } from "node:test";
import { isPiSessionVar } from "./clean-env.ts";

test("clean-env drops the pi session vars and keeps the test opt-in vars", () => {
	const inherited = { PI_CONTEXT_CHILD: "/handshake.json", PI_SUBAGENT_PARENT_SESSION: "parent", PI_SESSION_FILE: "/session.jsonl" };
	const seen = execFileSync(process.execPath, ["--import", join(import.meta.dirname, "clean-env.ts"), "-e", "console.log(JSON.stringify(process.env))"], {
		env: { ...process.env, ...inherited, PI_CONTEXT_INTEGRATION: "1" },
		encoding: "utf8",
	});
	const childEnv = JSON.parse(seen);
	assert.deepEqual(Object.keys(childEnv).filter(isPiSessionVar), []);
	assert.equal(childEnv.PI_CONTEXT_INTEGRATION, "1");
});

test("a test file run without the clean-env import still drops the pi session vars once it loads the helpers", () => {
	const inherited = { PI_CONTEXT_CHILD: "/handshake.json", PI_CONTEXT_ROLE: "team", PI_CONTEXT_WORKTREE: "/real/worktree" };
	const helpers = JSON.stringify(join(import.meta.dirname, "helpers.ts"));
	const seen = execFileSync(process.execPath, ["--input-type=module", "-e", `await import(${helpers}); console.log(JSON.stringify(process.env))`], {
		env: { ...process.env, ...inherited },
		encoding: "utf8",
	});
	assert.deepEqual(Object.keys(JSON.parse(seen)).filter(isPiSessionVar), []);
});
