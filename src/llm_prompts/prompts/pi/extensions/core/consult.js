// Shared by the pi extension and the Claude Code mod: the limit, prompts, evidence check and messages of the consult tool. Keep it free of pi and Claude Code imports.

export const MAX_EVIDENCE_BYTES = 16_000;
export const MOD_EXPERT_MODEL = "opus";
export const NO_ANSWER_MESSAGE = "the expert gave no answer";
export const EXPERT_PROMPT =
	"You are an expert advisor. You see only the question and the evidence given, and you have no tools. Answer concisely and concretely. If the evidence is not enough, answer `need more evidence: <what>`.";
export const CONSULT_DESCRIPTION =
	"Get a second opinion on one question from an expert in a fresh context at maximum thinking effort. It has no tools and sees only the question and the evidence you pass, so quote what it needs. It may answer `need more evidence: X`.";
export const QUESTION_DESCRIPTION = "The question for the expert.";
export const EVIDENCE_DESCRIPTION = `Every excerpt the expert needs, at most ${MAX_EVIDENCE_BYTES} bytes in total. It cannot see the session.`;

/**
 * Throws when the evidence is over the byte limit.
 * @param {string[]} evidence
 */
export function checkEvidence(evidence) {
	const encoder = new TextEncoder();
	const size = evidence.reduce((total, text) => total + encoder.encode(text).length, 0);
	if (size > MAX_EVIDENCE_BYTES) throw new Error(`evidence is ${size} bytes, over the ${MAX_EVIDENCE_BYTES} limit`);
}

/**
 * The message the expert reads.
 * @param {string} question
 * @param {string[]} evidence
 */
export const expertMessage = (question, evidence) => [question, ...evidence.map((text, index) => `Evidence ${index + 1}:\n${text}`)].join("\n\n");
