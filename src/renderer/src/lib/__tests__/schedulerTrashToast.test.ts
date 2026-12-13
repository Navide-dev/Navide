import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import {
  createTrashToast,
  restoreLeftLabel,
  TRASH_TOAST_DEBOUNCE_MS,
  TRASH_TOAST_KEY,
  TRASH_TOAST_MS,
} from '../schedulerTrashToast'

const notify = useNotify()
const t = (key: string, params?: Record<string, unknown>): string =>
  params ? i18n.global.t(key, params) : i18n.global.t(key)

function trashToasts() {
  return notify.toasts.value.filter((toast) => toast.key === TRASH_TOAST_KEY)
}

describe('schedulerTrashToast', () => {
  let restored: string[]
  let failing: Set<string>
  let toaster: ReturnType<typeof createTrashToast>

  beforeEach(() => {
    vi.useFakeTimers()
    restored = []
    failing = new Set()
    toaster = createTrashToast({
      notify,
      t,
      restore: async (id) => {
        restored.push(id)
        return !failing.has(id)
      },
    })
  })

  afterEach(() => {
    toaster.dispose()
    for (const toast of [...notify.toasts.value]) notify.dismissToast(toast.id)
    vi.useRealTimers()
  })

  it('names a single deletion and restores it', async () => {
    toaster.push({ id: 'a', name: 'nightly' })
    expect(trashToasts()).toHaveLength(0)
    vi.advanceTimersByTime(TRASH_TOAST_DEBOUNCE_MS)
    const [toast] = trashToasts()
    expect(toast.message).toBe(t('scheduler.deleted.toast-one', { name: 'nightly' }))
    expect(toast.action?.label).toBe(t('scheduler.deleted.restore'))
    toast.action!.run()
    await vi.advanceTimersByTimeAsync(1)
    expect(restored).toEqual(['a'])
  })

  it('merges a burst of deletions into one toast that restores them all', async () => {
    for (let i = 1; i <= 8; i++) {
      toaster.push({ id: `j${i}`, name: `job ${i}` })
      vi.advanceTimersByTime(100)
    }
    vi.advanceTimersByTime(TRASH_TOAST_DEBOUNCE_MS)
    expect(trashToasts()).toHaveLength(1)
    expect(trashToasts()[0].message).toBe(t('scheduler.deleted.toast-many', { n: 8 }))
    trashToasts()[0].action!.run()
    await vi.advanceTimersByTimeAsync(1)
    expect(restored).toEqual(['j1', 'j2', 'j3', 'j4', 'j5', 'j6', 'j7', 'j8'])
  })

  it('adds a later deletion to the toast still on screen, and starts over once it is gone', () => {
    toaster.push({ id: 'a', name: 'a' })
    vi.advanceTimersByTime(TRASH_TOAST_DEBOUNCE_MS)
    toaster.push({ id: 'b', name: 'b' })
    vi.advanceTimersByTime(TRASH_TOAST_DEBOUNCE_MS)
    expect(trashToasts().map((toast) => toast.message)).toEqual([t('scheduler.deleted.toast-many', { n: 2 })])
    vi.advanceTimersByTime(TRASH_TOAST_MS)
    expect(trashToasts()).toHaveLength(0)
    toaster.push({ id: 'c', name: 'third' })
    vi.advanceTimersByTime(TRASH_TOAST_DEBOUNCE_MS)
    expect(trashToasts().map((toast) => toast.message)).toEqual([t('scheduler.deleted.toast-one', { name: 'third' })])
  })

  it('reports what could not be restored', async () => {
    failing = new Set(['b', 'c'])
    for (const id of ['a', 'b', 'c']) toaster.push({ id, name: id })
    vi.advanceTimersByTime(TRASH_TOAST_DEBOUNCE_MS)
    trashToasts()[0].action!.run()
    await vi.advanceTimersByTimeAsync(1)
    const errors = notify.toasts.value.filter((toast) => toast.type === 'error')
    expect(errors.map((toast) => toast.message)).toEqual([t('scheduler.deleted.restore-failed-many', { n: 2 })])
  })

  it('counts whole hours, then whole minutes, never 0', () => {
    const now = 1_000_000
    expect(restoreLeftLabel(t, now + 23.9 * 3_600_000, now)).toBe(t('scheduler.deleted.hours-left', { n: 23 }))
    expect(restoreLeftLabel(t, now + 59.9 * 60_000, now)).toBe(t('scheduler.deleted.minutes-left', { n: 59 }))
    expect(restoreLeftLabel(t, now + 1_000, now)).toBe(t('scheduler.deleted.minutes-left', { n: 1 }))
  })
})
