// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import { useNotify } from '@navide/plugin-ui/foundation'
import { CHANGE_REQUEST_EVENT, useChangeRequests, type ChangeRequest } from '../useChangeRequests'

// The notices of waiting requests on the real toast list (useNotify is not
// replaced here): which are up, and whether they go on their own.

const NOW = 1_800_000_000_000

function request(id: string, over: Partial<ChangeRequest> = {}): ChangeRequest {
  return {
    request_id: id,
    kind: 'scheduler.remove',
    requester: { kind: 'pane', pane_id: 'p1', pane_name: 'lead' },
    items: [{ id: 'a', checked: true }],
    status: 'pending',
    created_at: NOW / 1000,
    expires_at: NOW / 1000 + 900,
    card: { en: { title: `ask ${id}`, lines: [], items: [{ id: 'a', lines: ['A'] }] } },
    ...over,
  }
}

function harness(listed: ChangeRequest[], statusBar: boolean) {
  const handlers = new Map<string, (payload: unknown) => void>()
  const backend = {
    send: vi.fn(async (type: string) =>
      type === 'change_gate.request.list' ? { ok: true, payload: { ok: true, requests: listed } } : { ok: false }),
    on: (type: string, cb: (payload: unknown) => void) => {
      handlers.set(type, cb)
      return () => handlers.delete(type)
    },
    status: ref('connected'),
  }
  const gone = new Set<string>()
  const names: Record<string, string> = { p1: 'site', p2: 'admin' }
  const ui = { openBell: vi.fn(() => { ui.bellOpen.value = true }), showPane: vi.fn(), hasPane: (id: string) => !gone.has(id), bellShown: ref(statusBar), bellOpen: ref(false), shownPanes: ref(new Set<string>()), startWaits: ref(new Map<string, string>()), paneName: (id: string) => names[id] ?? '', gone }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const api = useChangeRequests(backend as any, ui)
  return { api, ui, emit: (r: ChangeRequest) => handlers.get(CHANGE_REQUEST_EVENT)?.(r) }
}

const notify = useNotify()
const up = () => notify.toasts.value.filter((toast) => toast.key?.startsWith('gate-ask:')).map((toast) => toast.key)
const flush = async () => {
  await Promise.resolve()
  await Promise.resolve()
  await nextTick()
}

