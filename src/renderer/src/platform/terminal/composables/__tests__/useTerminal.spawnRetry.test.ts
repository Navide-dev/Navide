// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// terminal.create failures a retry can fix (a timed-out request on a loaded
// host, a socket that was down, a previous CLI that had not exited) are retried
// inside useTerminal, so every restore path shares one retry and none of them
// puts a second PTY behind a pane (12-10: a reclaimed pane sat in ERROR
// "request terminal.create timeout" for 45 minutes with no way back but a
// manual rebuild).
const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(),
  sendResizeNow: vi.fn(),
  requestResizeRedraw: vi.fn(),
  // Uncapped by default: the real capCols is identity until a cap is set.
  setColsCap: vi.fn(),
  capCols: vi.fn((cols: number) => cols),
  attachObserver: vi.fn(),
  dispose: vi.fn(),
  ackedCols: 0,
  ackedRows: 0,
}))

// Each pane hands the controller a "the container is measurable now" callback
// (the ResizeObserver's unpark hook). Capturing it in creation order lets a
// test show a hidden tab without mounting real DOM.
const measurable = vi.hoisted(() => ({ cbs: [] as Array<() => void> }))

vi.mock('../useTerminalResize', () => ({
  createResizeController: (...args: unknown[]) => {
    measurable.cbs.push(args[8] as () => void)
    return ctrl
  },
}))

// Cap of 1 makes "who is queued behind whom" unambiguous with two panes.
const cap = vi.hoisted(() => ({ value: 1 }))
vi.mock('../../lib/resumeConcurrency', () => ({
  getResumeConcurrency: () => cap.value,
}))

const written = vi.hoisted(() => ({ lines: [] as string[] }))

// onResize is how a real, visible terminal publishes the size later spawns
// borrow while hidden. Capturing the handlers lets a test make that cached
// size appear midway through, which is what releases a parked resume.
const resized = vi.hoisted(() => ({
  cbs: [] as Array<(d: { cols: number; rows: number }) => void>,
}))

vi.mock('@xterm/xterm', () => {
  class Terminal {
    cols = 80
    rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    buffer = {
      active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined },
    }
    loadAddon(): void {}
    open(): void {}
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider(): { dispose(): void } {
      return { dispose(): void {} }
    }
    onResize(cb: (d: { cols: number; rows: number }) => void): { dispose(): void } {
      resized.cbs.push(cb)
      return { dispose(): void {} }
    }
    onData(): { dispose(): void } {
      return { dispose(): void {} }
    }
    write(): void {}
    writeln(s: string): void {
      written.lines.push(s)
    }
    resize(): void {}
    focus(): void {}
    select(): void {}
    clearSelection(): void {}
    hasSelection(): boolean { return false }
    onSelectionChange(_handler: () => void): { dispose: () => void } {
      return { dispose: (): void => {} }
    }
    scrollLines(): void {}
    scrollToBottom(): void {}
    dispose(): void {}
  }
  return { Terminal }
})

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions(): { cols: number; rows: number } {
      return { cols: 80, rows: 24 }
    }
  },
}))

// The resume semaphore is module-level state, so every test needs its own copy

async function freshUseTerminal(): Promise<typeof import('../useTerminal').useTerminal> {
  vi.resetModules()
  return (await import('../useTerminal')).useTerminal
}

async function settle(): Promise<void> {
  for (let i = 0; i < 8; i++) await Promise.resolve()
  await vi.advanceTimersByTimeAsync(1)
}

const FRESH_SPAWN = { command: 'claude', cwd: '/tmp', skipReattach: true }

function sentOf(mock: ReturnType<typeof createMockBackend>, type: string) {
  return mock.sent.filter((s) => s.type === type)
}

