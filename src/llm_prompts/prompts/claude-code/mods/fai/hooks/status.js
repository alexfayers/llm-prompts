// Shows context use, the prompt cache and the pending asks as rows of the status line, adds the asks tool to pin and resolve them, and answers /asks and /state without a model turn.
import { askEvent, askLines, listAsks, openAsks } from '../core/asks.js'
import { askRows, formatGit, GIT_STATUS_ARGS, group, usageRow } from '../core/status.js'

const events = []

function statusRows(usage, now) {
  const asks = openAsks(events)
  const rows = [usageRow(usage, now)]
  if (asks.length > 0) rows.push('asks: ' + askLines(asks).join(' | '))
  return rows
}

async function readGit($) {
  try {
    const result = await $.process.run(GIT_STATUS_ARGS, { cwd: await $.session.root() })
    return result.exitCode === 0 ? result.stdout : undefined
  } catch {
    return undefined
  }
}

const stateView = async ($) => [`git: ${formatGit(await readGit($))}`, ...group('waiting on you', askRows(openAsks(events)))].join('\n')

export async function registerTools($) {
  await $.tool.register({
    name: 'asks',
    description:
      'Pin an action or decision only the user can take (add, which returns its id), or remove it by that id once answered (resolve). Pinned asks show under the prompt.',
    inputSchema: {
      type: 'object',
      properties: {
        action: { type: 'string', enum: ['add', 'resolve'] },
        text: { type: 'string', description: 'The ask. Only with add' },
        id: { type: 'string', description: 'The ask to resolve. Only with resolve' },
      },
      required: ['action'],
    },
  })
  await $.command.register({ name: 'asks', description: 'List the pending asks' })
  await $.command.register({ name: 'state', description: 'Show the git branch and the pending asks' })
}

export function register(on) {
  on('command.run', { command: 'asks' }, async () => ({ text: listAsks(events) }))
  on('command.run', { command: 'state' }, async ($) => ({ text: await stateView($) }))

  on('tool.call', { tool: 'mcp__fai__asks' }, async ($, e) => {
    try {
      const { event, confirmation } = askEvent(events, e)
      events.push(event)
      $.ui.invalidate('ui.render')
      return { result: confirmation }
    } catch (error) {
      return { result: error.message }
    }
  })

  on('session.measure', async ($, e, next) => {
    $.ui.invalidate('ui.render')
    return next(e)
  })

  on('ui.render', { component: 'StatusLine' }, async ($, e, next) => {
    const rows = statusRows(await $.session.usage(), await $.clock.now())
    const text = [e.props.text, ...rows].filter(Boolean).join('\n')
    return next({ ...e, props: { ...e.props, text } })
  })
}
