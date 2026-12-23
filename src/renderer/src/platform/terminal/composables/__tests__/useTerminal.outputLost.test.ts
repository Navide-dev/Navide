// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

vi.hoisted(() => {
  const values = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => { values.set(key, String(value)) },
    removeItem: (key: string) => { values.delete(key) },
    clear: () => { values.clear() },
  })
})

const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(), sendResizeNow: vi.fn(), requestResizeRedraw: vi.fn(),
  setColsCap: vi.fn(), capCols: vi.fn((cols: number) => cols),
  attachObserver: vi.fn(), dispose: vi.fn(), ackedCols: 0, ackedRows: 0,
}))
vi.mock('../useTerminalResize', () => ({ createResizeController: () => ctrl }))

vi.mock('@xterm/xterm', () => {
  class Terminal {
    cols = 80; rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    textarea = document.createElement('textarea')
    buffer = { active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined } }
    loadAddon(): void {}
    open(): void {}
    attachCustomWheelEventHandler(): void {}
    attachCustomKeyEventHandler(): void {}
    registerLinkProvider(): { dispose(): void } { return { dispose(): void {} } }
    onResize(): { dispose(): void } { return { dispose(): void {} } }
    onData(): { dispose(): void } { return { dispose(): void {} } }
    write(_data: string | Uint8Array, callback?: () => void): void { callback?.() }
    writeln(): void {} resize(): void {} focus(): void {} select(): void {}
    clearSelection(): void {} hasSelection(): boolean { return false }
    onSelectionChange(_h: () => void): { dispose: () => void } { return { dispose: (): void => {} } }
    scrollLines(): void {} scrollToBottom(): void {} dispose(): void {}
  }
  return { Terminal }
})

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions(): { cols: number; rows: number } { return { cols: 80, rows: 24 } }
  },
}))

import { useTerminal } from '../useTerminal'

// 0.2.55 B8: output the backend dropped (a stuck drain, a cancelled one, the
// overflow guard) is reported to the pane, which owns the words and the toast.
describe('useTerminal — output the backend dropped', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  it('reports terminal.output_lost for its own session to the pane, and no other', async () => {
    const onOutputLost = vi.fn()
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    const { result } = withScope(() => useTerminal('pane-1', mock.backend, { onOutputLost }))
    result.mount(document.createElement('div'))
    const spawning = result.spawn({ command: 'bash', cwd: '/tmp', skipReattach: true })
    await vi.advanceTimersByTimeAsync(200)
    await spawning
    mock.emit('terminal.output_lost', { terminal_session_id: 'other', bytes: 10 })
    mock.emit('terminal.output_lost', { terminal_session_id: 'sess-1', bytes: 131072 })
    expect(onOutputLost.mock.calls).toEqual([[131072]])
  })
})
