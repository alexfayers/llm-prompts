import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";
import { noYapState, noYapSwitch } from "../../src/llm_prompts/prompts/pi/extensions/core/no-yap.js";

const PROMPTS = path.join(import.meta.dirname, "../../src/llm_prompts/prompts");

/** The mod as the installer lays it out, with the shared core beside its hooks. */
function installedMod(): string {
	const plugin = fs.mkdtempSync(path.join(os.tmpdir(), "fai-mod-"));
	after(() => fs.rmSync(plugin, { recursive: true }));
	fs.cpSync(path.join(PROMPTS, "claude-code/mods/fai"), plugin, { recursive: true });
	fs.cpSync(path.join(PROMPTS, "pi/extensions/core"), path.join(plugin, "core"), { recursive: true });
	return pathToFileURL(path.join(plugin, "hooks/no-yap.js")).href;
}

test("the shared switch reads the turn on and turn off phrases", () => {
	assert.equal(noYapSwitch("use no-yap"), true);
	assert.equal(noYapSwitch("please stop no-yap"), false);
	assert.equal(noYapSwitch("fix the bug"), undefined);
	assert.match(noYapState(true), /is on/);
});

test("the mod adds the no-yap state to the prompt that changes it and to no other", async () => {
	const { register } = await import(installedMod());
	let hook: any;
	register((_event: string, handler: unknown) => (hook = handler));
	const submit = (text: string, context?: string[]) => hook({}, { text, context }, async (e: any) => e);
	assert.equal((await submit("fix the bug")).context, undefined);
	assert.deepEqual((await submit("use no-yap")).context, [noYapState(true)]);
	assert.equal((await submit("next")).context, undefined);
	assert.deepEqual((await submit("stop no-yap", ["x"])).context, ["x", noYapState(false)]);
});
