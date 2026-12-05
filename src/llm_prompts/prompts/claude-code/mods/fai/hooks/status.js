// Shows context use, the prompt cache and the pending asks as rows of the status line, and adds the asks tool to pin and resolve them.
const ASK_ID_PREFIX = 'a'
const MS_PER_MINUTE = 60_000

let asks = []
let askCount = 0

function cacheLabel(cache, now) {
  if (!cache) return 'cache: none'
  if (!cache.isWarm || cache.expiresAt === undefined) return 'cache: cold'
  return 'cache: warm ' + Math.max(0, Math.ceil((cache.expiresAt - now) / MS_PER_MINUTE)) + 'm'
}

function statusRows(usage, now) {
  const percent = usage.context.percent === undefined ? '-' : usage.context.percent + '%'
  const rows = ['ctx ' + percent + ' | ' + cacheLabel(usage.promptCache, now)]
  if (asks.length > 0) rows.push('asks: ' + asks.map((ask) => ask.id + ' ' + ask.text).join(' | '))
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
    return next(e)
  })

  on('tool.call', { tool: 'mcp__fai__asks' }, async ($, e) => {
    if (e.action === 'add') {
      if (!e.text) return { result: 'add needs text' }
      askCount += 1
      const id = ASK_ID_PREFIX + askCount
      asks.push({ id, text: e.text })
      $.ui.invalidate('ui.render')
      return { result: 'ask ' + id + ' pinned' }
    }
    if (!asks.some((ask) => ask.id === e.id)) return { result: 'no pending ask ' + e.id }
    asks = asks.filter((ask) => ask.id !== e.id)
    $.ui.invalidate('ui.render')
    return { result: 'ask ' + e.id + ' resolved' }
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
