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

// Spy on the clean pipeline while keeping its real behaviour, so the tests can
// count passes AND compare the resulting buffer against the unbatched result.
const bufferSpy = vi.hoisted(() => ({ stripCalls: 0 }))
const captured = vi.hoisted(() => ({ textarea: undefined as HTMLTextAreaElement | undefined }))
vi.mock('../../lib/buffer', async (importOriginal) => {
  const mod = await importOriginal<typeof import('../../lib/buffer')>()
  return {
    ...mod,
    stripAnsi: (s: string) => { bufferSpy.stripCalls++; return mod.stripAnsi(s) },
  }
})

vi.mock('@xterm/xterm', () => {
  class Terminal {
    cols = 80; rows = 24
    options: Record<string, unknown> = {}
    unicode = { activeVersion: '6' }
    textarea = document.createElement('textarea')
    buffer = { active: { type: 'normal', viewportY: 0, baseY: 0, cursorX: 0, cursorY: 0, getLine: () => undefined } }
    constructor() { captured.textarea = this.textarea }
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
const enc = new TextEncoder()

// Investigation (0.2.55): a pane stayed RUNNING ~110 s after turn_complete on a
// loaded Windows host. These tests pin how the badge reads output that is
// handed to the clean path AFTER markTurnComplete, whatever made it late.
describe('useTerminal — output processed after turn_complete', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })

  async function spawnedTerminal(focus: boolean) {
    const mock = createMockBackend()
    mock.setResponse('terminal.create', { terminal_session_id: 'sess-1', pid: 42 })
    const { result, scope } = withScope(() => useTerminal('pane-1', mock.backend))
    result.mount(document.createElement('div'))
    const spawning = result.spawn({ command: 'bash', cwd: '/tmp', skipReattach: true })
    await vi.advanceTimersByTimeAsync(200)
    await spawning
    if (focus) {
      captured.textarea!.dispatchEvent(new Event('focus'))
      await vi.advanceTimersByTimeAsync(200)
    }
    return { mock, result, scope }
  }

  function emit(mock: ReturnType<typeof createMockBackend>, data: string) {
    mock.emit('terminal.output', { terminal_session_id: 'sess-1', data: enc.encode(data) })
  }

  async function runTurn(mock: ReturnType<typeof createMockBackend>) {
    for (let i = 0; i < 12; i++) {
      emit(mock, `turn line ${i}: agent output\r\n`)
      await vi.advanceTimersByTimeAsync(250)
    }
  }

  it('a SPARSE late trickle (one chunk every 5 s) does not re-enter RUNNING', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    expect(result.displayStatus.value).toBe('running')
    result.markTurnComplete()
    expect(result.displayStatus.value).toBe('idle')
    // Each chunk is a new burst (gap > BURST_GAP_MS) that never lasts
    // MIN_BURST_MS, so the latch markTurnComplete dropped is never re-earned.
    const seen: string[] = []
    for (let t = 5_000; t <= 90_000; t += 5_000) {
      await vi.advanceTimersByTimeAsync(5_000)
      emit(mock, `+ board row ${t}: ${'x'.repeat(40)} changed\r\n`)
      await vi.advanceTimersByTimeAsync(100)
      seen.push(result.displayStatus.value)
    }
    expect(new Set(seen)).toEqual(new Set(['idle']))
  })

  it('a DENSE late trickle (chunks < 3 s apart) re-latches RUNNING and holds it until 10 s after the last chunk', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    result.markTurnComplete()
    expect(result.displayStatus.value).toBe('idle')
    // Backlogged diff lines reach the clean path every 1 s for 90 s.
    const seen: string[] = []
    for (let t = 1_000; t <= 90_000; t += 1_000) {
      await vi.advanceTimersByTimeAsync(1_000)
      emit(mock, `+ board row ${t}: ${'x'.repeat(40)} changed\r\n`)
      await vi.advanceTimersByTimeAsync(10)
      seen.push(result.displayStatus.value)
    }
    // Idle right after the turn end; within MIN_BURST_MS the latch is
    // re-earned (output < BURST_GAP_MS after the turn's own output even
    // continues the turn's burst), then RUNNING for the rest of the trickle.
    expect(seen[0]).toBe('idle')
    expect(new Set(seen.slice(2))).toEqual(new Set(['running']))
    await vi.advanceTimersByTimeAsync(9_000)
    expect(result.displayStatus.value).toBe('running')
    await vi.advanceTimersByTimeAsync(2_000)
    expect(result.displayStatus.value).toBe('idle')
  })

  it('a late burst that re-latched, then a sparse tail (one chunk per <= 10 s), holds RUNNING for the whole tail', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    result.markTurnComplete()
    // A 3 s dense burst re-earns the latch...
    for (let i = 0; i < 6; i++) {
      emit(mock, `+ diff burst ${i}: ${'y'.repeat(40)}\r\n`)
      await vi.advanceTimersByTimeAsync(500)
    }
    expect(result.displayStatus.value).toBe('running')
    // ...after which one chunk every 9 s is enough to keep it for 90 s.
    const seen: string[] = []
    for (let t = 9_000; t <= 90_000; t += 9_000) {
      await vi.advanceTimersByTimeAsync(9_000)
      emit(mock, `+ board tail ${t}: ${'z'.repeat(40)}\r\n`)
      await vi.advanceTimersByTimeAsync(10)
      seen.push(result.displayStatus.value)
    }
    expect(new Set(seen)).toEqual(new Set(['running']))
    await vi.advanceTimersByTimeAsync(11_000)
    expect(result.displayStatus.value).toBe('idle')
  })

  it('an unfocused pane: a chunk that arrived BEFORE turn_complete but sat in the coalesce timer re-latches RUNNING for 10 s', async () => {
    const { mock, result } = await spawnedTerminal(false)
    await runTurn(mock)
    await vi.advanceTimersByTimeAsync(200)
    expect(result.displayStatus.value).toBe('running')
    // The turn's last chunk arrives, then turn_complete within the
    // background coalesce window (100 ms). markTurnComplete flushes only
    // _pendingClean, not _pendingOutput, so the chunk is cleaned after it.
    emit(mock, 'final answer\r\n')
    result.markTurnComplete()
    expect(result.cleanBuffer.value).not.toContain('final answer')
    await vi.advanceTimersByTimeAsync(200)
    expect(result.cleanBuffer.value).toContain('final answer')
    expect(result.displayStatus.value).toBe('running')
    await vi.advanceTimersByTimeAsync(9_000)
    expect(result.displayStatus.value).toBe('running')
    await vi.advanceTimersByTimeAsync(2_000)
    expect(result.displayStatus.value).toBe('idle')
  })
})
