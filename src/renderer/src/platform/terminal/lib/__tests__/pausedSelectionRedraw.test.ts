// @vitest-environment happy-dom
import { describe, it, expect, vi } from 'vitest'
import { Terminal } from '@xterm/xterm'
import { deferSelectionRedrawWhilePaused } from '../pausedSelectionRedraw'

function fakeTerm(paused: boolean) {
  const renderer = vi.fn()
  const service = {
    _isPaused: paused,
    _needsFullRefresh: false,
    _needsSelectionRefresh: false,
    _selectionState: { start: undefined, end: undefined, columnSelectMode: false } as {
      start: [number, number] | undefined; end: [number, number] | undefined; columnSelectMode: boolean
    },
    handleSelectionChanged(start: [number, number] | undefined, end: [number, number] | undefined, col: boolean) {
      this._selectionState = { start, end, columnSelectMode: col }
      renderer(start, end, col)
    },
  }
  return { term: { _core: { _renderService: service } }, service, renderer }
}

describe('deferSelectionRedrawWhilePaused', () => {
  // 12-10: every scroll of a hidden pane re-rendered all its rows on the DOM
  // renderer, measuring each glyph with a forced layout.
  it('keeps a paused terminal from redrawing, and marks the redraw for when it is back', () => {
    const { term, service, renderer } = fakeTerm(true)
    expect(deferSelectionRedrawWhilePaused(term)).toBe(true)
    service.handleSelectionChanged([1, 2], [3, 4], true)
    expect(renderer).not.toHaveBeenCalled()
    expect(service._selectionState).toEqual({ start: [1, 2], end: [3, 4], columnSelectMode: true })
    expect(service._needsSelectionRefresh).toBe(true)
    expect(service._needsFullRefresh).toBe(true)
  })

  it('redraws at once on screen', () => {
    const { term, service, renderer } = fakeTerm(false)
    deferSelectionRedrawWhilePaused(term)
    service.handleSelectionChanged(undefined, undefined, false)
    expect(renderer).toHaveBeenCalledTimes(1)
    expect(service._needsSelectionRefresh).toBe(false)
  })

  it('wraps a terminal once however often it is mounted', () => {
    const { term, service, renderer } = fakeTerm(false)
    deferSelectionRedrawWhilePaused(term)
    deferSelectionRedrawWhilePaused(term)
    service.handleSelectionChanged(undefined, undefined, false)
    expect(renderer).toHaveBeenCalledTimes(1)
  })

  it('does nothing on a terminal without the fields it relies on', () => {
    expect(deferSelectionRedrawWhilePaused({})).toBe(false)
    expect(deferSelectionRedrawWhilePaused(null)).toBe(false)
    expect(deferSelectionRedrawWhilePaused({ _core: { _renderService: { handleSelectionChanged() {} } } })).toBe(false)
  })

  // Pins the private fields against the xterm this app ships: a rename would
  // make the guard a quiet no-op.
  it('finds its fields on the real xterm', () => {
    const el = document.createElement('div')
    document.body.appendChild(el)
    const term = new Terminal()
    try {
      term.open(el)
      const service = (term as unknown as { _core: { _renderService: Record<string, unknown> } })._core._renderService
      expect('_isPaused' in service).toBe(true)
      expect('_needsFullRefresh' in service).toBe(true)
      expect('_needsSelectionRefresh' in service).toBe(true)
      expect(deferSelectionRedrawWhilePaused(term)).toBe(true)
    } finally {
      term.dispose()
      el.remove()
    }
  })
})
