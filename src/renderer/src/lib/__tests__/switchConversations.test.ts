import { describe, expect, it } from 'vitest'
import { createSwitchConversations } from '../switchConversations'

describe('whether a switched pane is on its newest conversation', () => {
  it('only when it was asked, nothing newer was left, and it came back on that one', () => {
    const c = createSwitchConversations()
    expect(c.landing('p', { sessionId: 's1' })).toBe('unknown')
    c.note('p', 's1', false)
    expect(c.landing('p', { sessionId: 's1' })).toBe('latest')
    expect(c.landing('p', { sessionId: 's0' })).toBe('unknown')
    c.note('p', 's1', null)
    expect(c.landing('p', { sessionId: 's1' })).toBe('unknown')
    c.note('p', 's1', true)
    expect(c.landing('p', { sessionId: 's1' })).toBe('newer')
    c.note('p', '', false)
    expect(c.landing('p', { sessionId: '' })).toBe('unknown')
  })

  it('follows the pane to its new id and the conversation to its copy', () => {
    const c = createSwitchConversations()
    c.note('p', 's1', false)
    c.rekey('p', 'p2')
    expect(c.landing('p2', { sessionId: 's1' })).toBe('latest')
    // Copied, and the copy not named yet.
    expect(c.landing('p2', { sessionId: 's1', copiedFrom: 's1' })).toBe('unknown')
    c.copied('p2', 's0', 's9')
    expect(c.landing('p2', { sessionId: 's9' })).toBe('unknown')
    c.copied('p2', 's1', 's2')
    expect(c.landing('p2', { sessionId: 's2' })).toBe('latest')
    // Found since: it is no longer the newest.
    expect(c.landing('p2', { sessionId: 's2', newer: true })).toBe('newer')
  })
})
