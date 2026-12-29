// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// A reload rebuilds every pane, and a reattached pane used to come back with
// lastActivityAt 0. Idle reclaim reads 0 as "never touched" and keeps the pane
// until its CLI prints again or someone types — for an idle CLI, never. The
// backend reports how long the PTY has been silent; with no report, the
// reattach itself counts as a touch.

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

const PTY_KEY = 'terminal-pty:pane-1'

function pane(reattachPayload: Record<string, unknown>) {
  const mock = createMockBackend()
  mock.setResponse('terminal.reattach', reattachPayload)
  localStorage.setItem(PTY_KEY, 'sess-old')
  const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
  result.mount(document.createElement('div'))
  return { mock, result, scope }
}

describe('useTerminal — the activity clock a reattached pane comes back with', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('dates the last activity from how long the PTY has been silent', async () => {
    vi.useFakeTimers({ now: 10_000_000, toFake: ['Date'] })
    const { result, scope } = pane({ alive: ['sess-old'], dead: [], output_idle_ms: { 'sess-old': 20 * 60_000 } })
    expect(await result.tryReattach()).toBe(true)
    expect(result.lastActivityAt.value).toBe(10_000_000 - 20 * 60_000)
    scope.stop()
  })

  it('counts the reattach as a touch when the backend reports no silence', async () => {
    // An older backend that predates the field.
    vi.useFakeTimers({ now: 10_000_000, toFake: ['Date'] })
    const { result, scope } = pane({ alive: ['sess-old'], dead: [] })
    expect(await result.tryReattach()).toBe(true)
    expect(result.lastActivityAt.value).toBe(10_000_000)
    scope.stop()
  })

  it('leaves the clock alone when the PTY is gone', async () => {
    const { result, scope } = pane({ alive: [], dead: ['sess-old'], output_idle_ms: {} })
    expect(await result.tryReattach()).toBe(false)
    expect(result.lastActivityAt.value).toBe(0)
    scope.stop()
  })

  // A reloaded window has no record of what the user typed into this CLI, so
  // the has-draft guard must read the input box instead of assuming nothing.
  it('marks the pane as reattached once the PTY is taken back', async () => {
    const { result, scope } = pane({ alive: ['sess-old'], dead: [] })
    expect(result.reattached.value).toBe(false)
    expect(await result.tryReattach()).toBe(true)
    expect(result.reattached.value).toBe(true)
    expect(result.reattachedAt.value).toBeGreaterThan(0)
    scope.stop()
  })

  it('does not mark a pane whose PTY is gone', async () => {
    const { result, scope } = pane({ alive: [], dead: ['sess-old'] })
    expect(await result.tryReattach()).toBe(false)
    expect(result.reattached.value).toBe(false)
    scope.stop()
  })
})
