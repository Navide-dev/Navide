/** Keep a terminal that is off screen from redrawing all its rows on every scroll.
 *
 *  @xterm/xterm 6.0 refreshes the selection layer on every scroll — new output
 *  that scrolls the buffer included, selection or not:
 *
 *    $.any(this._onScroll.event, this._inputHandler.onScroll)(() =>
 *      this._selectionService.refresh() ...)
 *
 *  That refresh reaches RenderService.handleSelectionChanged, which, unlike
 *  refreshRows, does not look at _isPaused: it calls the renderer straight
 *  away, and the DOM renderer answers by re-rendering every row. A pane that is
 *  off screen holds no WebGL context, so it is on the DOM renderer, and its
 *  element sits under display:none: the renderer's width cache measures every
 *  glyph as 0 px, caches nothing, and measures again on the next row — each
 *  measure a forced layout of the whole window. 12-10: with 22 panes streaming
 *  behind a hidden tab, 93% of the main thread went to that measure, the
 *  window stopped taking the backend's output, and the backend logged
 *  "pty output drain stalled … window not taking output".
 *
 *  While the render service is paused this keeps the selection the way xterm
 *  itself keeps everything else for a paused terminal: it remembers it and
 *  marks it for the full refresh xterm already runs when the terminal comes
 *  back on screen (_handleIntersectionChange → refreshRows → _renderRows, which
 *  applies _needsSelectionRefresh).
 *
 *  Reached through private fields because xterm offers no public way to change
 *  this. If a future xterm renames them this quietly does nothing, and the
 *  hidden-pane cost comes back — the test pins the fields it relies on.
 */

interface SelectionState {
  start: [number, number] | undefined
  end: [number, number] | undefined
  columnSelectMode: boolean
}

interface RenderServiceLike {
  _isPaused?: boolean
  _needsFullRefresh?: boolean
  _needsSelectionRefresh?: boolean
  _selectionState?: SelectionState
  handleSelectionChanged?: (start: SelectionState['start'], end: SelectionState['end'], columnSelectMode: boolean) => void
}

const PATCHED = Symbol('pausedSelectionRedraw')

export function deferSelectionRedrawWhilePaused(term: unknown): boolean {
  const service = (term as { _core?: { _renderService?: RenderServiceLike } })?._core?._renderService
  if (!service || typeof service.handleSelectionChanged !== 'function' || !service._selectionState) return false
  const marked = service as RenderServiceLike & { [PATCHED]?: true }
  if (marked[PATCHED]) return true
  const original = service.handleSelectionChanged.bind(service)
  service.handleSelectionChanged = (start, end, columnSelectMode) => {
    if (!service._isPaused) {
      original(start, end, columnSelectMode)
      return
    }
    const state = service._selectionState!
    state.start = start
    state.end = end
    state.columnSelectMode = columnSelectMode
    service._needsSelectionRefresh = true
    service._needsFullRefresh = true
  }
  marked[PATCHED] = true
  return true
}
