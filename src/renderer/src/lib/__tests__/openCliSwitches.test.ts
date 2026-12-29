// @vitest-environment happy-dom
import { beforeEach, describe, expect, it } from 'vitest'
import { createOpenCliSwitches } from '../openCliSwitches'

const entry = { agentKey: 'claude', sessionId: 's1', handoff: 'carry on', at: 1_000 }

describe('CLI switches whose handoff is not in yet', () => {
  beforeEach(() => localStorage.clear())

  it('outlive the window, and go to the pane that comes back once', () => {
    createOpenCliSwitches(localStorage, () => 1_000).set('p1', entry)
    const next = createOpenCliSwitches(localStorage, () => 2_000)
    expect(next.has('p1')).toBe(false) // nothing on screen here yet
    expect(next.take('p1')).toEqual(entry)
    expect(next.take('p1')).toBeUndefined()
    expect(localStorage.length).toBe(0)
  })

  it('are gone with a pane closed for good, and kept for one only put away', () => {
    const open = createOpenCliSwitches(localStorage, () => 1_000)
    open.set('gone', entry)
    open.set('away', entry)
    open.close('gone', true)
    open.close('away', false)
    expect([open.has('gone'), open.has('away')]).toEqual([false, false])
    expect([open.take('gone'), open.take('away')]).toEqual([undefined, entry])
  })

  it('are still open after a restart for six hours', () => {
    createOpenCliSwitches(localStorage, () => 1_000).set('p1', entry)
    expect(createOpenCliSwitches(localStorage, () => 5 * 3_600_000).leftOpen('p1')).toEqual(entry)
    expect(createOpenCliSwitches(localStorage, () => 7 * 3_600_000).leftOpen('p1')).toBeUndefined()
    expect(createOpenCliSwitches(localStorage, () => 2_000).leftOpen('p2')).toBeUndefined()
  })

  it('a restart finds that the handoff was being typed; the window itself keeps the handoff', () => {
    const open = createOpenCliSwitches(localStorage, () => 1_000)
    open.set('p1', entry)
    open.setTyping('p1', true)
    expect(open.get('p1')).toEqual(entry)
    expect(createOpenCliSwitches(localStorage, () => 2_000).take('p1')).toEqual({ ...entry, handoff: '', typing: true })
    open.setTyping('p1', false)
    expect(createOpenCliSwitches(localStorage, () => 2_000).take('p1')).toEqual(entry)
    open.setTyping('p2', true) // none open
    expect(localStorage.length).toBe(0)
  })

  it('a pane back in this window with its conversation is not typed the handoff again; one started afresh is', () => {
    const open = createOpenCliSwitches(localStorage, () => 1_000)
    for (const id of ['kept', 'afresh', 'not-in']) open.set(id, entry)
    for (const id of ['kept', 'afresh', 'not-in']) open.setTyping(id, true)
    open.setTyping('not-in', false)
    expect(open.take('kept', true)).toEqual({ ...entry, handoff: '', typing: true })
    expect(open.take('afresh')).toEqual(entry)
    expect(open.take('not-in', true)).toEqual(entry)
    expect(localStorage.length).toBe(0)
    // The mark goes with the entry: the same id, switched again, starts without it.
    open.set('kept', entry)
    expect(open.take('kept', true)).toEqual(entry)
  })

  it('a mark that cannot be written leaves nothing a restart would type again', () => {
    let full = false
    const storage = new Proxy(localStorage, {
      get: (target, key) => key === 'setItem' && full
        ? () => { throw new Error('full') }
        : typeof target[key as keyof Storage] === 'function' ? (target[key as 'getItem']).bind(target) : target[key as keyof Storage],
    })
    const open = createOpenCliSwitches(storage, () => 1_000)
    open.set('p1', entry)
    full = true
    open.setTyping('p1', true)
    expect(open.has('p1')).toBe(true)
    expect(createOpenCliSwitches(localStorage, () => 2_000).take('p1')).toBeUndefined()
  })

  it('are dropped after a month, and an unreadable one is none', () => {
    createOpenCliSwitches(localStorage, () => 1_000).set('old', entry)
    localStorage.setItem('agentTeam.openCliSwitch:bad', '{')
    localStorage.setItem('other', '{')
    const later = createOpenCliSwitches(localStorage, () => 40 * 24 * 3_600_000)
    expect(later.take('bad')).toBeUndefined()
    later.set('new', { ...entry, at: 40 * 24 * 3_600_000 })
    expect(Object.keys(localStorage).sort()).toEqual(['agentTeam.openCliSwitch:new', 'other'])
  })
})
