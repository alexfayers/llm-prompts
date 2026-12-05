// Loads a Claude Code mod hooks file as the installer lays it out, with the shared core beside its hooks.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { after } from "node:test";
import { pathToFileURL } from "node:url";

const PROMPTS = path.join(import.meta.dirname, "../../src/llm_prompts/prompts");

type Handler = (...args: any[]) => any;

/** Import the `register` of a hooks file of the `fai` mod and run it against a recorder of its hooks. */
export async function loadMod(hooksFile: string) {
	const plugin = fs.mkdtempSync(path.join(os.tmpdir(), "fai-mod-"));
	after(() => fs.rmSync(plugin, { recursive: true }));
	fs.cpSync(path.join(PROMPTS, "claude-code/mods/fai"), plugin, { recursive: true });
	fs.cpSync(path.join(PROMPTS, "pi/extensions/core"), path.join(plugin, "core"), { recursive: true });
	const { register } = await import(pathToFileURL(path.join(plugin, "hooks", hooksFile)).href);
	const hooks: { event: string; filter: Record<string, string>; handler: Handler }[] = [];
	register((event: string, filterOrHandler: Record<string, string> | Handler, handler?: Handler) =>
		hooks.push(typeof filterOrHandler === "function" ? { event, filter: {}, handler: filterOrHandler } : { event, filter: filterOrHandler, handler: handler! }),
	);
	return { fire: (event: string, $: object, payload: object, next: Handler = async (e) => e) => hooks.filter((hook) => hook.event === event && Object.entries(hook.filter).every(([key, value]) => !(key in payload) || (payload as Record<string, unknown>)[key] === value)).map((hook) => hook.handler($, payload, next)) };
}
