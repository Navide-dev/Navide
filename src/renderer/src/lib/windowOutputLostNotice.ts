import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import { createOutputLostNotice } from './outputLostNotice'

/** The window's one lost-output notice, shared by every pane: a stall drops
 *  output for several panes at once, and they are named in one notice. */
export const windowOutputLostNotice = createOutputLostNotice((names) => {
  useNotify().toast(
    i18n.global.t('pane.terminal.output-lost', { panes: names.join(', ') }),
    { type: 'info' }
  )
})
