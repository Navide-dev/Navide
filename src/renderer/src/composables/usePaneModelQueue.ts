// Mirrors the backend's pending model switches (lib/paneModelQueue) and tells the
// person at this window how one asked for here, or by an agent, ended. A chat's
// own switches are answered in that chat (and a made one is announced by
// channels.model_switched), so they are not repeated here.
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from './useBackend'
import { applyModelQueueEvent, queuedModelName, type ModelQueueEvent } from '../lib/paneModelQueue'

type Backend = Pick<ReturnType<typeof useBackend>, 'on'>

const CLEARED_KEYS: Record<string, string> = {
  gone: 'pane.rich.model.queue-cleared-gone',
  'cli-changed': 'pane.rich.model.queue-cleared-cli-changed',
  ended: 'pane.rich.model.queue-cleared-ended',
}

export function modelQueueToast(ev: ModelQueueEvent): { text: string; type: 'success' | 'error' | 'info' } | null {
  const t = i18n.global.t
  const args = { pane: ev.pane_name || ev.pane_id, model: queuedModelName(ev) }
  if (ev.state === 'cancelled' && ev.by === 'chat' && ev.origin !== 'chat') {
    return { text: t('pane.rich.model.queue-cancelled-chat', args), type: 'info' }
  }
  if (ev.origin === 'chat') return null
  if (ev.state === 'switched') return { text: t('pane.rich.model.queue-switched', args), type: 'success' }
  if (ev.state === 'failed') return { text: t('pane.rich.model.queue-failed', args), type: 'error' }
  if (ev.state === 'cleared' && CLEARED_KEYS[ev.reason ?? '']) {
    return { text: t(CLEARED_KEYS[ev.reason ?? ''], args), type: 'info' }
  }
  return null
}

export function usePaneModelQueue(backend: Backend): void {
  backend.on('pane.model_queue', (raw) => {
    const ev = raw as ModelQueueEvent | null
    if (!ev?.pane_id) return
    applyModelQueueEvent(ev)
    const toast = modelQueueToast(ev)
    if (toast) useNotify().toast(toast.text, { type: toast.type, duration: 8000 })
  })
}
