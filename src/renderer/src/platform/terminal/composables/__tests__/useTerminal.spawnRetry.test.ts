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

  // What wsClient and useBackend reject with when the connection goes away
  // under a request that was already sent.
  it.each(['WebSocket closed', 'socket superseded', 'system resumed', 'backend changed'])(
    'retries a create whose connection was lost: %s', async (message) => {
      const useTerminal = await freshUseTerminal()
      const mock = createMockBackend()
      mock.setRejection('terminal.create', message)
      const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

      const spawned = result.spawn({ ...FRESH_SPAWN })
      await settle()
      expect(result.status.value).toBe('starting')
      expect(result.spawnRetry.value?.attempt).toBe(1)
      expect(sentOf(mock, 'terminal.create.cancel')).toHaveLength(0)

      mock.clearRejection('terminal.create')
      mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
      await vi.advanceTimersByTimeAsync(5_000)
      await settle()
      await spawned
      expect(result.status.value).toBe('running')
      // The same generation: it is how the backend knows the first attempt.
      const gens = sentOf(mock, 'terminal.create').map((s) => s.payload.create_generation)
      expect(gens).toHaveLength(2)
      expect(new Set(gens).size).toBe(1)
      expect(written.lines.some((l) => l.includes('[error]'))).toBe(false)
      scope.stop()
    })

  describe('with the connection still down after the last retry', () => {
    async function outOfRetries() {
      const useTerminal = await freshUseTerminal()
      const mock = createMockBackend()
      mock.setRejection('terminal.create', 'ws not open')
      mock.status.value = 'disconnected'
      const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
      let done = false
      const spawned = result.spawn({ ...FRESH_SPAWN }).then(() => { done = true })
      await vi.advanceTimersByTimeAsync(70_000)
      expect(sentOf(mock, 'terminal.create')).toHaveLength(4)
      return { useTerminal, mock, result, scope, spawned, isDone: () => done }
    }

    it('waits for the connection and tries once more, still inside spawn()', async () => {
      const { mock, result, scope, spawned, isDone } = await outOfRetries()
      expect(result.status.value).toBe('starting')
      expect(result.spawnRetry.value).toMatchObject({ attempt: 3, max: 3 })
      expect(isDone()).toBe(false)

      mock.clearRejection('terminal.create')
      mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
      mock.status.value = 'connected'
      await settle()
      await spawned
      expect(result.status.value).toBe('running')
      const gens = sentOf(mock, 'terminal.create').map((s) => s.payload.create_generation)
      expect(gens).toHaveLength(5)
      expect(new Set(gens).size).toBe(1)
      scope.stop()
    })

    it('gives up after five minutes and offers Restart', async () => {
      const { mock, result, scope, isDone } = await outOfRetries()
      await vi.advanceTimersByTimeAsync(5 * 60_000)
      await settle()
      expect(isDone()).toBe(true)
      expect(result.status.value).toBe('error')
      expect(result.spawnGaveUp.value).toBe(true)
      expect(result.spawnRetry.value).toBeNull()
      expect(sentOf(mock, 'terminal.create')).toHaveLength(5)
      scope.stop()
    })

    it('stops at once when the pane is closed, and a reconnect starts nothing', async () => {
      const { mock, result, scope, isDone } = await outOfRetries()
      scope.stop() // what closing the pane does
      await settle()
      expect(isDone()).toBe(true)
      expect(result.spawnRetry.value).toBeNull()
      mock.clearRejection('terminal.create')
      mock.status.value = 'connected'
      await vi.advanceTimersByTimeAsync(5 * 60_000)
      expect(sentOf(mock, 'terminal.create')).toHaveLength(4)
    })

    it('holds no resume slot, so another pane starts meanwhile', async () => {
      const useTerminal = await freshUseTerminal() // one slot in all (cap)
      const mock = createMockBackend()
      mock.status.value = 'disconnected'
      mock.setResponse('terminal.create', { terminal_session_id: 'sess-2', pid: 8 })
      const inner = mock.backend.send
      ;(mock.backend as unknown as { send: unknown }).send = (type: string, payload: Record<string, unknown> = {}, timeoutMs?: number) => {
        const answer = inner(type, payload, timeoutMs)
        return type === 'terminal.create' && payload.pane_id === 'pane-1' ? Promise.reject(new Error('ws not open')) : answer
      }
      const first = withScope(() => useTerminal('pane-1', mock.backend))
      const second = withScope(() => useTerminal('pane-2', mock.backend))
      const resume = { command: 'claude --resume a', cwd: '/tmp', skipReattach: true, isResume: true }

      // A hidden resume is parked; createParkedNow starts it without a layout.
      await first.result.spawn(resume)
      void first.result.createParkedNow()
      await vi.advanceTimersByTimeAsync(70_000)
      expect(first.result.status.value).toBe('starting')
      await second.result.spawn({ ...resume, command: 'claude --resume b' })
      void second.result.createParkedNow()
      await settle()
      expect(second.result.status.value).toBe('running')
      expect(first.result.status.value).toBe('starting')
      first.scope.stop()
      second.scope.stop()
    })
  })

  it('a later start of the same pane never reuses the generation of an earlier one', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setRejection('terminal.create', 'WebSocket closed')
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    void result.spawn({ ...FRESH_SPAWN })
    await vi.advanceTimersByTimeAsync(70_000)
    expect(result.status.value).toBe('error')
    mock.clearRejection('terminal.create')
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-2', pid: 8 })
    await result.spawn({ ...FRESH_SPAWN, command: 'claude --resume a' })
    await settle()
    const gens = sentOf(mock, 'terminal.create').map((s) => s.payload.create_generation)
    expect(gens).toHaveLength(5)
    expect(new Set(gens.slice(0, 4)).size).toBe(1)
    expect(gens[4]).not.toBe(gens[0])
    scope.stop()
  })

  // The backend may have started the PTY of a try that timed out; the retry
  // gets its id back, never what it printed in between.
  it('keeps what the CLI prints between a timed-out create and its retry', async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
    const inner = mock.backend.send
    let calls = 0
    ;(mock.backend as unknown as { send: unknown }).send = (type: string, payload: Record<string, unknown> = {}, timeoutMs?: number) => {
      const answer = inner(type, payload, timeoutMs)
      if (type !== 'terminal.create' || ++calls > 1) return answer
      // Queued ahead of the retry's own zero-delay timer: it lands in the gap.
      setTimeout(() => mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'printed in the gap' }), 0)
      return Promise.reject(new Error('request terminal.create timeout'))
    }
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))

    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    await settle()
    await vi.advanceTimersByTimeAsync(1_000)

    expect(sentOf(mock, 'terminal.create')).toHaveLength(2)
    expect(result.status.value).toBe('running')
    expect(result.cleanBuffer.value).toContain('printed in the gap')
    expect(result.liveStatus.value).not.toBe('starting')
    scope.stop()
  })

  it("is not crowded out by another pane's output while its create is slow", async () => {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'other', pid: 1 })
    const busy = withScope(() => useTerminal('pane-busy', mock.backend))
    await busy.result.spawn({ ...FRESH_SPAWN })
    await settle()
    expect(busy.result.status.value).toBe('running')

    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
    const inner = mock.backend.send
    let answer: () => void = () => {}
    const slow = new Promise<void>((resolve) => { answer = resolve })
    ;(mock.backend as unknown as { send: unknown }).send = async (type: string, payload: Record<string, unknown> = {}, timeoutMs?: number) => {
      const response = inner(type, payload, timeoutMs)
      if (type === 'terminal.create') await slow
      return response
    }
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    mock.emit('terminal.output', { terminal_session_id: 'other', data: 'x'.repeat(512 * 1024) })
    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'own banner' })
    answer()
    await settle()
    await vi.advanceTimersByTimeAsync(1_000)

    expect(result.status.value).toBe('running')
    expect(result.cleanBuffer.value).toContain('own banner')
    scope.stop()
    busy.scope.stop()
  })
})

