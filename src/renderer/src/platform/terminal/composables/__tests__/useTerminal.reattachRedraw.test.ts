// @vitest-environment happy-dom
import { describe, it, expect, vi, afterEach } from 'vitest'
import { createMockBackend, withScope } from './mockBackend'

// A pane whose CLI the window took back shows an old screen until it is drawn
// again. A message is not typed into it meanwhile, as words of the user can be
// in its box; a pane out of view is not drawn again, so it is not waited for.

const ctrl = vi.hoisted(() => ({
  applyFit: vi.fn(),
  sendResizeNow: vi.fn(),
  requestResizeRedraw: vi.fn(),
  // Uncapped by default: the real capCols is identity until a cap is set.
  setColsCap: vi.fn(),
  capCols: vi.fn((cols: number) => cols),
  attachObserver: vi.fn(),
  dispose: vi.fn(),
  ackedCols: 80,
  ackedRows: 24,
}))

vi.mock('../useTerminalResize', () => ({
  createResizeController: () => ctrl,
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
    onResize(): { dispose(): void } {
      return { dispose(): void {} }
    }
    onData(): { dispose(): void } {
      return { dispose(): void {} }
    }
    write(): void {}
    writeln(): void {}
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

// Mutable so tests can simulate the container settling at a size that differs
// from the one xterm was fitted at (the fresh-spawn wrong-width scenario).
const fitDims = vi.hoisted(() => ({ cols: 80, rows: 24 }))

vi.mock('@xterm/addon-fit', () => ({
  FitAddon: class {
    fit(): void {}
    proposeDimensions(): { cols: number; rows: number } {
      return { ...fitDims }
    }
  },
}))

import { useTerminal } from '../useTerminal'

describe('useTerminal — the screen of a pane whose CLI was taken back', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.clearAllMocks()
    localStorage.clear()
  })

  async function takenBack(onScreen = true) {
    vi.useFakeTimers({ now: 10_000_000 })
    const shown = { value: onScreen }
    const mock = createMockBackend()
    mock.setResponse('terminal.reattach', { alive: ['sess-old'], dead: [] })
    localStorage.setItem('terminal-pty:pane-1', 'sess-old')
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend, { onScreen: () => shown.value }))
    const el = document.createElement('div')
    Object.defineProperty(el, 'clientWidth', { value: 800 })
    result.mount(el)
    expect(result.awaitsRedraw()).toBe(false)
    expect(result.screenKnownAt.value).toBe(0)
    expect(await result.tryReattach()).toBe(true)
    const draws = (): void => mock.emit('terminal.output', { terminal_session_id: 'sess-old', data: 'x' })
    return { result, scope, shown, draws }
  }

  it('is waited for until its CLI has drawn it again', async () => {
    const { result, scope, draws } = await takenBack()
    expect(result.awaitsRedraw()).toBe(true)
    // What it prints before it was asked to does not count.
    draws()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(result.screenKnownAt.value).toBe(Infinity)
    expect(result.awaitsRedraw()).toBe(true)
    await vi.advanceTimersByTimeAsync(100)
    draws()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(result.awaitsRedraw()).toBe(false)
    expect(result.screenKnownAt.value).toBeGreaterThan(result.reattachedAt.value)
    expect(result.screenKnownAt.value).toBeLessThanOrEqual(Date.now())
    scope.stop()
  })

  it('is not waited for for ever, and still not taken for known', async () => {
    const { result, scope } = await takenBack()
    await vi.advanceTimersByTimeAsync(14_500)
    expect(result.awaitsRedraw()).toBe(true)
    await vi.advanceTimersByTimeAsync(2_000)
    expect(result.awaitsRedraw()).toBe(false)
    expect(result.screenKnownAt.value).toBe(Infinity)
    scope.stop()
  })

  it('is not taken for drawn again while its size cannot be told, whatever its CLI prints', async () => {
    const { result, scope, draws } = await takenBack()
    fitDims.cols = NaN
    try {
      draws()
      await vi.advanceTimersByTimeAsync(4_100)
      expect(result.screenKnownAt.value).toBe(Infinity)
      expect(result.awaitsRedraw()).toBe(true)
    } finally { fitDims.cols = 80 }
    // Told again: asked for, drawn, known.
    await vi.advanceTimersByTimeAsync(2_000)
    draws()
    await vi.advanceTimersByTimeAsync(2_000)
    expect(result.screenKnownAt.value).toBeLessThanOrEqual(Date.now())
    scope.stop()
  })

  it('is not waited for out of view, but is once the pane is looked at', async () => {
    const { result, scope, shown } = await takenBack(false)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(result.awaitsRedraw()).toBe(false)
    expect(result.screenKnownAt.value).toBe(Infinity)
    shown.value = true
    expect(result.awaitsRedraw()).toBe(true)
    scope.stop()
  })
})