describe('useTerminal — automatic create retry', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    localStorage.clear()
    written.lines.length = 0
    measurable.cbs.length = 0
    resized.cbs.length = 0
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('retries a timed-out create under the same generation and runs once it answers', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
    // The first request times out (the backend was slow); the retry is
    // answered with the create the backend finished meanwhile.
    const inner = mock.backend.send
    let calls = 0
    ;(mock.backend as unknown as { send: unknown }).send = (type: string, payload: Record<string, unknown> = {}, timeoutMs?: number) => {
      const answer = inner(type, payload, timeoutMs)
      if (type === 'terminal.create' && ++calls === 1) return Promise.reject(new Error('request terminal.create timeout'))
      return answer
    }
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    const spawned = result.spawn({ ...FRESH_SPAWN })
    await settle()
    await settle()
    await spawned

    expect(result.status.value).toBe('running')
    expect(result.sessionId.value).toBe('sess-1')
    expect(result.spawnRetry.value).toBeNull()
    const gens = sentOf(mock, 'terminal.create').map((s) => s.payload.create_generation)
    expect(gens).toHaveLength(2)
    expect(new Set(gens).size).toBe(1)
    expect(sentOf(mock, 'terminal.create.cancel')).toHaveLength(0)
    expect(written.lines.some((l) => l.includes('[error]'))).toBe(false)
    scope.stop()
  })

  it('spawn() resolves only once the retries are over, so its caller never reads a mid-retry state', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setRejection('terminal.create', 'ws not open')
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    let done = false
    void result.spawn({ ...FRESH_SPAWN }).then(() => { done = true })
    await settle()
    await vi.advanceTimersByTimeAsync(5_000)
    expect(done).toBe(false)
    expect(result.status.value).toBe('starting')
    expect(result.spawnRetry.value?.attempt).toBe(2)

    await vi.advanceTimersByTimeAsync(60_000)
    expect(done).toBe(true)
    expect(result.status.value).toBe('error')
    expect(result.spawnGaveUp.value).toBe(true)
    expect(result.spawnRetry.value).toBeNull()
    // 1 try + 3 retries, waiting 5s, 15s, 45s between them.
    expect(sentOf(mock, 'terminal.create')).toHaveLength(4)
    // The raw transport text stays out of the terminal; the pane shows its card.
    expect(written.lines.some((l) => l.includes('ws not open'))).toBe(false)
    scope.stop()
  })

  it('retries a create refused because the previous CLI had not exited yet', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: { code: 'CREATE_REAP_TIMEOUT', message: 'the previous CLI did not exit' },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    expect(result.status.value).toBe('starting')
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-2', pid: 8 })
    await vi.advanceTimersByTimeAsync(5_000)
    await settle()
    expect(result.status.value).toBe('running')
    expect(sentOf(mock, 'terminal.create')).toHaveLength(2)
    scope.stop()
  })

  it('retries a create that hit a passing storage fault and runs once the disk recovers', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: { code: 'STORAGE_UNAVAILABLE', message: 'disk I/O error', details: { retryable: true } },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    expect(result.status.value).toBe('starting')
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-3', pid: 9 })
    await vi.advanceTimersByTimeAsync(5_000)
    await settle()
    expect(result.status.value).toBe('running')
    expect(sentOf(mock, 'terminal.create')).toHaveLength(2)
    expect(written.lines.some((l) => l.includes('disk I/O error'))).toBe(false)
    scope.stop()
  })

  it('gives up on a storage fault that outlasts every retry and offers Restart', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: { code: 'STORAGE_UNAVAILABLE', message: 'disk I/O error', details: { retryable: true } },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await vi.advanceTimersByTimeAsync(70_000)
    await settle()
    expect(result.status.value).toBe('error')
    expect(result.spawnGaveUp.value).toBe(true)
    expect(result.spawnRetry.value).toBeNull()
    expect(sentOf(mock, 'terminal.create')).toHaveLength(4)
    scope.stop()
  })

  it('does not retry a failure a retry cannot fix', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', null, {
      ok: false,
      error: { code: 'LOGIN_IN_PROGRESS', message: 'a sign-in is rewriting the live credential' },
    })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    await result.spawn({ ...FRESH_SPAWN })
    await settle()
    expect(result.status.value).toBe('error')
    expect(result.spawnGaveUp.value).toBe(false)
    expect(sentOf(mock, 'terminal.create')).toHaveLength(1)
    scope.stop()
  })

  it('puts down a PTY the backend committed after the window gave up on it', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setRejection('terminal.create', 'ws not open')
    mock.setResponse('terminal.create.cancel', { ok: true, cancelled: false, terminal_session_id: 'late-pty' })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await vi.advanceTimersByTimeAsync(70_000)
    await settle()

    expect(result.status.value).toBe('error')
    const kills = sentOf(mock, 'terminal.kill')
    expect(kills.map((k) => k.payload.terminal_session_id ?? k.payload.session_id)).toContain('late-pty')
    scope.stop()
  })

  it('retrySpawn does nothing while a create is starting, and starts again after a give-up', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setRejection('terminal.create', 'ws not open')
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    await result.retrySpawn()
    expect(sentOf(mock, 'terminal.create')).toHaveLength(1)

    await vi.advanceTimersByTimeAsync(70_000)
    expect(result.status.value).toBe('error')

    mock.clearRejection('terminal.create')
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-3', pid: 9 })
    await result.retrySpawn()
    await settle()
    expect(result.status.value).toBe('running')
    expect(result.spawnGaveUp.value).toBe(false)
    scope.stop()
  })

  it('a cancel during the wait between retries stops them', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setRejection('terminal.create', 'ws not open')
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    await result.cancelPendingCreate()
    await vi.advanceTimersByTimeAsync(70_000)
    expect(sentOf(mock, 'terminal.create')).toHaveLength(1)
    expect(result.spawnRetry.value).toBeNull()
    scope.stop()
  })
})
