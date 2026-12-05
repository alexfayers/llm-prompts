import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { loadExtension } from "./helpers.ts";

const dir = mkdtempSync(join(tmpdir(), "reply-lint-"));
const checks = {
	"banned-word": { pattern: String.raw`\b(?:seams?|corpus)\b`, flags: "i" },
	semicolon: { pattern: ";", flags: "" },
	"non-ascii": { pattern: String.raw`[^\x00-\x7f]`, flags: "" },
};
writeFileSync(join(dir, "prompt-lint.json"), JSON.stringify(checks));
after(() => rmSync(dir, { recursive: true }));

async function note(text: string) {
	const ext = await loadExtension("reply-lint", { agentDir: dir });
	await ext.fire("message_end", { message: { role: "assistant", content: [{ type: "text", text }] } });
	return (await ext.fire("before_agent_start", { systemPrompt: "base" }))?.message;
}

test("a reply with a bare URL gives a hidden note for the next turn", async () => {
	const message = await note("See https://example.com/page for details.");
	assert.equal(message.customType, "reply-lint");
	assert.equal(message.display, false);
	assert.match(message.content, /bare-url/);
});

test("a reply with a semicolon or a banned word gives a note naming each check", async () => {
	const message = await note("First part; a seam.");
	assert.match(message.content, /semicolon/);
	assert.match(message.content, /banned-word/);
});

test("the note is given once", async () => {
	const ext = await loadExtension("reply-lint", { agentDir: dir });
	await ext.fire("message_end", { message: { role: "assistant", content: [{ type: "text", text: "a; b" }] } });
	assert.ok(await ext.fire("before_agent_start", {}));
	assert.equal(await ext.fire("before_agent_start", {}), undefined);
});

for (const text of [
	"See [the page](https://example.com/page).",
	"Run `a; b` and `https://example.com`.",
	"```\na; seam https://example.com\n```",
	"A plain reply \u2014 with a dash and an emoji \u{1F98A}.",
	'The word "seam" is banned.',
	"See <https://example.com>.",
]) {
	test(`no note for: ${JSON.stringify(text)}`, async () => assert.equal(await note(text), undefined));
}

test("a user message is not checked", async () => {
	const ext = await loadExtension("reply-lint", { agentDir: dir });
	await ext.fire("message_end", { message: { role: "user", content: [{ type: "text", text: "a; b" }] } });
	assert.equal(await ext.fire("before_agent_start", {}), undefined);
});
