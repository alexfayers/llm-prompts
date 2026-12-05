// The one hooks module of the plugin: registers the hooks of each feature.
import { register as registerConsult, registerTools as registerConsultTools } from './consult.js'
import { register as registerNoYap } from './no-yap.js'
import { register as registerStatus, registerTools as registerStatusTools } from './status.js'

export function register(on) {
  on('session.start', async ($, e, next) => {
    await registerConsultTools($)
    await registerStatusTools($)
    return next(e)
  })
  registerStatus(on)
  registerNoYap(on)
  registerConsult(on)
}
