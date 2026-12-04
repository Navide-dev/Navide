import { describe, it, expect } from 'vitest'
import { createOrderSwapTracker, reorderScopeAllows } from '../paneReorderScope'

// Bug a (plan_dfc9d6 appendix): the sidebar lists every workspace and run group
// the window holds, and a reorder splices the window-wide pane array — so a
// drop on another workspace's row threw the pane to the end of its own
// workspace on screen while neither record changed.
describe('reorderScopeAllows', () => {
  const panes = [
    { id: 'a1', workspacePath: '/ws/a', runGroupId: 'g1' },
    { id: 'a2', workspacePath: '/ws/a/', runGroupId: 'g1' },
    { id: 'a3', workspacePath: '/ws/a', runGroupId: 'g2' },
    { id: 'a4', workspacePath: '/ws/a' },
    { id: 'a5', workspacePath: '/ws/a', runGroupId: '' },
    { id: 'b1', workspacePath: '/ws/b', runGroupId: 'g1' },
  ]

  it('allows a target in the same workspace and run group', () => {
    expect(reorderScopeAllows(['a1'], 'a2', panes)).toBe(true)
  })

  it('treats a missing run group as the ungrouped section', () => {
    expect(reorderScopeAllows(['a4'], 'a5', panes)).toBe(true)
  })

  it('refuses a target in another workspace, even with the same group id', () => {
    expect(reorderScopeAllows(['a1'], 'b1', panes)).toBe(false)
  })

  it('refuses a target in another run group of the same workspace', () => {
    expect(reorderScopeAllows(['a1'], 'a3', panes)).toBe(false)
    expect(reorderScopeAllows(['a1'], 'a4', panes)).toBe(false)
  })

  it('refuses when any pane of the batch sits outside the target scope', () => {
    expect(reorderScopeAllows(['a1', 'b1'], 'a2', panes)).toBe(false)
  })

  it('refuses an unknown target or an empty batch', () => {
    expect(reorderScopeAllows(['a1'], 'zz', panes)).toBe(false)
    expect(reorderScopeAllows([], 'a1', panes)).toBe(false)
  })

  it('ignores batch ids this window does not hold', () => {
    expect(reorderScopeAllows(['a1', 'ghost'], 'a2', panes)).toBe(true)
    expect(reorderScopeAllows(['ghost'], 'a2', panes)).toBe(false)
  })
})

// Bug b: an order written while a resume swaps a pane's id names the id the
// backend record no longer (or not yet) holds; the backend drops it and files
// the pane last. The tracker says when the swap must be followed by a rewrite.
describe('createOrderSwapTracker', () => {
  it('asks for a rewrite when an order was written during the swap', () => {
    const t = createOrderSwapTracker()
    t.begin('old', '/ws/a')
    t.noteOrderWrite('/ws/a/')
    expect(t.end('old')).toBe('/ws/a')
    expect(t.end('old')).toBeNull()
  })

  it('needs no rewrite when nothing was written during the swap', () => {
    const t = createOrderSwapTracker()
    t.begin('old', '/ws/a')
    expect(t.end('old')).toBeNull()
  })

  it('ignores order writes for another workspace', () => {
    const t = createOrderSwapTracker()
    t.begin('old', '/ws/a')
    t.noteOrderWrite('/ws/b')
    expect(t.end('old')).toBeNull()
  })

  it('tracks concurrent swaps independently', () => {
    const t = createOrderSwapTracker()
    t.begin('x', '/ws/a')
    t.noteOrderWrite('/ws/a')
    t.begin('y', '/ws/a')
    expect(t.end('y')).toBeNull()
    expect(t.end('x')).toBe('/ws/a')
  })

  it('forgets a swap that was abandoned', () => {
    const t = createOrderSwapTracker()
    t.begin('old', '/ws/a')
    t.noteOrderWrite('/ws/a')
    t.cancel('old')
    expect(t.end('old')).toBeNull()
  })
})
