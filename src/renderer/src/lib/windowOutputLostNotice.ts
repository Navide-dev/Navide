import { unref } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import { createOutputLostNotice, paneListText } from './outputLostNotice'

/** The window's one lost-output notice, shared by every pane: a stall drops
 *  output for several panes at once, and they are named in one notice. */
export const windowOutputLostNotice = createOutputLostNotice((names) => {
  const panes = paneListText(names, String(unref(i18n.global.locale)), (count) =>
    i18n.global.t('pane.terminal.output-lost-more', { count })
  )
  useNotify().toast(i18n.global.t('pane.terminal.output-lost', { panes }), { type: 'info' })
})
