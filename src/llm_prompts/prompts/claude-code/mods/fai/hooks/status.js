// Shows context use, the prompt cache and the pending asks as rows of the status line, and adds the asks tool to pin and resolve them.
import { askEvent, askLines, listAsks, openAsks } from '../core/asks.js'
import { usageRow } from '../core/status.js'

const events = []

function statusRows(usage, now) {
  const asks = openAsks(events)
  const rows = [usageRow(usage, now)]
  if (asks.length > 0) rows.push('asks: ' + askLines(asks).join(' | '))
  return rows
}

export function register(on) {
  on('session.start', async ($, e, next) => {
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
    return next(e)
  })

  on('command.run', { command: 'asks' }, async () => ({ text: listAsks(events) }))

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
