// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// A reloaded window takes back the CLIs the backend kept running. Such a spawn
// exists only to reattach: when its PTY turns out to be gone it must stop, not
// fall through to terminal.create — that started a second CLI for a pane the
// user had left as a placeholder.

const store = vi.hoisted(() => {
  const values = new Map<string, string>()
  values.set('terminal-last-size', JSON.stringify({ cols: 80, rows: 24 }))
  vi.stubGlobal('localStorage', {
    get length(): number { return values.size },
    key: (i: number) => Array.from(values.keys())[i] ?? null,
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, String(value)) },
    removeItem: (key: string) => { values.delete(key) },
    clear: () => {
      values.clear()
      values.set('terminal-last-size', JSON.stringify({ cols: 80, rows: 24 }))
    },
  })
  return values
})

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

vi.mock('../useTerminalResize', () => ({
  createResizeController: () => ctrl,
}))

const { useTerminal } = await import('../useTerminal')

const PTY_KEY = 'terminal-pty:sess-key'

function pane(reattachPayload: Record<string, unknown>) {
  const mock = createMockBackend()
  mock.setResponse('terminal.reattach', reattachPayload)
  mock.setResponse('terminal.create', { terminal_session_id: 'sess-new', pid: 7 })
  localStorage.setItem(PTY_KEY, 'sess-old')
  const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
  result.mount(document.createElement('div'))
  return { mock, result, scope }
}

describe('useTerminal — a reattach-only spawn', () => {
  afterEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('never creates a PTY when the one it came for is gone', async () => {
    const { mock, result, scope } = pane({ alive: [], dead: ['sess-old'] })
    await result.spawn({ command: 'claude --resume sess-key', cwd: '/ws', resumeKey: 'sess-key', isResume: true, reattachOnly: true })
    expect(mock.sent.some((s) => s.type === 'terminal.create')).toBe(false)
    expect(result.status.value).toBe('error')
    scope.stop()
  })

  it('never creates a PTY when the window remembers none', async () => {
    const { mock, result, scope } = pane({ alive: [], dead: [] })
    localStorage.removeItem(PTY_KEY)
    await result.spawn({ command: 'claude --resume sess-key', cwd: '/ws', resumeKey: 'sess-key', isResume: true, reattachOnly: true })
    expect(mock.sent.some((s) => s.type === 'terminal.create')).toBe(false)
    expect(result.status.value).toBe('error')
    scope.stop()
  })

  it('reattaches a PTY that is still running', async () => {
    const { mock, result, scope } = pane({ alive: ['sess-old'], dead: [], logs: {} })
    await result.spawn({ command: 'claude --resume sess-key', cwd: '/ws', resumeKey: 'sess-key', isResume: true, reattachOnly: true })
    expect(mock.sent.some((s) => s.type === 'terminal.reattach')).toBe(true)
    expect(mock.sent.some((s) => s.type === 'terminal.create')).toBe(false)
    expect(result.sessionId.value).toBe('sess-old')
    // Text typed before the reload may still be in its input box.
    expect(result.inputKnownEmpty(0)).toBe(false)
    result.noteLineSubmitted()
    expect(result.inputKnownEmpty(0)).toBe(true)
    scope.stop()
  })

  it('reattaches the PTY the backend named even when the window kept no key for it', async () => {
    const { mock, result, scope } = pane({ alive: ['sess-live'], dead: [], logs: {} })
    localStorage.removeItem(PTY_KEY)
    await result.spawn({ command: 'claude --resume sess-key', cwd: '/ws', resumeKey: 'sess-key', isResume: true, reattachOnly: true, reattachPtyId: 'sess-live' })
    const reattach = mock.sent.find((s) => s.type === 'terminal.reattach')
    expect((reattach?.payload as { terminal_session_ids?: string[] })?.terminal_session_ids).toEqual(['sess-live'])
    expect(mock.sent.some((s) => s.type === 'terminal.create')).toBe(false)
    expect(result.sessionId.value).toBe('sess-live')
    expect(localStorage.getItem(PTY_KEY)).toBe('sess-live')
    scope.stop()
  })

  // A reattached PTY is a CLI already past its boot. Waiting for its first byte
  // before leaving 'starting' held an idle CLI there for good: it prints
  // nothing until spoken to, and the messaging gate reads 'starting' as
  // not-ready, so every message to it queued forever (VM r5, macOS).
  it.each([
    ['a reattach-only spawn', { reattachOnly: true }],
    ['an ordinary reload reattach', {}],
  ])('%s that hears nothing reads idle, not starting', async (_label, extra) => {
    const { result, scope } = pane({ alive: ['sess-old'], dead: [], logs: {} })
    await result.spawn({ command: 'claude --resume sess-key', cwd: '/ws', resumeKey: 'sess-key', isResume: true, ...extra })
    expect(result.status.value).toBe('running')
    expect(result.displayStatus.value).toBe('idle')
    scope.stop()
  })
})
