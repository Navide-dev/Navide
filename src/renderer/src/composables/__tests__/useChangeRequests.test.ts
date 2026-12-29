// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'

const toast = vi.hoisted(() => vi.fn())
/** The notices on screen (a `gate-ask:` one per announced request) and the ids taken down. */
const shownToasts = vi.hoisted(() => ({ value: [] as Array<{ id: number; key?: string }> }))
const dismissToast = vi.hoisted(() => vi.fn())
vi.mock('@navide/plugin-ui/foundation', async (importOriginal) => {
  const real = await importOriginal<typeof import('@navide/plugin-ui/foundation')>()
  return { ...real, useNotify: () => ({ ...real.useNotify(), toast, toasts: shownToasts, dismissToast }) }
})

import {
  CHANGE_EXECUTED_EVENT,
  CHANGE_REQUEST_EVENT,
  FAILED_NOTICE_MS,
  cardFor,
  useChangeRequests,
  type ChangeRequest,
} from '../useChangeRequests'

const NOW = 1_800_000_000_000

function request(id: string, over: Partial<ChangeRequest> = {}): ChangeRequest {
  return {
    request_id: id,
    kind: 'scheduler.remove',
    requester: { kind: 'pane', pane_id: 'p1', pane_name: 'lead' },
    items: [{ id: 'a', checked: true }, { id: 'b', checked: true }],
    status: 'pending',
    created_at: NOW / 1000,
    expires_at: NOW / 1000 + 900,
    card: {
      'zh-TW': { title: 'lead 想刪除 2 個排程，要執行嗎？', lines: [], items: [{ id: 'a', lines: ['甲'] }, { id: 'b', lines: ['乙'] }] },
      en: { title: 'lead wants to delete 2 schedules. Go ahead?', lines: [], items: [{ id: 'a', lines: ['A'] }, { id: 'b', lines: ['B'] }] },
    },
    ...over,
  }
}

function harness(listed: ChangeRequest[] = [], bell = true) {
  const handlers = new Map<string, (payload: unknown) => void>()
  const decideReplies: unknown[] = []
  const send = vi.fn(async (type: string, payload?: Record<string, unknown>) => {
    if (type === 'change_gate.request.list') return { ok: true, payload: { ok: true, requests: listed } }
    if (type === 'change_gate.request.decide') {
      const next = decideReplies.shift()
      if (next instanceof Error) throw next
      return { ok: true, payload: next ?? { ok: true, status: payload?.approve ? 'completed' : 'rejected' } }
    }
    return { ok: false }
  })
  const backend = {
    send,
    on: (type: string, cb: (payload: unknown) => void) => {
      handlers.set(type, cb)
      return () => handlers.delete(type)
    },
    status: ref('connected'),
  }
  const ui = { openBell: vi.fn(), showPane: vi.fn(), hasPane: vi.fn((id: string) => id === 'p1'), bellShown: ref(bell), bellOpen: ref(false), shownPanes: ref(new Set<string>()), startWaits: ref(new Map<string, string>()), paneName: () => '' }
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const api = useChangeRequests(backend as any, ui)
  const emit = (r: ChangeRequest) => handlers.get(CHANGE_REQUEST_EVENT)?.(r)
  const executed = (p: unknown) => handlers.get(CHANGE_EXECUTED_EVENT)?.(p)
  return { api, send, emit, executed, ui, backend, decideReplies }
}

const flush = async () => {
  await Promise.resolve()
  await Promise.resolve()
  await nextTick()
}

