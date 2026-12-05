// Adds the no-yap state to the prompt that turns the mode on or off, so the model keeps the mode the user sets with "use no-yap" or "stop no-yap".
import { noYapState, noYapSwitch } from '../core/no-yap.js'

let mode
let told

export function register(on) {
  on('prompt.submit', async ($, e, next) => {
    if (e.command) return next(e)
    mode = noYapSwitch(e.text) ?? mode
    if (mode === undefined || mode === told) return next(e)
    told = mode
    return next({ ...e, context: [...(e.context ?? []), noYapState(mode)] })
  })
}
