// In maintenance mode, flags each failed tool call of the lead and tells it to start an investigation fork for each new class of failure and track it to a fix.
// Config: maintenance in pi-context/forks.json (see pi-context/installed.ts)
// Env: PI_CONTEXT_CHILD (set in a delegate, which is not watched)
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { maintenanceOn } from "./pi-context/installed.ts";

const CLASS_CHARS = 120;
const VARIABLE_PART = /"[^"]*"|'[^']*'|`[^`]*`|\b(?:tier|tool|name) [^\s:]+|\d+/g;

type Block = { type: string; text?: string };

/** The tool and the first error line with quoted names, a name after `tier`, `tool` or `name`, and numbers cut out, so one fault gives one class. */
export function failureClass(toolName: string, content: Block[]): string {
	const text = content.find((block) => block.type === "text" && block.text?.trim())?.text ?? "";
	const line = text.split("\n").find((each) => each.trim() && !/^Script (failed|error)/.test(each.trim())) ?? text.split("\n")[0] ?? "";
	return `${toolName}: ${line.trim().replace(VARIABLE_PART, (part) => (/^[a-z]+ /.test(part) ? `${part.split(" ")[0]} _` : "_")).slice(0, CLASS_CHARS)}`;
}

export default function (pi: ExtensionAPI) {
	if (process.env.PI_CONTEXT_CHILD) return;
	const known = new Set<string>();
	let pending = new Map<string, { count: number; isNew: boolean }>();

	pi.on("tool_result", (event) => {
		if (!event.isError || !maintenanceOn()) return;
		const failure = failureClass(event.toolName, event.content as Block[]);
		const seen = pending.get(failure);
		pending.set(failure, { count: (seen?.count ?? 0) + 1, isNew: seen?.isNew ?? !known.has(failure) });
		known.add(failure);
	});

	pi.on("before_agent_start", () => {
		if (!pending.size) return undefined;
		const lines = [...pending].map(([failure, { count, isNew }]) => `- ${isNew ? "NEW " : ""}${failure} (x${count})`);
		const hasNew = [...pending.values()].some(({ isNew }) => isNew);
		pending = new Map();
		const content = [
			"Maintenance mode: failed tool calls since the last turn:",
			...lines,
			...(hasNew ? ["MUST start an investigation fork for each NEW class, `work add` it, and track it to a fix. Do not only record it."] : []),
		].join("\n");
		return { message: { customType: "failure-watch", content, display: false } };
	});
}
