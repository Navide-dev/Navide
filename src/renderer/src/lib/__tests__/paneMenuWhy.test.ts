import { describe, it, expect } from 'vitest'
import { mentionWhyKey, reclaimWhyKey } from '../paneMenuWhy'
import type { ReclaimBlock } from '../idleReclaim'

describe('reclaimWhyKey', () => {
  it('gives every guard a reason', () => {
    const all: ReclaimBlock[] = [
      'not-realized', 'restoring', 'focused', 'no-resume-id', 'rebuilding', 'loop-active', 'preparing',
      'injecting', 'spawn-report-pending', 'no-ref', 'manager-routing', 'global-manager-routing',
      'stage-watched', 'has-queued-messages', 'not-idle', 'has-draft', 'never-touched', 'too-recent',
    ]
    for (const b of all) expect(reclaimWhyKey(b)).toMatch(/^paneMenu\.why\.reclaim-/)
  })

  it('names the user-fixable causes specifically', () => {
    expect(reclaimWhyKey('has-draft')).toBe('paneMenu.why.reclaim-draft')
    expect(reclaimWhyKey('has-queued-messages')).toBe('paneMenu.why.reclaim-queued')
    expect(reclaimWhyKey('stage-watched')).toBe('paneMenu.why.reclaim-watched')
    expect(reclaimWhyKey('not-idle')).toBe('paneMenu.why.reclaim-busy')
  })
})

describe('mentionWhyKey', () => {
  it('explains a pane without an address before anything else', () => {
    expect(mentionWhyKey({ hasAddress: false, focusId: 'b', paneId: 'a' })).toBe('paneMenu.why.no-address')
  })
  it('asks for another pane to type in', () => {
    expect(mentionWhyKey({ hasAddress: true, focusId: null, paneId: 'a' })).toBe('paneMenu.why.pick-other-pane')
    expect(mentionWhyKey({ hasAddress: true, focusId: 'a', paneId: 'a' })).toBe('paneMenu.why.pick-other-pane')
  })
  it('is null when the item works', () => {
    expect(mentionWhyKey({ hasAddress: true, focusId: 'b', paneId: 'a' })).toBeNull()
  })
})
