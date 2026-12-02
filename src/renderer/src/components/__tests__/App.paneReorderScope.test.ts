// Wiring for the two pane-reorder bugs in plan_dfc9d6's appendix. App.vue
// cannot be mounted here, so the wiring is asserted against its source; the
// behaviour itself is covered in lib/__tests__/paneReorderScope.test.ts.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

const slice = (from: string, to: string): string => {
  const start = appSource.indexOf(from)
  expect(start).toBeGreaterThan(-1)
  const end = appSource.indexOf(to, start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('App pane reorder: scope (bug a)', () => {
  const reorderFn = slice('function reorderPane(fromId: string, toId: string)', '/** A reorder dropped on a row')

  it('refuses a target outside the batch workspace and run group before splicing', () => {
    const guard = reorderFn.indexOf('if (!reorderScopeAllows(batch, toId, panes.value)) return')
    const splice = reorderFn.indexOf('reorderBatchByIds(panes.value, batch, toId)')
    expect(guard).toBeGreaterThan(-1)
    expect(splice).toBeGreaterThan(guard)
  })

  it('persists the moved panes workspace, not just the one on screen', () => {
    expect(reorderFn).toContain('void persistPaneOrder(panes.value.find((p) => p.id === toId)?.workspacePath)')
    const persistFn = slice('async function persistPaneOrder(workspacePath?: string)', '/** Persist the run-group tab order')
    expect(persistFn).toContain('const ws = workspacePath || currentWorkspace.value')
    expect(persistFn).toContain('panes.value.filter((p) => normWs(p.workspacePath) === normWs(ws))')
  })
})

describe('App pane reorder: order written during a resume (bug b)', () => {
  const realizeFn = slice('async function performRealizeRestoredPane(', 'async function onRefreshAnalyzer')

  it('records every order write against the swaps in flight', () => {
    const persistFn = slice('async function persistPaneOrder(workspacePath?: string)', '/** Persist the run-group tab order')
    expect(persistFn).toContain('paneOrderSwaps.noteOrderWrite(ws)')
  })

  it('opens the swap when the placeholder starts restoring', () => {
    expect(realizeFn).toContain('placeholder.restoring = true\n  paneOrderSwaps.begin(paneId, batch.workspacePath)')
  })

  it('rewrites the order once the record holds the new id', () => {
    const spawned = realizeFn.indexOf('await spawnRestoredPane(')
    const end = realizeFn.indexOf('const reorderedDuringSwap = paneOrderSwaps.end(paneId)')
    expect(end).toBeGreaterThan(spawned)
    expect(realizeFn).toContain('if (reorderedDuringSwap) void persistPaneOrder(reorderedDuringSwap)')
  })

  it('forgets the swap on every other way out', () => {
    expect(realizeFn).toContain('} finally {\n    paneOrderSwaps.cancel(paneId)')
  })
})