describe('useChangeRequests', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(NOW)
  })
  afterEach(() => vi.useRealTimers())

  it('loads what is waiting when it connects, and again after a reconnect', async () => {
    const { api, send, backend } = harness([request('r1')])
    await flush()
    expect(send).toHaveBeenCalledWith('change_gate.request.list')
    expect(api.entries.value.map((e) => e.request.request_id)).toEqual(['r1'])
    expect(api.entries.value[0].selected).toEqual(['a', 'b'])
    backend.status.value = 'disconnected'
    await nextTick()
    backend.status.value = 'connected'
    await flush()
    expect(send.mock.calls.filter(([t]) => t === 'change_gate.request.list')).toHaveLength(2)
    api.dispose()
  })

  /** The backend turns the list down until this window has proven itself. */
  const refusing = (send: ReturnType<typeof harness>['send'], times: number, listed: ChangeRequest[]) => {
    const asked = vi.fn()
    send.mockImplementation(async (type: string) => {
      if (type !== 'change_gate.request.list') return { ok: false }
      asked()
      return (asked.mock.calls.length <= times
        ? { ok: false, payload: null, error: { code: 'FORBIDDEN' } }
        : { ok: true, payload: { ok: true, requests: listed } }) as never
    })
    return asked
  }

  it('asks for the list again when it came before the window had proven itself', async () => {
    const { api, send, backend } = harness()
    await flush()
    const asked = refusing(send, 2, [request('r1')])
    backend.status.value = 'disconnected'
    await nextTick()
    backend.status.value = 'connected'
    await flush()
    expect(api.entries.value).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(400 + 800)
    expect(api.entries.value.map((e) => e.request.request_id)).toEqual(['r1'])
    await vi.advanceTimersByTimeAsync(60_000)
    expect(asked).toHaveBeenCalledTimes(3)
    api.dispose()
  })

  it('stops asking for a list that stays refused, on a disconnect and once it is disposed', async () => {
    const { api, send, backend } = harness()
    await flush()
    const asked = refusing(send, Infinity, [])
    const disconnect = async () => {
      backend.status.value = 'disconnected'
      await nextTick()
    }
    const connect = async () => {
      backend.status.value = 'connected'
      await flush()
    }
    await disconnect()
    await connect()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(asked).toHaveBeenCalledTimes(11)
    // One try is due 400 ms from here: gone with the connection.
    await disconnect()
    await connect()
    await disconnect()
    expect(asked).toHaveBeenCalledTimes(12)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(asked).toHaveBeenCalledTimes(12)
    // The next connection starts over, with one row of tries.
    await connect()
    await vi.advanceTimersByTimeAsync(400)
    expect(asked).toHaveBeenCalledTimes(14)
    api.dispose()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(asked).toHaveBeenCalledTimes(14)
  })

  it('adds an announced request and drops it once it is decided anywhere', async () => {
    const { api, emit } = harness()
    await flush()
    emit(request('r1'))
    emit(request('r2', { created_at: NOW / 1000 + 5 }))
    // Newest first.
    expect(api.entries.value.map((e) => e.request.request_id)).toEqual(['r2', 'r1'])
    emit(request('r1', { status: 'deciding' }))
    expect(api.entries.value).toHaveLength(2)
    for (const status of ['completed', 'rejected', 'failed', 'expired']) {
      emit(request('r2', { status: 'pending' }))
      emit(request('r2', { status }))
      expect(api.entries.value.map((e) => e.request.request_id)).toEqual(['r1'])
    }
    api.dispose()
  })

  it('drops a request at its expiry, which nobody announces', async () => {
    const { api, emit } = harness()
    await flush()
    emit(request('r1', { expires_at: NOW / 1000 + 60 }))
    vi.advanceTimersByTime(59_000)
    expect(api.entries.value).toHaveLength(1)
    vi.advanceTimersByTime(1_500)
    expect(api.entries.value).toHaveLength(0)
    emit(request('late', { expires_at: NOW / 1000 - 1 }))
    expect(api.entries.value).toHaveLength(0)
    api.dispose()
  })

  it('shows every request in the bell, whichever pane asked, and none on a pane', async () => {
    const { api, emit, ui } = harness()
    ui.shownPanes.value = new Set(['p1', 'p9'])
    await flush()
    emit(request('r1'))
    emit(request('outside', { requester: { kind: 'mcp' } }))
    emit(request('other', { requester: { kind: 'pane', pane_id: 'p9' } }))
    expect(api.inBell.value.map((e) => e.request.request_id).sort()).toEqual(['other', 'outside', 'r1'])
    expect(api.bellWaiting.value).toBe(true)
    expect(api.byPane.value).toEqual({})
    api.actions.showPane('p1')
    expect(ui.showPane).toHaveBeenCalledWith('p1')
    expect([api.actions.askingPane(request('r1')), api.actions.askingPane(request('other', { requester: { kind: 'pane', pane_id: 'p9' } }))]).toEqual(['p1', null])
    api.dispose()
  })

  it('says a new request in a toast that only opens the bell', async () => {
    toast.mockClear()
    const previous = i18n.global.locale.value
    i18n.global.locale.value = 'zh-TW'
    const { api, emit, ui } = harness()
    await flush()
    emit(request('r1'))
    expect(toast).toHaveBeenCalledTimes(1)
    const [text, opts] = toast.mock.calls[0]
    expect(text).toBe('lead 想刪除 2 個排程，要執行嗎？')
    expect(opts).toEqual({ type: 'info', key: 'gate-ask:r1', title: 'lead 提出', action: { label: '查看', run: expect.any(Function) } })
    opts.action.run()
    expect(ui.openBell).toHaveBeenCalledTimes(1)
    expect(api.entries.value).toHaveLength(1)
    // The same request announced again says nothing new.
    emit(request('r1'))
    expect(toast).toHaveBeenCalledTimes(1)
    i18n.global.locale.value = previous
    api.dispose()
  })

  it.each([
    ['decided elsewhere', (h: ReturnType<typeof harness>) => h.emit(request('r1', { status: 'rejected' }))],
    ['answered here', async (h: ReturnType<typeof harness>) => { await h.api.actions.decide('r1', true) }],
    ['expired', () => { vi.advanceTimersByTime(901_000) }],
  ] as const)('takes its notice down once the request is %s', async (_how, end) => {
    dismissToast.mockClear()
    shownToasts.value = [{ id: 7, key: 'gate-ask:r1' }, { id: 8, key: 'gate-ask:r2' }, { id: 9 }]
    const h = harness()
    await flush()
    h.emit(request('r1'))
    h.emit(request('r2', { expires_at: NOW / 1000 + 9_000 }))
    expect(dismissToast).not.toHaveBeenCalled()
    await end(h)
    expect(dismissToast.mock.calls).toEqual([[7]])
    expect(h.api.entries.value.map((e) => e.request.request_id)).toEqual(['r2'])
    shownToasts.value = []
    h.api.dispose()
  })

  describe('with the status bar hidden, so no bell', () => {
    /** Stands in for the toast host: a notice is up until it is taken down. */
    function host() {
      toast.mockClear()
      dismissToast.mockClear()
      shownToasts.value = []
      let seq = 0
      toast.mockImplementation((_text: string, opts: { key?: string }) => {
        if (!shownToasts.value.some((shown) => shown.key === opts.key)) shownToasts.value.push({ id: ++seq, key: opts.key })
      })
      dismissToast.mockImplementation((id: number) => {
        shownToasts.value = shownToasts.value.filter((shown) => shown.id !== id)
      })
      const up = () => shownToasts.value.map((shown) => shown.key)
      /** The user closes a notice (or presses its button): the host takes it down. */
      const close = (key: string) => { shownToasts.value = shownToasts.value.filter((shown) => shown.key !== key) }
      return { up, close }
    }
    afterEach(() => {
      toast.mockReset()
      dismissToast.mockReset()
      shownToasts.value = []
    })

    it('keeps the notice until the request ends, for the ones read on connecting too', async () => {
      const { up } = host()
      const h = harness([request('old')], false)
      await flush()
      expect(up()).toEqual(['gate-ask:old'])
      expect(toast.mock.calls[0][1].duration).toBe(0)
      h.emit(request('r1'))
      expect(up()).toEqual(['gate-ask:old', 'gate-ask:r1'])
      expect(toast.mock.calls.every(([, opts]) => opts.duration === 0)).toBe(true)
      h.emit(request('old', { status: 'approved' }))
      expect(up()).toEqual(['gate-ask:r1'])
      h.api.dispose()
    })

    it('brings back a notice the user closed with the next request, or when they return to the window', async () => {
      const { up, close } = host()
      const h = harness([], false)
      await flush()
      h.emit(request('r1'))
      close('gate-ask:r1')
      vi.advanceTimersByTime(600_000)
      expect(up()).toEqual([]) // Not on a timer: the user closed it.
      window.dispatchEvent(new Event('focus'))
      expect(up()).toEqual(['gate-ask:r1'])
      close('gate-ask:r1')
      h.emit(request('r2'))
      expect(up().sort()).toEqual(['gate-ask:r1', 'gate-ask:r2'])
      // A notice still up is not put up twice.
      window.dispatchEvent(new Event('focus'))
      expect(toast).toHaveBeenCalledTimes(4)
      h.api.dispose()
      close('gate-ask:r1')
      window.dispatchEvent(new Event('focus'))
      expect(up()).toEqual(['gate-ask:r2'])
    })

    it('hands over to the bell when the status bar comes, and takes over when it goes', async () => {
      const { up } = host()
      const h = harness([], false)
      await flush()
      h.emit(request('r1'))
      h.ui.bellShown.value = true
      await nextTick()
      expect(up()).toEqual([])
      expect(h.api.bellWaiting.value).toBe(true)
      window.dispatchEvent(new Event('focus'))
      expect(up()).toEqual([])
      h.ui.bellShown.value = false
      await nextTick()
      expect(up()).toEqual(['gate-ask:r1'])
      h.api.dispose()
    })
  })

  it('leaves the timed notice alone beside the bell: no duration, nothing brought back', async () => {
    toast.mockClear()
    const h = harness()
    await flush()
    h.emit(request('r1'))
    expect('duration' in toast.mock.calls[0][1]).toBe(false)
    window.dispatchEvent(new Event('focus'))
    h.emit(request('r2'))
    expect(toast).toHaveBeenCalledTimes(2)
    h.api.dispose()
  })

  it('says nothing for the requests it reads on connecting', async () => {
    toast.mockClear()
    const { api } = harness([request('r1')])
    await flush()
    expect(api.inBell.value).toHaveLength(1)
    expect(toast).not.toHaveBeenCalled()
    api.dispose()
  })

  it('approves only the ticked items, and turns a request down without any', async () => {
    const { api, emit, send } = harness()
    await flush()
    emit(request('r1'))
    emit(request('r2'))
    api.actions.toggleItem('r1', 'a')
    expect(api.entries.value.find((e) => e.request.request_id === 'r1')?.selected).toEqual(['b'])
    await api.actions.decide('r1', true)
    expect(send).toHaveBeenCalledWith('change_gate.request.decide', { request_id: 'r1', approve: true, selected: ['b'] })
    await api.actions.decide('r2', false)
    expect(send).toHaveBeenCalledWith('change_gate.request.decide', { request_id: 'r2', approve: false })
    expect(api.entries.value).toHaveLength(0)
    api.dispose()
  })

  it('does not approve with nothing ticked', async () => {
    const { api, emit, send } = harness()
    await flush()
    emit(request('r1'))
    api.actions.toggleItem('r1', 'a')
    api.actions.toggleItem('r1', 'b')
    await api.actions.decide('r1', true)
    expect(send.mock.calls.some(([t]) => t === 'change_gate.request.decide')).toBe(false)
    api.dispose()
  })

  it('says so on the card when the change failed, then lets it go', async () => {
    const { api, emit, decideReplies } = harness()
    await flush()
    emit(request('r1'))
    decideReplies.push({ ok: false, error_code: 'apply-failed', error: 'x' })
    const deciding = api.actions.decide('r1', true)
    // The backend announces the failure before it answers.
    emit(request('r1', { status: 'failed' }))
    await deciding
    expect(api.entries.value[0].error).toBe('failed')
    expect(api.bellWaiting.value).toBe(false)
    vi.advanceTimersByTime(FAILED_NOTICE_MS)
    expect(api.entries.value).toHaveLength(0)
    api.dispose()
  })

  it('says why on the card when an item it carried out did not go through', async () => {
    const { api, emit, decideReplies } = harness()
    await flush()
    emit(request('r1'))
    const results = [{ id: 'a', ok: false, error_code: 'PLUGIN_UPDATE_REQUIRED' }]
    decideReplies.push({ ok: true, status: 'completed', results })
    const deciding = api.actions.decide('r1', true)
    // The backend announces the outcome before it answers.
    emit(request('r1', { status: 'completed', result: results }))
    await deciding
    expect(api.entries.value[0]).toMatchObject({ error: 'failed', reason: 'PLUGIN_UPDATE_REQUIRED' })
    vi.advanceTimersByTime(FAILED_NOTICE_MS)
    expect(api.entries.value).toHaveLength(0)
    api.dispose()
  })

  it('says why from the answer alone, and only for a reason it knows', async () => {
    const { api, emit, decideReplies } = harness()
    await flush()
    emit(request('r1'))
    emit(request('r2'))
    emit(request('r3'))
    decideReplies.push({ ok: true, status: 'completed', results: [{ id: 'a', ok: false, error_code: 'PLUGIN_TOOL_UNAVAILABLE' }] })
    await api.actions.decide('r1', true)
    decideReplies.push({ ok: false, error_code: 'apply-failed', error: 'x', reason_code: 'PLUGIN_UPDATE_REQUIRED' })
    await api.actions.decide('r2', true)
    decideReplies.push({ ok: true, status: 'completed', results: [{ id: 'a', ok: false, error_code: 'OTHER' }] })
    await api.actions.decide('r3', true)
    const by = Object.fromEntries(api.entries.value.map((e) => [e.request.request_id, e]))
    expect(by.r1).toMatchObject({ error: 'failed', reason: 'PLUGIN_TOOL_UNAVAILABLE' })
    expect(by.r2).toMatchObject({ error: 'failed', reason: 'PLUGIN_UPDATE_REQUIRED' })
    expect(by.r3).toMatchObject({ error: 'failed', reason: '' })
    api.dispose()
  })

  it('still lets a request whose items all went through go at once', async () => {
    const { api, emit, decideReplies } = harness()
    await flush()
    emit(request('r1'))
    const results = [{ id: 'a', ok: true }, { id: 'b', ok: true }]
    decideReplies.push({ ok: true, status: 'completed', results })
    const deciding = api.actions.decide('r1', true)
    emit(request('r1', { status: 'completed', result: results }))
    await deciding
    expect(api.entries.value).toHaveLength(0)
    api.dispose()
  })

  it('keeps the card with a message when the answer could not be sent', async () => {
    const { api, emit, decideReplies } = harness()
    await flush()
    emit(request('r1'))
    decideReplies.push(new Error('closed'))
    await api.actions.decide('r1', false)
    expect(api.entries.value[0]).toMatchObject({ busy: false, error: 'send' })
    // Decided elsewhere meanwhile: it goes.
    decideReplies.push({ ok: false, error_code: 'not-pending' })
    await api.actions.decide('r1', false)
    expect(api.entries.value).toHaveLength(0)
    api.dispose()
  })

  it('picks the card language from the UI locale', () => {
    const zhCN = { title: 'lead 想删除 2 个排程，要执行吗？', lines: [], items: [] }
    const ja = { title: 'lead が 2 件のスケジュールを削除します。実行しますか？', lines: [], items: [] }
    const en = { title: 'lead wants to delete 2 schedules. Go ahead?', lines: [], items: [] }
    const r = request('r1', { card: { ...request('r1').card, 'zh-CN': zhCN, 'ja-JP': ja, 'en-US': en } })
    expect(cardFor(r, 'zh-TW').title).toContain('要執行嗎')
    expect(cardFor(r, 'zh-CN')).toBe(zhCN)
    expect(cardFor(r, 'ja-JP')).toBe(ja)
    expect(cardFor(r, 'en-US')).toBe(en)
    // A locale the card lacks, or a backend that sent only zh-TW and en: English.
    expect(cardFor(r, 'ko-KR')).toBe(en)
    expect(cardFor(request('r1'), 'ja-JP').title).toContain('Go ahead?')
    expect(cardFor({ ...r, card: undefined, summary: 's', items: [{ id: 'a', label: 'Alpha' }] }, 'en-US'))
      .toEqual({ title: 's', lines: [], items: [{ id: 'a', lines: ['Alpha'] }] })
  })
})

