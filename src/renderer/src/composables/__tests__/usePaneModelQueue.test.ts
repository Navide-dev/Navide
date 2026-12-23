// How a queued model switch ending is told at the window: one asked for here or
// by an agent gets a notice; a chat's own is answered in that chat instead.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { modelQueueToast, usePaneModelQueue } from '../usePaneModelQueue'
import { hasQueuedModel, setQueuedModel } from '../../lib/paneModelQueue'

const t = i18n.global.t
const base = { pane_id: 'p1', pane_name: 'dev', model: 'opus', label: 'Opus 5.5', origin: 'window' }

afterEach(() => setQueuedModel('p1', null))

describe('modelQueueToast', () => {
  it('says the switch was made', () => {
    expect(modelQueueToast({ ...base, state: 'switched' })).toEqual({
      text: t('pane.rich.model.queue-switched', { pane: 'dev', model: 'Opus 5.5' }), type: 'success' })
  })

  it('says why a pending switch was dropped on its own', () => {
    for (const reason of ['gone', 'cli-changed', 'ended']) {
      expect(modelQueueToast({ ...base, state: 'cleared', reason })?.text)
        .toBe(t(`pane.rich.model.queue-cleared-${reason}`, { pane: 'dev', model: 'Opus 5.5' }))
    }
  })

  it('says a failed switch without the internal error text, effort included in the name', () => {
    const toast = modelQueueToast({ ...base, effort: 'high', state: 'failed', error: 'the restart did not happen (busy)' })
    expect(toast).toEqual({ text: t('pane.rich.model.queue-failed', { pane: 'dev', model: 'Opus 5.5 · high' }), type: 'error' })
    expect(toast?.text).not.toContain('busy')
  })

  it('says nothing of a cancel made here, or of a chat\'s own switch', () => {
    expect(modelQueueToast({ ...base, state: 'cancelled', by: 'window' })).toBeNull()
    expect(modelQueueToast({ ...base, origin: 'chat', state: 'switched' })).toBeNull()
    expect(modelQueueToast({ ...base, origin: 'chat', state: 'cleared', reason: 'gone' })).toBeNull()
  })

  it('says a switch asked for here was cancelled from a chat', () => {
    expect(modelQueueToast({ ...base, state: 'cancelled', by: 'chat' })?.text)
      .toBe(t('pane.rich.model.queue-cancelled-chat', { pane: 'dev', model: 'Opus 5.5' }))
  })
})

describe('usePaneModelQueue', () => {
  it('mirrors the events into the queue the chip and the message gate read', () => {
    let handler: ((raw: unknown) => void) | undefined
    usePaneModelQueue({ on: vi.fn((_type: string, cb: (raw: unknown) => void) => { handler = cb; return () => {} }) } as never)
    handler?.({ ...base, state: 'queued' })
    expect(hasQueuedModel('p1')).toBe(true)
    handler?.({ ...base, state: 'cancelled', by: 'window' })
    expect(hasQueuedModel('p1')).toBe(false)
  })
})