describe('useChangeRequests: the notices on the toast list', () => {
  let h: ReturnType<typeof harness>
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(NOW)
  })
  afterEach(() => {
    h.api.dispose()
    for (const toast of [...notify.toasts.value]) notify.dismissToast(toast.id)
    vi.useRealTimers()
  })

  it('goes after a moment beside the bell', async () => {
    h = harness([], true)
    await flush()
    h.emit(request('r1'))
    expect(up()).toEqual(['gate-ask:r1'])
    vi.advanceTimersByTime(4_100)
    expect(up()).toEqual([])
    expect(h.api.bellWaiting.value).toBe(true)
  })

  it('stays with the status bar hidden, until the request ends', async () => {
    h = harness([request('old')], false)
    await flush()
    h.emit(request('r1'))
    vi.advanceTimersByTime(600_000)
    expect(up()).toEqual(['gate-ask:old', 'gate-ask:r1'])
    h.emit(request('r1', { status: 'rejected' }))
    expect(up()).toEqual(['gate-ask:old'])
    vi.advanceTimersByTime(301_000) // 'old' expires.
    expect(up()).toEqual([])
  })

  it('stays when the status bar is hidden while the timed notice is still up', async () => {
    h = harness([], true)
    await flush()
    h.emit(request('r1'))
    vi.advanceTimersByTime(2_000)
    h.ui.bellShown.value = false
    await nextTick()
    vi.advanceTimersByTime(60_000)
    expect(up()).toEqual(['gate-ask:r1'])
  })

  it('is back once the popover "View" opened is closed with the request still waiting', async () => {
    h = harness([], false)
    await flush()
    h.emit(request('r1'))
    const shown = notify.toasts.value.find((toast) => toast.key === 'gate-ask:r1')!
    // What the toast host does on "View": the button's action, then the toast goes.
    shown.action!.run()
    notify.dismissToast(shown.id)
    await nextTick()
    expect(h.ui.openBell).toHaveBeenCalledTimes(1)
    expect(up()).toEqual([])
    h.ui.bellOpen.value = false // Esc, a click outside, or going to the pane.
    await nextTick()
    expect(up()).toEqual(['gate-ask:r1'])
    vi.advanceTimersByTime(60_000)
    expect(up()).toEqual(['gate-ask:r1'])
  })

  it('is not back after the popover closes on an answered request, nor beside the bell', async () => {
    h = harness([], false)
    await flush()
    h.emit(request('r1'))
    h.ui.bellOpen.value = true
    await nextTick()
    h.emit(request('r1', { status: 'approved' }))
    h.ui.bellOpen.value = false
    await nextTick()
    expect(up()).toEqual([])
    h.ui.bellShown.value = true
    await nextTick()
    h.emit(request('r2'))
    vi.advanceTimersByTime(4_100)
    h.ui.bellOpen.value = true
    await nextTick()
    h.ui.bellOpen.value = false
    await nextTick()
    expect(up()).toEqual([])
  })

  describe('a pane whose CLI has not started', () => {
    // As the backend files it: the pane that asked and its folder, no name.
    const start = (id: string, paneId = 'p1') =>
      request(id, { kind: 'folder.start', requester: { kind: 'pane', pane_id: paneId, workspace: '/w' } })
    const titleOf = (id: string) => notify.toasts.value.find((toast) => toast.key === `gate-ask:${id}`)?.title ?? ''

    it('keeps the start in a new folder on its pane: no notice, not in the bell, no dot', async () => {
      h = harness([], true)
      h.ui.shownPanes.value = new Set(['p1'])
      await flush()
      h.emit(start('r1'))
      expect(h.api.byPane.value.p1?.map((e) => e.request.request_id)).toEqual(['r1'])
      expect(h.api.inBell.value).toEqual([])
      expect(h.api.bellWaiting.value).toBe(false)
      expect(up()).toEqual([])
    })

    it('puts every request of a pane whose CLI runs in the bell, never on the pane', async () => {
      h = harness([], true)
      h.ui.shownPanes.value = new Set(['p1'])
      await flush()
      h.emit(request('r1'))
      h.emit(request('r2', { kind: 'plan.pin' }))
      expect(h.api.byPane.value).toEqual({})
      expect(h.api.inBell.value.map((e) => e.request.request_id).sort()).toEqual(['r1', 'r2'])
      expect(up().sort()).toEqual(['gate-ask:r1', 'gate-ask:r2'])
    })

    it('has it in the bell with a notice while this window does not show the pane', async () => {
      h = harness([], true)
      await flush()
      h.emit(start('r1'))
      expect(h.api.byPane.value).toEqual({})
      expect(h.api.inBell.value.map((e) => e.request.request_id)).toEqual(['r1'])
      expect(up()).toEqual(['gate-ask:r1'])
      // The pane comes on screen: the card is there, its notice goes.
      h.ui.shownPanes.value = new Set(['p1'])
      await nextTick()
      expect(h.api.byPane.value.p1).toHaveLength(1)
      expect(h.api.inBell.value).toEqual([])
      expect(up()).toEqual([])
    })

    it('with no bell says so once the pane is off screen, and not while it is on it', async () => {
      h = harness([], false)
      h.ui.shownPanes.value = new Set(['p1'])
      await flush()
      h.emit(start('r1'))
      expect(up()).toEqual([])
      h.ui.shownPanes.value = new Set()
      await nextTick()
      expect(up()).toEqual(['gate-ask:r1'])
      h.ui.shownPanes.value = new Set(['p1'])
      await nextTick()
      expect(up()).toEqual([])
    })

    it('says so the first time its card leaves the pane for the bell, and not at every switch after', async () => {
      h = harness([], true)
      h.ui.shownPanes.value = new Set(['p1'])
      await flush()
      h.emit(start('r1'))
      expect(up()).toEqual([])
      // The user goes to another tab: the card is in the bell now.
      h.ui.shownPanes.value = new Set()
      await nextTick()
      expect(h.api.inBell.value.map((e) => e.request.request_id)).toEqual(['r1'])
      expect(up()).toEqual(['gate-ask:r1'])
      // Back: the card is on the pane, the notice goes.
      h.ui.shownPanes.value = new Set(['p1'])
      await nextTick()
      expect(up()).toEqual([])
      // Away again: the dot is there, no second notice.
      h.ui.shownPanes.value = new Set()
      await nextTick()
      expect(h.api.bellWaiting.value).toBe(true)
      expect(up()).toEqual([])
    })

    it('leaves alone a card that was never on its pane when other panes come and go', async () => {
      h = harness([start('r1')], true)
      await h.api.refresh()
      expect(up()).toEqual([])
      h.ui.shownPanes.value = new Set(['p9'])
      await nextTick()
      h.ui.shownPanes.value = new Set()
      await nextTick()
      expect(up()).toEqual([])
    })

    it('with no bell leaves closed notices closed when the panes on screen change', async () => {
      h = harness([], false)
      await flush()
      h.emit(request('r1'))
      h.emit(request('r2', { kind: 'plan.pin' }))
      expect(up().sort()).toEqual(['gate-ask:r1', 'gate-ask:r2'])
      // The user closes both.
      for (const toast of [...notify.toasts.value]) notify.dismissToast(toast.id)
      expect(up()).toEqual([])
      // Another pane, another page, a pane opened or closed: the set is a new one each time.
      h.ui.shownPanes.value = new Set(['p1'])
      await nextTick()
      h.ui.shownPanes.value = new Set(['p1', 'p9'])
      await nextTick()
      h.ui.shownPanes.value = new Set()
      await nextTick()
      expect(up()).toEqual([])
    })

    it('shows the card on every pane waiting for that folder, and none of them leaves it to the bell', async () => {
      h = harness([], true)
      h.ui.startWaits.value = new Map([['p1', '/w'], ['p2', '/w'], ['p3', '/elsewhere']])
      h.ui.shownPanes.value = new Set(['p1', 'p2', 'p3'])
      await flush()
      h.emit(start('r1'))
      expect(Object.keys(h.api.byPane.value).sort()).toEqual(['p1', 'p2'])
      expect(h.api.byPane.value.p2?.[0].request.request_id).toBe('r1')
      expect(h.api.inBell.value).toEqual([])
      expect(up()).toEqual([])
      // The first one goes off screen: the card stays on the second, still no notice.
      h.ui.shownPanes.value = new Set(['p2'])
      await nextTick()
      expect(Object.keys(h.api.byPane.value)).toEqual(['p2'])
      expect(h.api.inBell.value).toEqual([])
      expect(up()).toEqual([])
    })

    it('keeps the card on the second pane once the first is closed', async () => {
      h = harness([], true)
      h.ui.startWaits.value = new Map([['p1', '/w'], ['p2', '/w']])
      h.ui.shownPanes.value = new Set(['p1', 'p2'])
      await flush()
      h.emit(start('r1'))
      h.ui.gone.add('p1')
      h.ui.startWaits.value = new Map([['p2', '/w']])
      h.ui.shownPanes.value = new Set(['p2'])
      await nextTick()
      expect(Object.keys(h.api.byPane.value)).toEqual(['p2'])
      expect(h.api.inBell.value).toEqual([])
      expect(up()).toEqual([])
      expect(h.api.actions.askingPane(start('r1'))).toBe('p2')
    })

    it('moves the card onto a pane that starts waiting for that folder later', async () => {
      h = harness([], true)
      h.ui.startWaits.value = new Map([['p1', '/w']])
      h.ui.shownPanes.value = new Set(['p2'])
      await flush()
      h.emit(start('r1'))
      expect(up()).toEqual(['gate-ask:r1'])
      h.ui.startWaits.value = new Map([['p1', '/w'], ['p2', '/w']])
      await nextTick()
      expect(Object.keys(h.api.byPane.value)).toEqual(['p2'])
      expect(up()).toEqual([])
    })

    it('names in its notice the pane that asked, else the next one here waiting for that folder', async () => {
      h = harness([], true)
      h.ui.startWaits.value = new Map([['p1', '/w'], ['p2', '/w']])
      await flush()
      h.emit(start('r1'))
      expect(titleOf('r1')).toContain('site')
      h.ui.gone.add('p1')
      h.ui.startWaits.value = new Map([['p2', '/w']])
      h.emit(start('r2'))
      expect(titleOf('r2')).toContain('admin')
      // A request that brings its own name keeps it.
      h.emit(request('r3', { requester: { kind: 'pane', pane_id: 'p2', pane_name: 'lead' } }))
      expect(titleOf('r3')).toContain('lead')
    })

    it('names no pane in the notice of another kind that came without a name: its card says an outside tool asks', async () => {
      h = harness([], true)
      await flush()
      h.emit(request('r1', { requester: { kind: 'pane', pane_id: 'p1' } }))
      expect(up()).toEqual(['gate-ask:r1'])
      expect(titleOf('r1')).toBe('')
    })

    it('reads on connecting the same way: on the pane, no notice', async () => {
      h = harness([start('r1'), request('r2')], true)
      h.ui.shownPanes.value = new Set(['p1'])
      await h.api.refresh()
      expect(Object.keys(h.api.byPane.value)).toEqual(['p1'])
      expect(h.api.inBell.value.map((e) => e.request.request_id)).toEqual(['r2'])
    })
  })

  describe('with the popover open', () => {
    it('takes the notices down as it opens, and puts up none while it is', async () => {
      h = harness([], true)
      await flush()
      h.emit(request('r1'))
      h.emit(request('r2'))
      expect(up().sort()).toEqual(['gate-ask:r1', 'gate-ask:r2'])
      h.ui.bellOpen.value = true
      await nextTick()
      expect(up()).toEqual([])
      h.emit(request('r3'))
      expect(up()).toEqual([])
      expect(h.api.inBell.value).toHaveLength(3)
    })

    it('with no status bar puts the notices up again once it closes', async () => {
      h = harness([], false)
      await flush()
      h.emit(request('r1'))
      h.ui.bellOpen.value = true
      await nextTick()
      h.emit(request('r2'))
      expect(up()).toEqual([])
      h.ui.bellOpen.value = false
      await nextTick()
      expect(up().sort()).toEqual(['gate-ask:r1', 'gate-ask:r2'])
    })
  })
})