describe('useChangeRequests: carried-out notice', () => {
  const done = (over: Record<string, unknown> = {}) => ({
    kind: 'scheduler.disable',
    pane_id: 'p1',
    text: { 'zh-TW': '已停用排程（lead）\n• nightly', en: 'Disabled a schedule (lead)\n• nightly' },
    ...over,
  })

  beforeEach(() => toast.mockClear())
  afterEach(() => {
    i18n.global.locale.value = 'en-US'
  })

  it('shows the backend summary once, in the UI language, for 8 seconds', () => {
    i18n.global.locale.value = 'zh-TW'
    const { api, executed } = harness()
    executed(done())
    expect(toast).toHaveBeenCalledTimes(1)
    expect(toast).toHaveBeenCalledWith('已停用排程（lead）\n• nightly',
      { type: 'success', key: 'gate-done:p1:scheduler.disable', duration: 8000 })
    i18n.global.locale.value = 'ja-JP'
    executed(done())
    expect(toast.mock.calls[1][0]).toBe('Disabled a schedule (lead)\n• nightly')
    executed(done({ text: { ...done().text, 'ja-JP': 'スケジュールを無効にしました（lead）\n• nightly' } }))
    expect(toast.mock.calls[2][0]).toBe('スケジュールを無効にしました（lead）\n• nightly')
    api.dispose()
  })

  it('merges a second summary for the same pane and kind into the same notice', () => {
    const { api, executed } = harness()
    executed(done())
    executed(done())
    executed(done({ kind: 'scheduler.remove' }))
    const keys = toast.mock.calls.map(([, opts]) => opts.key)
    expect(keys).toEqual(['gate-done:p1:scheduler.disable', 'gate-done:p1:scheduler.disable',
      'gate-done:p1:scheduler.remove'])
    api.dispose()
  })

  it('takes back all it names with one Undo, the newest first', async () => {
    i18n.global.locale.value = 'zh-TW'
    const { api, executed, send } = harness()
    send.mockImplementation(async () => ({ ok: true, payload: { ok: true } }) as never)
    executed(done({ items: [{ undo: 'c1' }, { undo: 'c2' }] }))
    const [, opts] = toast.mock.calls[0]
    expect([opts.action.label, opts.duration]).toEqual(['復原', 15000])
    send.mockClear()
    opts.action.run()
    await vi.waitFor(() => expect(toast).toHaveBeenLastCalledWith('已復原', { type: 'success' }))
    expect(send.mock.calls).toEqual([
      ['change_log.undo', { source: 'gate', id: 'c2' }], ['change_log.undo', { source: 'gate', id: 'c1' }]])
    api.dispose()
  })

  it('says why when one was not taken back, never by its code', async () => {
    i18n.global.locale.value = 'zh-TW'
    const { api, executed, send } = harness()
    executed(done({ items: [{ undo: 'c1' }] }))
    const { run } = toast.mock.calls[0][1].action
    for (const [payload, said] of [
      [{ ok: false, code: 'changed', error: 'changed' }, '無法復原：發生錯誤，請再試一次。'],
      [{ ok: false, code: 'failed', error: 'no such job' }, '無法復原：no such job'],
    ] as const) {
      send.mockImplementation(async () => ({ ok: true, payload }) as never)
      run()
      await vi.waitFor(() => expect(toast).toHaveBeenLastCalledWith(said, { type: 'error' }))
    }
    send.mockImplementation(async () => { throw new Error('offline') })
    toast.mockClear()
    run()
    await vi.waitFor(() => expect(toast).toHaveBeenLastCalledWith('無法復原：發生錯誤，請再試一次。', { type: 'error' }))
    api.dispose()
  })

  it('has no Undo when one of the items cannot be taken back', () => {
    const { api, executed } = harness()
    executed(done({ items: [{ undo: 'c1' }, {}] }))
    expect(toast.mock.calls[0][1]).toEqual(
      { type: 'success', key: 'gate-done:p1:scheduler.disable', duration: 8000 })
    api.dispose()
  })

  it('stops after dispose', () => {
    const { api, executed } = harness()
    executed(done())
    expect(toast).toHaveBeenCalledTimes(1)
    api.dispose()
    executed(done())
    expect(toast).toHaveBeenCalledTimes(1)
  })
})
