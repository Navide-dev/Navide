import { describe, expect, it } from 'vitest'
import { SWITCH_PENDING_HOLD_MAX_MS, createSwitchPendingHolds } from '../switchPendingHolds'

describe('switch pending holds', () => {
  it('holds a pane from being planned until its restart settles', () => {
    const h = createSwitchPendingHolds(() => 0)
    expect(h.has('p')).toBe(false)
    h.add('p')
    expect(h.has('p')).toBe(true)
    h.release('p')
    expect(h.has('p')).toBe(false)
  })

  it('a later switch planning the same pane keeps it held when the earlier plan settles', () => {
    // The second switch's deferred restart supersedes the first one's, whose
    // settle must not lift the hold the second still needs.
    const h = createSwitchPendingHolds(() => 0)
    h.add('p')
    h.add('p')
    h.release('p')
    expect(h.has('p')).toBe(true)
    h.release('p')
    expect(h.has('p')).toBe(false)
  })

  it('never holds past its bound: a message is late at worst, never lost', () => {
    let t = 0
    const h = createSwitchPendingHolds(() => t)
    h.add('p')
    t = SWITCH_PENDING_HOLD_MAX_MS - 1
    expect(h.has('p')).toBe(true)
    t = SWITCH_PENDING_HOLD_MAX_MS
    expect(h.has('p')).toBe(false)
  })

  it('releasing a pane never held is harmless', () => {
    const h = createSwitchPendingHolds(() => 0)
    h.release('x')
    expect(h.has('x')).toBe(false)
  })
})