// Many panes opened at once: none is bound yet, so nothing tells their output
// from this pane's until its own create answers.
describe('useTerminal — output that did not fit while several panes start', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    localStorage.clear()
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
  })

  async function slowPane(during: (mock: ReturnType<typeof createMockBackend>) => void) {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
    const inner = mock.backend.send
    let answer: () => void = () => {}
    const slow = new Promise<void>((resolve) => { answer = resolve })
    ;(mock.backend as unknown as { send: unknown }).send = async (type: string, payload: Record<string, unknown> = {}, timeoutMs?: number) => {
      const response = inner(type, payload, timeoutMs)
      if (type === 'terminal.create') await slow
      // The CLI repaints when it is asked to.
      if (type === 'terminal.reattach' && Number(payload.cols) > 0) {
        setTimeout(() => mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'repainted screen' }), 0)
      }
      return response
    }
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    void result.spawn({ ...FRESH_SPAWN })
    await settle()
    during(mock)
    answer()
    await settle()
    await vi.advanceTimersByTimeAsync(1_000)
    expect(result.status.value).toBe('running')
    const repaints = sentOf(mock, 'terminal.reattach').filter((s) => Number(s.payload.cols) > 0)
    return { result, scope, repaints }
  }

  it('has its CLI repaint at once, so the pane still shows its screen', async () => {
    const { result, scope, repaints } = await slowPane((mock) => {
      mock.emit('terminal.output', { terminal_session_id: 'still-starting-too', data: 'x'.repeat(512 * 1024) })
      mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'own banner' })
    })
    expect(repaints).toHaveLength(1)
    expect(result.cleanBuffer.value).toContain('repainted screen')
    expect(result.liveStatus.value).not.toBe('starting')
    scope.stop()
  })

  it("asks for nothing when only another pane's output was dropped", async () => {
    const { result, scope, repaints } = await slowPane((mock) => {
      mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'own banner' })
      mock.emit('terminal.output', { terminal_session_id: 'still-starting-too', data: 'x'.repeat(512 * 1024) })
    })
    expect(repaints).toHaveLength(0)
    expect(result.cleanBuffer.value).toContain('own banner')
    scope.stop()
  })
})

