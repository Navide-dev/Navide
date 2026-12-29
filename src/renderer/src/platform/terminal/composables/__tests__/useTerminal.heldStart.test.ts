// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// A folder nobody started an AI in yet is asked about first (backend
// folder_start): the pane waits, for hours perhaps, and starts by itself once
// the user allows it. Waiting is neither a failed start nor a slow one.
vi.mock('../useTerminalResize', () => ({
  createResizeController: () => ({
    applyFit: vi.fn(), sendResizeNow: vi.fn(), requestResizeRedraw: vi.fn(), setColsCap: vi.fn(),
    capCols: (cols: number) => cols, attachObserver: vi.fn(), dispose: vi.fn(), ackedCols: 0, ackedRows: 0,
  }),
}))

vi.mock('@xterm/xterm', () => {
  const off = { dispose(): void {} }
  class Terminal {
    cols = 80
    rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    buffer = { active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined } }
    loadAddon(): void {}
    open(): void {}
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider() { return off }
    onResize() { return off }
    onData() { return off }
    onSelectionChange() { return off }
    write(): void {}
    writeln(): void {}
    resize(): void {}
    focus(): void {}
    select(): void {}
    clearSelection(): void {}
    hasSelection(): boolean { return false }
    scrollLines(): void {}
    scrollToBottom(): void {}
    dispose(): void {}
  }
  return { Terminal }
})

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions() { return { cols: 80, rows: 24 } }
  },
}))

const SPAWN = { command: 'claude', cwd: '/w/new', skipReattach: true }

async function settle(): Promise<void> {
  for (let i = 0; i < 20; i++) await Promise.resolve()
  await vi.advanceTimersByTimeAsync(1)
}

describe('useTerminal — a start that waits for the user', () => {
  let answer: { state: string } | null
  let mock: ReturnType<typeof createMockBackend>
  let pane: Awaited<ReturnType<typeof open>>

  async function open() {
    vi.resetModules()
    const { useTerminal } = await import('../useTerminal')
    mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
    const inner = mock.backend.send
    ;(mock.backend as unknown as { send: unknown }).send = async (type: string, payload: Record<string, unknown> = {}, ms?: number) => {
      const reply = await inner(type, payload, ms)
      if (type !== 'terminal.create' || !answer) return reply
      return { ...reply, ok: false, error: { code: 'FOLDER_NEEDS_CONFIRM', message: '', details: { path: '/w/new', state: answer.state } } }
    }
    return withScope(() => useTerminal('pane-1', mock.backend))
  }
  const creates = () => mock.sent.filter((s) => s.type === 'terminal.create').map((s) => s.payload)

  beforeEach(async () => {
    vi.useFakeTimers()
    localStorage.clear()
    answer = { state: 'waiting' }
    pane = await open()
  })
  afterEach(() => {
    pane.scope.stop()
    vi.useRealTimers()
    localStorage.clear()
  })

  it('waits for hours, shown as waiting for the user, without failing or retrying', async () => {
    void pane.result.spawn({ ...SPAWN })
    await settle()
    expect(pane.result.startHeld.value).toEqual({ path: '/w/new', state: 'waiting' })
    await vi.advanceTimersByTimeAsync(3 * 3600_000)
    expect(creates()).toHaveLength(1)
    expect(pane.result.displayStatus.value).toBe('awaiting')
    // Nothing is drawn that a key could answer.
    expect(pane.result.awaitingKind.value).toBeNull()
    expect(pane.result.stallReason.value).toBeFalsy()
    expect(pane.result.spawnGaveUp.value).toBe(false)
    expect(pane.result.status.value).not.toBe('error')
  })

  it('starts with the same options once allowed, and says it is no fresh request', async () => {
    void pane.result.spawn({ ...SPAWN, userInitiated: true, openedByHand: true })
    await settle()
    answer = null
    void pane.result.startHeldNow(false)
    await settle()
    expect(pane.result.status.value).toBe('running')
    expect(pane.result.startHeld.value).toBeNull()
    const [first, second] = creates()
    expect(first.user_initiated).toBe(true)
    expect(second.user_initiated).toBeUndefined()
    expect([first.opened_by_hand, second.opened_by_hand]).toEqual([true, undefined])
    expect(second.cwd).toBe(first.cwd)
    expect(second.command).toEqual(first.command)
  })

  it('asked for twice at once starts once', async () => {
    void pane.result.spawn({ ...SPAWN })
    await settle()
    answer = null
    void pane.result.startHeldNow(false)
    void pane.result.startHeldNow(false)
    await settle()
    expect(creates()).toHaveLength(2)
  })

  it('refused: not started, and nothing starts it by itself', async () => {
    void pane.result.spawn({ ...SPAWN })
    await settle()
    pane.result.declineHeldStart()
    await vi.advanceTimersByTimeAsync(3600_000)
    expect(pane.result.startHeld.value?.state).toBe('declined')
    expect(pane.result.status.value).toBe('error')
    expect(pane.result.displayStatus.value).toBe('stopped')
    expect(creates()).toHaveLength(1)
  })

  it('closed while it waits: the start is off', async () => {
    void pane.result.spawn({ ...SPAWN })
    await settle()
    await pane.result.kill()
    answer = null
    await pane.result.startHeldNow(false)
    expect(pane.result.startHeld.value).toBeNull()
    expect(creates()).toHaveLength(1)
  })
})
