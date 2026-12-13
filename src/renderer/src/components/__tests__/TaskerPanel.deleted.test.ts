// @vitest-environment happy-dom
// The Tasker panel's two tabs: Schedules (the existing content) and Deleted —
// the restorable list, its time left, Restore, a failed restore's toast, rows
// leaving on their own once their time is up, and the refresh triggers.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { ref, type Component } from 'vue'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../../composables/useBackend'
import type { SchedulerJob } from '../../lib/schedulerJobs'
import { TRASH_TOAST_DEBOUNCE_MS, TRASH_TOAST_KEY } from '../../lib/schedulerTrashToast'

const t = (key: string, params?: Record<string, unknown>): string =>
  params ? i18n.global.t(key, params) : i18n.global.t(key)

const HOUR = 3_600_000
const NOW = 1_900_000_000_000

const wire = {
  calls: [] as { type: string; payload: Record<string, unknown> }[],
  trash: [] as { job: SchedulerJob; deleted_at: number; restore_until: number }[],
  restoreOk: true,
  listeners: new Map<string, Set<(p: unknown) => void>>(),
}

function job(id: string, name: string): SchedulerJob {
  return {
    id,
    name,
    enabled: true,
    schedule: { kind: 'daily', at: '09:00', tz: 'UTC' },
    action: { kind: 'message', workspace: '/w', pane_id: 'p', pane_name: 'x', text: 'hi' },
    policy: { catch_up: 'once', max_runs_per_day: 24 },
    state: {},
  } as SchedulerJob
}

function fakeBackend(): ReturnType<typeof useBackend> {
  return {
    status: ref('connected'),
    send: vi.fn(async (type: string, payload: Record<string, unknown> = {}) => {
      wire.calls.push({ type, payload })
      let body: unknown = { ok: true }
      if (type === 'scheduler.list') body = { ok: true, jobs: [] }
      else if (type === 'scheduler.trash.list') body = { ok: true, trash: wire.trash }
      else if (type === 'scheduler.trash.restore') body = wire.restoreOk ? { ok: true } : { ok: false, error: 'x' }
      else if (type === 'executions.list')
        body = { platform: 'darwin', scanned_at: 1, crontab: { supported: true, error: null, entries: [] },
          launch_agents: { supported: true, error: null, agents: [] } }
      return { id: 'r', type, ok: true, payload: body, error: null, timestamp: '' }
    }),
    on: (type: string, cb: (p: unknown) => void) => {
      let set = wire.listeners.get(type)
      if (!set) wire.listeners.set(type, (set = new Set()))
      set.add(cb)
      return () => set!.delete(cb)
    },
  } as unknown as ReturnType<typeof useBackend>
}

function emit(type: string, payload: unknown): void {
  for (const cb of wire.listeners.get(type) ?? []) cb(payload)
}
const callsOf = (type: string) => wire.calls.filter((c) => c.type === type)

let TaskerPanel: Component
/** The panel's own copy: vi.resetModules gives every test fresh toast state. */
let notify: ReturnType<typeof useNotify>
const shownStyle = (w: VueWrapper, sel: string): string => (w.get(sel).element as HTMLElement).style.display

