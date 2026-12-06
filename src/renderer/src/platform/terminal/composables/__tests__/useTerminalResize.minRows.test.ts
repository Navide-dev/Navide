// @vitest-environment happy-dom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { ref, shallowRef } from 'vue'
import type { Terminal } from '@xterm/xterm'
import type { FitAddon } from '@xterm/addon-fit'
import { createResizeController, type ResizeController } from '../useTerminalResize'

// Measured at 23 columns, Claude Code always stops repainting mid-turn at 7 and
// 8 rows (kickoffs fail, sends never see their echo) and 9 is unreliable, so
// nothing that sizes xterm — and through it the PTY — may go below the floor.
// Mirrors MIN_PTY_ROWS in packages/plugin-ui/src/terminalResize.ts.
const MIN_PTY_ROWS = 12

describe('createResizeController — minimum rows', () => {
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

  it.each([1, 4, 9, 11])('a %i-row container sends the floor to the backend and sizes xterm to match', async (rows) => {
    await fitTo(40, rows)
    expect(resizes).toEqual([[40, MIN_PTY_ROWS]])
    expect([term.cols, term.rows]).toEqual([40, MIN_PTY_ROWS])
  })

  it('a normal height is untouched', async () => {
    await fitTo(100, 30)
    expect(resizes).toEqual([[100, 30]])
    expect(term.rows).toBe(30)
    await fitTo(100, MIN_PTY_ROWS)
    expect(term.rows).toBe(MIN_PTY_ROWS)
  })

  it('FitAddon.fit() is floored too (the spawn path)', () => {
    proposed = { cols: 40, rows: 4 }
    fit.fit()
    expect(term.rows).toBe(MIN_PTY_ROWS)
  })

  it('a too-short container clips xterm bottom-aligned, and lets go once tall enough', async () => {
    await fitTo(40, 4)
    expect(host.dataset.rowsClipped).toBe('1')
    expect(host.style.overflow).toBe('hidden')
    expect(host.style.display).toBe('flex')
    expect(host.style.flexDirection).toBe('column')
    expect(host.style.justifyContent).toBe('flex-end')

    await fitTo(40, 20)
    expect(host.dataset.rowsClipped).toBeUndefined()
    expect(host.style.overflow).toBe('')
    expect(host.style.display).toBe('')
    expect(host.style.justifyContent).toBe('')
  })
})
