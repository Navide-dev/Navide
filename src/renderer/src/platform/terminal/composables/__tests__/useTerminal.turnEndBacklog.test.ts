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

  it('an unfocused pane: a chunk still in the coalesce timer at turn_complete is settled by it and stays idle', async () => {
    const { mock, result } = await spawnedTerminal(false)
    await runTurn(mock)
    await vi.advanceTimersByTimeAsync(200)
    expect(result.displayStatus.value).toBe('running')
    // The turn's last chunk arrives, then turn_complete within the
    // background coalesce window (100 ms). markTurnComplete must settle the
    // coalesced output too, so the final text is in cleanBuffer for the
    // synchronous turn-end readers and cannot re-latch RUNNING afterwards.
    emit(mock, 'final answer\r\n')
    result.markTurnComplete()
    expect(result.cleanBuffer.value).toContain('final answer')
    expect(result.displayStatus.value).toBe('idle')
    await vi.advanceTimersByTimeAsync(200)
    expect(result.displayStatus.value).toBe('idle')
    await vi.advanceTimersByTimeAsync(9_000)
    expect(result.displayStatus.value).toBe('idle')
  })

  // 0.2.55 B5 fix C: the backend reports, on turn_complete, how many bytes of
  // the pane's output it still held. Those bytes are the finished turn's tail.
  it('output the backend still held at the turn end does not re-latch RUNNING; output past it does', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    const tail = Array.from({ length: 30 }, (_, i) => `+ held diff ${i}: ${'x'.repeat(40)}\r\n`)
    const held = tail.reduce((n, line) => n + enc.encode(line).length, 0)
    result.markTurnComplete(held)
    const seen: string[] = []
    for (const line of tail) {
      await vi.advanceTimersByTimeAsync(1_000)
      emit(mock, line)
      await vi.advanceTimersByTimeAsync(10)
      seen.push(result.displayStatus.value)
    }
    expect(new Set(seen)).toEqual(new Set(['idle']))
    await vi.advanceTimersByTimeAsync(100)
    expect(result.cleanBuffer.value).toContain('held diff 29')
    expect(result.displayStatus.value).toBe('idle')
    // Output beyond what was held is new work and earns RUNNING as usual.
    for (let i = 0; i < 8; i++) {
      await vi.advanceTimersByTimeAsync(500)
      emit(mock, `new turn line ${i}\r\n`)
    }
    await vi.advanceTimersByTimeAsync(10)
    expect(result.displayStatus.value).toBe('running')
  })

  it('a held count that never fully arrives stops applying after the fuse', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    result.markTurnComplete(10_000_000)
    await vi.advanceTimersByTimeAsync(121_000)
    for (let i = 0; i < 8; i++) {
      emit(mock, `after the fuse ${i}\r\n`)
      await vi.advanceTimersByTimeAsync(500)
    }
    expect(result.displayStatus.value).toBe('running')
  })

  it('reports how late output came after the turn end and how old the last output is', async () => {
    const { mock, result } = await spawnedTerminal(true)
    expect(result.turnEndOutputStats()).toEqual({ outputAfterTurnEndMs: null, lastCleanAgeMs: null, lastOutputSpinner: null })
    await runTurn(mock)
    result.markTurnComplete()
    await vi.advanceTimersByTimeAsync(2_000)
    emit(mock, 'late line\r\n')
    await vi.advanceTimersByTimeAsync(3_000)
    const stats = result.turnEndOutputStats()
    expect(stats.outputAfterTurnEndMs).toBeGreaterThanOrEqual(2_000)
    expect(stats.outputAfterTurnEndMs).toBeLessThan(2_200)
    expect(stats.lastCleanAgeMs).toBeGreaterThanOrEqual(2_800)
    expect(stats.lastCleanAgeMs).toBeLessThan(3_100)
    expect(stats.lastOutputSpinner).toBe(false)
  })

  // 0.2.57 (Windows be-account): after "Brewed for 41s" the pane went on
  // repainting only its spinner's changed cells for 40+ s. The spinner means
  // the CLI is working, so the pane stays busy; the stats must say that the
  // output holding it is that spinner, not turn text.
  it('a spinner still ticking after the turn end keeps the pane busy and is reported as the spinner', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    result.markTurnComplete()
    expect(result.displayStatus.value).toBe('idle')
    const glyphs = ['*', '✶', '✻', '✽', '✢', '·']
    for (let i = 0; i < 40; i++) {
      emit(mock, `\x1b[3;1H${glyphs[i % glyphs.length]}\x1b[3;3HProofing…\x1b[3;15H${10 + Math.floor(i / 4)}`)
      await vi.advanceTimersByTimeAsync(250)
    }
    expect(result.displayStatus.value).toBe('running')
    const stats = result.turnEndOutputStats()
    expect(stats.outputAfterTurnEndMs).toBeGreaterThan(9_000)
    expect(stats.lastOutputSpinner).toBe(true)
  })

  // Review follow-up: a tail that will never fully arrive must not mute the
  // next turn's badge for the whole fuse.
  async function newTurnRelatches(result: { displayStatus: { value: string } }, mock: ReturnType<typeof createMockBackend>) {
    for (let i = 0; i < 8; i++) {
      emit(mock, `next turn line ${i}\r\n`)
      await vi.advanceTimersByTimeAsync(500)
    }
    expect(result.displayStatus.value).toBe('running')
  }

  it('a new turn starting (agent_active) ends the held tail', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    result.markTurnComplete(10_000_000)
    await vi.advanceTimersByTimeAsync(1_000)
    result.markAgentTurnStart(Date.now())
    await newTurnRelatches(result, mock)
  })

  it('output the backend reports lost ends the held tail', async () => {
    const { mock, result } = await spawnedTerminal(true)
    await runTurn(mock)
    result.markTurnComplete(10_000_000)
    mock.emit('terminal.output_lost', { terminal_session_id: 'sess-1', bytes: 4096 })
    await newTurnRelatches(result, mock)
  })
})
