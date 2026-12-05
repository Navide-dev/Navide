// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref, shallowRef } from 'vue'
import type { Terminal } from '@xterm/xterm'
import type { FitAddon } from '@xterm/addon-fit'
import { createResizeController, type ResizeController } from '../useTerminalResize'

// The row floor is only known to be enough from 23 columns up (narrow panes wrap
// Claude Code's prompt and status lines, which eats rows), so nothing that sizes
// xterm — and through it the PTY — may go below 24 columns either.
// Mirrors MIN_PTY_COLS in packages/plugin-ui/src/terminalResize.ts.
const MIN_PTY_COLS = 24

describe('createResizeController — minimum columns', () => {
  let host: HTMLElement
  let term: { cols: number; rows: number; element: HTMLElement; resize: ReturnType<typeof vi.fn> }
  let proposed: { cols: number; rows: number }
  let fit: FitAddon
  let resizes: Array<[number, number]>
  let ctrl: ResizeController

  beforeEach(() => {
    vi.useFakeTimers()
    vi.stubGlobal('ResizeObserver', class { observe(): void {} disconnect(): void {} })
    host = document.createElement('div')
    Object.defineProperty(host, 'clientWidth', { value: 300 })
    const element = document.createElement('div')
    host.appendChild(element)
    term = {
      cols: 80, rows: 24, element,
      resize: vi.fn((c: number, r: number) => { term.cols = c; term.rows = r }),
    }
    proposed = { cols: 80, rows: 24 }
    // Shaped like FitAddon: fit() goes through this.proposeDimensions().
    fit = {
      _terminal: term,
      proposeDimensions: () => ({ ...proposed }),
      fit(this: FitAddon) {
        const d = this.proposeDimensions()!
        term.resize(d.cols, d.rows)
      },
    } as unknown as FitAddon
    resizes = []
    ctrl = createResizeController(
      term as unknown as Terminal, fit, ref('sess-1'), shallowRef(host), ref(0),
      async (_id, cols, rows) => { resizes.push([cols, rows]); return { ok: true, payload: null, error: null } },
      async () => ({ ok: true, payload: null, error: null }),
      () => false,
      () => {},
    )
  })

  afterEach(() => {
    ctrl.dispose()
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  async function fitTo(cols: number, rows: number): Promise<void> {
    proposed = { cols, rows }
    ctrl.applyFit()
    await vi.advanceTimersByTimeAsync(50)
  }

  it.each([1, 10, 23])('a %i-column container sends the floor to the backend and sizes xterm to match', async (cols) => {
    await fitTo(cols, 30)
    expect(resizes).toEqual([[MIN_PTY_COLS, 30]])
    expect([term.cols, term.rows]).toEqual([MIN_PTY_COLS, 30])
  })

  it('a normal width is untouched', async () => {
    await fitTo(100, 30)
    expect(resizes).toEqual([[100, 30]])
    expect(term.cols).toBe(100)
    await fitTo(MIN_PTY_COLS, 30)
    expect(term.cols).toBe(MIN_PTY_COLS)
  })

  it('FitAddon.fit() is floored too (the spawn path)', () => {
    proposed = { cols: 5, rows: 30 }
    fit.fit()
    expect(term.cols).toBe(MIN_PTY_COLS)
  })

  it('the floor holds after the cols cap, which only ever narrows', async () => {
    ctrl.setColsCap(10)
    expect(ctrl.capCols(100)).toBe(MIN_PTY_COLS)
    expect(ctrl.capCols(3)).toBe(MIN_PTY_COLS)
    await fitTo(100, 30)
    expect(resizes).toEqual([[MIN_PTY_COLS, 30]])
    expect(term.cols).toBe(MIN_PTY_COLS)
  })

  it('a cap above the floor still narrows', async () => {
    ctrl.setColsCap(50)
    await fitTo(100, 30)
    expect(resizes).toEqual([[50, 30]])
    expect(term.cols).toBe(50)
  })

  it('a too-narrow container clips xterm on the right only, and lets go once wide enough', async () => {
    await fitTo(10, 30)
    expect(host.dataset.colsClipped).toBe('1')
    expect(host.dataset.rowsClipped).toBeUndefined()
    expect(host.style.overflow).toBe('hidden')
    // Normal block flow keeps xterm's left edge at the host's: only the right is cut.
    expect(host.style.display).toBe('')
    expect(host.style.justifyContent).toBe('')

    await fitTo(80, 30)
    expect(host.dataset.colsClipped).toBeUndefined()
    expect(host.style.overflow).toBe('')
  })

  it('too narrow and too short: both floors, clipped and bottom-aligned', async () => {
    await fitTo(3, 2)
    expect(resizes).toEqual([[MIN_PTY_COLS, 10]])
    expect(host.dataset.colsClipped).toBe('1')
    expect(host.dataset.rowsClipped).toBe('1')
    expect(host.style.overflow).toBe('hidden')
    expect(host.style.display).toBe('flex')
    expect(host.style.justifyContent).toBe('flex-end')

    // Tall enough again but still narrow: stays clipped, drops the flex layout.
    await fitTo(3, 30)
    expect(host.dataset.rowsClipped).toBeUndefined()
    expect(host.dataset.colsClipped).toBe('1')
    expect(host.style.overflow).toBe('hidden')
    expect(host.style.display).toBe('')
  })
})
