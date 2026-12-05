// Adds the consult tool, which asks a tool-less expert one question with the evidence given, in a fresh context at the model's highest thinking level.
// Config: settings.json llmPrompts.consult.model (<provider>/<id> of the expert; default: the session's model)
import { getSupportedThinkingLevels } from "@earendil-works/pi-ai";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { CONSULT_DESCRIPTION, EVIDENCE_DESCRIPTION, EXPERT_PROMPT, NO_ANSWER_MESSAGE, QUESTION_DESCRIPTION, checkEvidence, expertMessage } from "./core/consult.js";

const PARAMETERS = Type.Object({
	question: Type.String({ description: QUESTION_DESCRIPTION }),
	evidence: Type.Array(Type.String(), { description: EVIDENCE_DESCRIPTION }),
});

export default function (pi: ExtensionAPI) {
	pi.registerTool({
		name: "consult",
		label: "Consult",
		description: CONSULT_DESCRIPTION,
		promptSnippet: "Get a fresh-context, max-effort second opinion on one question with evidence",
		parameters: PARAMETERS,
		async execute(_toolCallId, params, signal, _onUpdate, ctx) {
			checkEvidence(params.evidence);
			const configured = (pi.getSettings() as { llmPrompts?: { consult?: { model?: string } } }).llmPrompts?.consult?.model;
			let model = ctx.model;
			if (configured) {
				const [provider, ...rest] = configured.split("/");
				if (!provider || !rest.length) throw new Error("llmPrompts.consult.model must be <provider>/<id>");
				model = ctx.modelRegistry.find(provider, rest.join("/"));
				if (!model) throw new Error(`${configured} is not available`);
			}
			if (!model) throw new Error("no model is selected");
			const highest = getSupportedThinkingLevels(model).at(-1);
			const reasoning = highest === "off" ? undefined : highest;
			const answer = await ctx.modelRegistry.streamSimple(model, { systemPrompt: EXPERT_PROMPT, messages: [{ role: "user", content: expertMessage(params.question, params.evidence), timestamp: Date.now() }] }, { signal, reasoning }).result();
			const details = { model: `${model.provider}/${model.id}`, reasoning, usage: answer.usage };
			const failure = (message: string) => ({ content: [{ type: "text" as const, text: message }], details, isError: true });
			if (answer.stopReason === "error" || answer.stopReason === "aborted") return failure(answer.errorMessage ?? `the expert call ${answer.stopReason}`);
			const text = answer.content.flatMap((block) => (block.type === "text" ? [block.text] : [])).join("");
			if (!text) return failure(NO_ANSWER_MESSAGE);
			return { content: [{ type: "text", text }], details };
		},
	});
}