// 12-25: a resumed pane read 'starting' for three hours — its window never got
// one byte from it — and every message sent to it waited without a word.
describe('useTerminal — a started CLI the pane never hears from', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    localStorage.clear()
  })
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
  })

  async function silentPane(resume = false) {
    const useTerminal = await freshUseTerminal()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 7 })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    void result.spawn({ ...FRESH_SPAWN, isResume: resume })
    await settle()
    // No container in this suite: a resume parks like one in a hidden tab.
    if (resume) await result.createParkedNow()
    await settle()
    expect(result.status.value).toBe('running')
    return { mock, result, scope }
  }
  // The reattach after a reconnect sends no size and does not repaint.
  const repaints = (mock: ReturnType<typeof createMockBackend>) =>
    sentOf(mock, 'terminal.reattach').filter((s) => Number(s.payload.cols) > 0)

  it('claims the output again and has the CLI repaint, on a hidden tab too', async () => {
    const { mock, result, scope } = await silentPane(true)
    await vi.advanceTimersByTimeAsync(89_000)
    expect(repaints(mock)).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(repaints(mock).map((s) => s.payload)).toEqual([{ terminal_session_ids: ['sess-1'], cols: 80, rows: 24 }])
    // Asking is not an answer: nothing may be typed yet.
    expect(result.liveStatus.value).toBe('starting')

    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'prompt' })
    await vi.advanceTimersByTimeAsync(1_000)
    expect(result.liveStatus.value).not.toBe('starting')
    // The resume's boot checks get their whole window from the first byte on.
    expect(Date.now() - result.resumeSpawnedAt.value).toBeLessThanOrEqual(1_000)
    await vi.advanceTimersByTimeAsync(600_000)
    expect(repaints(mock)).toHaveLength(1)
    expect(result.silentStart.value).toBe(false)
    scope.stop()
  })

  it('never opens a CLI that stays silent: it asks three times, then says so', async () => {
    const { mock, result, scope } = await silentPane(true)
    await vi.advanceTimersByTimeAsync(90_000 + 2 * 30_000 + 1_000)
    expect(repaints(mock)).toHaveLength(3)
    expect(result.silentStart.value).toBe(false)
    await vi.advanceTimersByTimeAsync(30_000)
    expect(result.silentStart.value).toBe(true)
    expect(result.liveStatus.value).toBe('starting')

    await vi.advanceTimersByTimeAsync(3_600_000)
    expect(repaints(mock)).toHaveLength(3)
    expect(result.liveStatus.value).toBe('starting')
    // Neither stopped nor started again.
    expect(sentOf(mock, 'terminal.create')).toHaveLength(1)
    expect(sentOf(mock, 'terminal.kill')).toHaveLength(0)

    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'late' })
    await vi.advanceTimersByTimeAsync(1_000)
    expect(result.silentStart.value).toBe(false)
    scope.stop()
  })

  it('does nothing to a CLI that printed', async () => {
    const { mock, result, scope } = await silentPane()
    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: 'banner' })
    await vi.advanceTimersByTimeAsync(600_000)
    expect(repaints(mock)).toHaveLength(0)
    expect(result.silentStart.value).toBe(false)
    scope.stop()
  })

  it('stops asking, and takes the mark back, once the CLI ended', async () => {
    const { mock, result, scope } = await silentPane()
    await vi.advanceTimersByTimeAsync(181_000)
    expect(result.silentStart.value).toBe(true)
    mock.emit('terminal.exit', { terminal_session_id: 'sess-1', reason: 'exited', exit_code: 1 })
    await vi.advanceTimersByTimeAsync(600_000)
    expect(result.status.value).toBe('exited')
    expect(result.silentStart.value).toBe(false)
    expect(repaints(mock)).toHaveLength(3)
    scope.stop()
  })

  it('does not count the time the backend is away', async () => {
    const { mock, result, scope } = await silentPane()
    mock.status.value = 'disconnected' as typeof mock.status.value
    await vi.advanceTimersByTimeAsync(600_000)
    expect(repaints(mock)).toHaveLength(0)
    expect(result.silentStart.value).toBe(false)
    scope.stop()
  })
})
