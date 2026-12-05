// The one hooks module of the plugin: registers the hooks of each feature.
import { register as registerNoYap } from './no-yap.js'
import { register as registerStatus } from './status.js'

export function register(on) {
  registerStatus(on)
  registerNoYap(on)
}