describe('TaskerPanel — Deleted tab', () => {
  let wrapper: VueWrapper | undefined

  beforeEach(async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setInterval', 'clearInterval'] })
    vi.setSystemTime(NOW)
    vi.resetModules()
    TaskerPanel = ((await import('../TaskerPanel.vue')) as { default: Component }).default
    notify = (await import('@navide/plugin-ui/foundation')).useNotify()
    wire.calls.length = 0
    wire.listeners.clear()
    wire.restoreOk = true
    wire.trash = [
      { job: job('a', 'nightly'), deleted_at: NOW - HOUR / 2, restore_until: NOW + 23.5 * HOUR },
      { job: job('b', 'weekly'), deleted_at: NOW - 23.5 * HOUR, restore_until: NOW + 20 * 60_000 },
    ]
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    for (const toast of [...notify.toasts.value]) notify.dismissToast(toast.id)
    vi.useRealTimers()
  })

  async function openDeleted(): Promise<VueWrapper> {
    wrapper = mount(TaskerPanel, { props: { backend: fakeBackend() }, global: { plugins: [i18n], stubs: { teleport: true } } })
    await flushPromises()
    await wrapper.get('[data-tab="deleted"]').trigger('click')
    await flushPromises()
    return wrapper
  }

  it('opens on Schedules and lists nothing deleted until the Deleted tab is shown', async () => {
    wrapper = mount(TaskerPanel, { props: { backend: fakeBackend() }, global: { plugins: [i18n], stubs: { teleport: true } } })
    await flushPromises()
    expect(wrapper.get('[data-tab="jobs"]').attributes('aria-selected')).toBe('true')
    expect(shownStyle(wrapper, '.tk-bar')).not.toBe('none')
    expect(wrapper.find('[data-test="deleted-list"]').exists()).toBe(false)
    expect(callsOf('scheduler.trash.list')).toHaveLength(0)
  })

  it('lists each deleted schedule with its time left, newest first', async () => {
    const w = await openDeleted()
    expect(callsOf('scheduler.trash.list')).toHaveLength(1)
    expect(shownStyle(w, '.tk-bar')).toBe('none')
    const rows = w.findAll('[data-deleted-id]')
    expect(rows.map((r) => r.get('.tk-name').text())).toEqual(['nightly', 'weekly'])
    expect(rows[0].get('.tk-desc').text()).toBe(t('scheduler.deleted.hours-left', { n: 23 }))
    expect(rows[1].get('.tk-desc').text()).toBe(t('scheduler.deleted.minutes-left', { n: 20 }))
  })

  it('shows one line when nothing is deleted', async () => {
    wire.trash = []
    const w = await openDeleted()
    expect(w.get('[data-test="deleted-empty"]').text()).toBe(t('scheduler.deleted.empty'))
  })

  it('restores a row and reads the list again', async () => {
    const w = await openDeleted()
    wire.trash = wire.trash.slice(1)
    await w.get('[data-deleted-id="a"] [data-test="restore"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.trash.restore').map((c) => c.payload)).toEqual([{ id: 'a' }])
    expect(callsOf('scheduler.trash.list')).toHaveLength(2)
    expect(w.findAll('[data-deleted-id]').map((r) => r.attributes('data-deleted-id'))).toEqual(['b'])
  })

  it('says so in a toast when a restore fails', async () => {
    wire.restoreOk = false
    const w = await openDeleted()
    await w.get('[data-deleted-id="b"] [data-test="restore"]').trigger('click')
    await flushPromises()
    const shown = notify.toasts.value.at(-1)
    expect(shown?.type).toBe('error')
    expect(shown?.message).toBe(t('scheduler.deleted.restore-failed', { name: 'weekly' }))
  })

  it('drops a row on its own once its time is up', async () => {
    const w = await openDeleted()
    expect(w.findAll('[data-deleted-id]')).toHaveLength(2)
    vi.advanceTimersByTime(21 * 60_000)
    await flushPromises()
    expect(w.findAll('[data-deleted-id]').map((r) => r.attributes('data-deleted-id'))).toEqual(['a'])
    expect(callsOf('scheduler.trash.list')).toHaveLength(1)
  })

  it('reads the list again on a change while the tab is shown, not while it is hidden', async () => {
    const w = await openDeleted()
    emit('scheduler.changed', { jobs: [] })
    emit('scheduler.trashed', { id: 'c', name: 'c' })
    await flushPromises()
    expect(callsOf('scheduler.trash.list')).toHaveLength(3)
    await w.get('[data-tab="jobs"]').trigger('click')
    emit('scheduler.changed', { jobs: [] })
    await flushPromises()
    expect(callsOf('scheduler.trash.list')).toHaveLength(3)
  })

  it('shows one delete toast per window however many panels listen, and its Restore restores', async () => {
    const backend = fakeBackend()
    const opts = { props: { backend }, global: { plugins: [i18n], stubs: { teleport: true } } }
    wrapper = mount(TaskerPanel, opts)
    const second = mount(TaskerPanel, opts)
    await flushPromises()
    emit('scheduler.trashed', { id: 'a', name: 'nightly' })
    emit('scheduler.trashed', { id: 'b', name: 'weekly' })
    await new Promise((resolve) => setTimeout(resolve, TRASH_TOAST_DEBOUNCE_MS + 50))
    const shown = notify.toasts.value.filter((toast) => toast.key === TRASH_TOAST_KEY)
    expect(shown.map((toast) => toast.message)).toEqual([t('scheduler.deleted.toast-many', { n: 2 })])
    shown[0].action!.run()
    await flushPromises()
    expect(callsOf('scheduler.trash.restore').map((c) => c.payload)).toEqual([{ id: 'a' }, { id: 'b' }])
    second.unmount()
  })
})
