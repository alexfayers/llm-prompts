// Adds the consult tool, which asks a tool-less expert one question with the evidence given, in a fresh context.
import {
  CONSULT_DESCRIPTION,
  EVIDENCE_DESCRIPTION,
  EXPERT_PROMPT,
  MOD_EXPERT_MODEL,
  NO_ANSWER_MESSAGE,
  QUESTION_DESCRIPTION,
  checkEvidence,
  expertMessage,
} from '../core/consult.js'

export async function registerTools($) {
  await $.tool.register({
    name: 'consult',
    description: CONSULT_DESCRIPTION,
    inputSchema: {
      type: 'object',
      properties: {
        question: { type: 'string', description: QUESTION_DESCRIPTION },
        evidence: { type: 'array', items: { type: 'string' }, description: EVIDENCE_DESCRIPTION },
      },
      required: ['question', 'evidence'],
    },
  })
}

export function register(on) {
  on('tool.call', { tool: 'mcp__fai__consult' }, async ($, e) => {
    try {
      checkEvidence(e.evidence)
      const answer = await $.model.complete({ model: MOD_EXPERT_MODEL, system: EXPERT_PROMPT, prompt: expertMessage(e.question, e.evidence) })
      if (!answer.isAnswered) return { result: answer.reason ?? NO_ANSWER_MESSAGE }
      return { result: answer.text || NO_ANSWER_MESSAGE }
    } catch (error) {
      return { result: error.message }
    }
  })
}
