import assert from "node:assert/strict";
import fs from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, describe, test } from "node:test";
import { loadExtension } from "./helpers.ts";
import { MESSAGE_TYPES } from "../../src/llm_prompts/prompts/pi/extensions/long-links.ts";

const LONG_URL = `https://example.com/?q=${"x".repeat(3000)}`;

const agentDir = fs.mkdtempSync(join(tmpdir(), "long-links-"));
after(() => fs.rmSync(agentDir, { recursive: true }));

async function transform(markdown: string, { dir = agentDir, isStreaming = false } = {}) {
	const ext = await loadExtension("long-links", { agentDir: dir });
	return ext.pi.markdownTransformer(markdown, { messageType: "assistant", isStreaming }) as string;
}

describe("long-links", () => {
	test("a long link becomes its label and the path of a file holding the URL", async () => {
		const shown = await transform(`See [report](${LONG_URL}) now.`);
		const path = shown.match(/`([^`]+)`/)?.[1];
		assert.ok(path, shown);
		assert.equal(shown, `See report (URL in \`${path}\`) now.`);
		assert.equal(fs.readFileSync(path, "utf8"), LONG_URL);
		assert.equal(fs.statSync(path).mode & 0o777, 0o600);
		assert.equal(fs.statSync(join(agentDir, "long-links")).mode & 0o777, 0o700);
		assert.equal(await transform(`See [report](${LONG_URL}) now.`), shown);

		const multibyteUrl = `https://example.com/?q=${"\u00e9".repeat(1000)}`;
		const multibyteShown = await transform(`See [report](${multibyteUrl}) now.`);
		assert.match(multibyteShown, /^See report \(URL in `[^`]+`\) now\.$/);
	});

	test("shortens inline links with parens, a title, an angle destination or a nested label", async () => {
		const parenUrl = `${LONG_URL}(a)b`;
		for (const [markdown, label, url] of [
			[`[report](${parenUrl})`, "report", parenUrl],
			[`[report](${LONG_URL} "title")`, "report", LONG_URL],
			[`[report](<${LONG_URL}>)`, "report", LONG_URL],
			[`[a [b] c](${LONG_URL})`, "a [b] c", LONG_URL],
		]) {
			const shown = await transform(markdown);
			const path = shown.match(/`([^`]+)`/)?.[1] ?? "";
			assert.equal(shown, `${label} (URL in \`${path}\`)`);
			assert.equal(fs.readFileSync(path, "utf8"), url);
		}
	});

	test("shortens long autolinks and bare URLs to the path of a file holding the URL", async () => {
		for (const markdown of [`See <${LONG_URL}>.`, `See ${LONG_URL}.`]) {
			const shown = await transform(markdown);
			const path = shown.match(/`([^`]+)`/)?.[1] ?? "";
			assert.equal(shown, `See URL in \`${path}\`.`);
			assert.equal(fs.readFileSync(path, "utf8"), LONG_URL);
		}
	});

	test("shortens reference links whose definition holds a long URL and drops that definition", async () => {
		const shown = await transform(`See [report][r] and [R].\n\n[r]: <${LONG_URL}> "title"\n[s]: https://example.com/s\n`);
		const path = shown.match(/`([^`]+)`/)?.[1] ?? "";
		assert.equal(shown, `See report (URL in \`${path}\`) and R (URL in \`${path}\`).\n\n[s]: https://example.com/s\n`);
		assert.equal(fs.readFileSync(path, "utf8"), LONG_URL);
	});

	test("leaves short links, images and code unchanged", async () => {
		for (const markdown of [
			"See [report](https://example.com/a) and https://example.com/b.",
			`See ![chart](${LONG_URL}).`,
			`Run \`curl [x](${LONG_URL})\` now.`,
			`Run \`\`curl \` [x](${LONG_URL})\`\` now.`,
			`\`\`\`\n[x](${LONG_URL})\n\`\`\``,
			`~~~\n[x](${LONG_URL})\n~~~`,
		]) {
			assert.equal(await transform(markdown), markdown);
		}
	});

	test("leaves a URL that is still streaming in at the end of the text unchanged", async () => {
		for (const markdown of [`See [report](${LONG_URL}`, `See ${LONG_URL}`, `See ${LONG_URL}_`, `See [report][r].\n\n[r]: ${LONG_URL}`]) {
			assert.equal(await transform(markdown, { isStreaming: true }), markdown);
		}
	});

	test("a stray backtick does not hide a long link in a later paragraph", async () => {
		const shown = await transform(`A \` tick.\n\nSee [report](${LONG_URL}) now.\n\nA \` tick.`);
		assert.match(shown, /^A ` tick\.\n\nSee report \(URL in `[^`]+`\) now\.\n\nA ` tick\.$/);
	});

	test("writes the file for each URL once per process", async () => {
		const ext = await loadExtension("long-links", { agentDir });
		const render = () => ext.pi.markdownTransformer(`See [report](${LONG_URL}).`, { messageType: "assistant", isStreaming: false }) as string;
		const path = render().match(/`([^`]+)`/)?.[1] ?? "";
		fs.rmSync(path);
		assert.ok(render().includes(path));
		assert.equal(fs.existsSync(path), false);
	});

	test("keeps the link when the URL file cannot be written", async () => {
		const notDir = join(agentDir, "not-a-dir");
		fs.writeFileSync(notDir, "");
		const markdown = `See [report](${LONG_URL}) now.`;
		assert.equal(await transform(markdown, { dir: notDir }), markdown);
	});

	test("shortens long links in ask_user display text only and leaves other tools alone", async () => {
		const ext = await loadExtension("long-links", { agentDir });
		const link = `[report](${LONG_URL})`;
		const ask = {
			toolName: "ask_user",
			input: { context: link, questions: [{ question: link, context: link, options: [{ title: link, description: link }] }] },
		};
		const other = { toolName: "bash", input: { command: link } };
		await ext.fire("tool_call", ask);
		await ext.fire("tool_call", other);
		const shown = ext.pi.markdownTransformer(link, { messageType: "assistant", isStreaming: false });
		assert.deepEqual(ask.input, {
			context: shown,
			questions: [{ question: shown, context: shown, options: [{ title: link, description: shown }] }],
		});
		assert.equal(other.input.command, link);
	});

	test("shortens links in custom messages and summaries too", async () => {
		const ext = await loadExtension("long-links", { agentDir });
		assert.deepEqual(ext.pi.markdownTransformerOptions, { messageTypes: MESSAGE_TYPES });
	});
});
