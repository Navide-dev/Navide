import { describe, expect, it, vi } from 'vitest'
import { createSwitchPendingPanes, SWITCH_SLOW_RETRY_MS } from '../switchPendingPanes'

// The list alone; what App.vue does with it is in App.switchFollow.behavior.
const at = { agentKey: 'claude', workspace: '/ws', target: 'account-b' }
const seen = { needsUser: false, stoppedBackground: false }

function list() {
  let clock = 0
  const timers: Array<() => void> = []
  const log = vi.fn()
  const attention = vi.fn()
  const panes = createSwitchPendingPanes({ log, attention, now: () => clock, setTimer: (fn) => timers.push(fn) })
  return { panes, log, attention, pass: (ms: number) => { clock += ms }, fire: () => { for (const fn of timers.splice(0)) fn() } }
}

describe('createSwitchPendingPanes', () => {
  it('keeps one entry per pane, and a newer switch replaces its target', () => {
    const { panes, log } = list()
    panes.track('p', at)
    panes.track('p', at)
    expect(log).toHaveBeenCalledTimes(1)
    panes.track('p', { ...at, target: 'account-c' })
    expect(panes.get('p')).toMatchObject({ target: 'account-c', state: 'queued', attempts: 0 })
  })

  it('follows the pane to its new id', () => {
    const { panes } = list()
    panes.track('old', at)
    panes.begin('old', 'account-b')
    panes.replaced('old', 'new')
    expect(panes.has('old')).toBe(false)
    expect(panes.finish('old', undefined, 'account-b', seen)).toEqual({ failed: false })
    expect(panes.has('new')).toBe(false)
  })

  it('asks for one more restart when the target changed while it restarted', () => {
    const { panes } = list()
    panes.track('old', at)
    panes.begin('old', 'account-b')
    panes.track('old', { ...at, target: 'account-c' })
    panes.replaced('old', 'new')
    expect(panes.finish('old', undefined, 'account-b', seen)).toEqual({ again: 'new', failed: false })
    expect(panes.has('new')).toBe(true)
  })

  it('a pane that was only waiting goes at once, without the wait of an earlier try', () => {
    const { panes, pass } = list()
    panes.track('p', at)
    panes.finish('p', 'busy', 'account-b', seen)
    expect(panes.due('p')).toBe(false)
    pass(2_000)
    expect(panes.due('p')).toBe(true)
    panes.finish('p', 'busy', 'account-b', seen)
    panes.wait('p', 'waiting-turn')
    expect(panes.due('p')).toBe(true)
  })

  it('drops a pane that is gone, and keeps one that cannot be resumed for the user', () => {
    const { panes } = list()
    panes.track('gone', at)
    panes.track('stuck', at)
    expect(panes.finish('gone', 'missing-pane', 'account-b', seen)).toEqual({ failed: true })
    expect(panes.finish('stuck', 'no-session', 'account-b', seen)).toEqual({ failed: true })
    expect(panes.has('gone')).toBe(false)
    expect(panes.get('stuck')?.state).toBe('no-resume')
    panes.prune(new Set())
    expect(panes.has('stuck')).toBe(false)
  })

  it('says nothing of an unattended pane that is gone by its turn', () => {
    const { panes } = list()
    panes.track('p', { ...at, unattended: true })
    expect(panes.finish('p', 'missing-pane', 'account-b', seen)).toEqual({ failed: false })
    expect(panes.has('p')).toBe(false)
  })

  it('says nothing of a pane another restart already replaced', () => {
    const { panes } = list()
    panes.track('old', at)
    panes.movedElsewhere('old', 'new')
    expect(panes.has('old')).toBe(false)
    expect(panes.has('new')).toBe(false)
    expect(panes.successor('old')).toBe('new')
    expect(panes.finish('old', 'missing-pane', 'account-b', seen)).toEqual({ failed: false })
    panes.prune(new Set())
    expect(panes.successor('old')).toBeUndefined()
  })

  it('names the pane its own restart put in place', () => {
    const { panes } = list()
    panes.track('old', at)
    panes.replaced('old', 'new')
    expect(panes.successor('old')).toBe('new')
    expect(panes.successor('new')).toBeUndefined()
  })

  // Two switches of the user in a row each restart it (12-28).
  it('names the pane that stands at the end when it was replaced more than once', () => {
    const { panes } = list()
    panes.track('first', at)
    panes.replaced('first', 'second')
    panes.replaced('second', 'third')
    // The one in between is closed; the third runs the conversation.
    panes.prune(new Set(['third']))
    expect(panes.successor('first')).toBe('third')
    expect(panes.successor('second')).toBe('third')
    expect(panes.finish('first', 'missing-pane', 'account-b', seen)).toEqual({ failed: false })
    // Gone as well: nothing stands in its place any more.
    panes.prune(new Set())
    expect(panes.successor('first')).toBeUndefined()
    expect(panes.successor('second')).toBeUndefined()
  })

  it('stops following replacements that lead back to where they began', () => {
    const { panes } = list()
    panes.track('a', at)
    panes.replaced('a', 'b')
    panes.replaced('b', 'a')
    expect(['a', 'b']).toContain(panes.successor('a'))
    panes.prune(new Set())
    expect(panes.successor('a')).toBeUndefined()
  })

  it('drops a pane whose conversation another pane runs, with nothing to say', () => {
    const { panes } = list()
    panes.track('p', at)
    expect(panes.finish('p', 'open-elsewhere', 'account-b', seen)).toEqual({ failed: false })
    expect(panes.has('p')).toBe(false)
  })

  it('counts no failure for a pane a newer conversation holds back', () => {
    const { panes } = list()
    panes.track('p', { ...at, unattended: true })
    for (let i = 0; i < 9; i++) expect(panes.finish('p', 'session-drifted', 'account-b', seen)).toEqual({ failed: false })
    expect(panes.get('p')).toMatchObject({ state: 'newer-conversation', failures: 0 })
  })

  it('tries an unattended pane less often after five failures, waits not counted, unless the user asks for it too', () => {
    const { panes, pass } = list()
    panes.track('p', { ...at, unattended: true })
    panes.track('q', { ...at, unattended: true })
    for (let i = 0; i < 9; i++) panes.finish('p', 'busy', 'account-b', seen)
    for (let i = 0; i < 4; i++) {
      expect(panes.finish('p', 'locked', 'account-b', seen).failed).toBe(false)
      panes.finish('q', 'locked', 'account-b', seen)
      panes.wait('p', 'waiting-turn')
    }
    expect(panes.follows('p', 'account-c')).toBe(true)
    panes.consent('p')
    expect(panes.finish('p', 'locked', 'account-b', seen)).toEqual({ again: 'p', failed: false })
    // Told as failed from here on, whatever it waits for next.
    panes.wait('p', 'waiting-turn')
    expect(panes.get('p')).toMatchObject({ state: 'failed', consent: false })
    pass(SWITCH_SLOW_RETRY_MS - 1)
    expect(panes.due('p')).toBe(false)
    pass(1)
    expect(panes.due('p')).toBe(true)
    expect(panes.follows('p', 'account-b')).toBe(true)
    expect(panes.follows('p', 'account-c')).toBe(false)
    expect(panes.get('p')?.state).toBe('failed')
    panes.track('q', at)
    for (let i = 0; i < 9; i++) panes.finish('q', 'locked', 'account-b', seen)
    expect(panes.finish('q', 'locked', 'account-b', seen)).toEqual({ again: 'q', failed: false })
    expect(panes.follows('q', 'account-c')).toBe(true)
  })

  it('tells the user once per switch, and not of a state that passed', () => {
    const { panes, attention, fire } = list()
    panes.track('p', at)
    panes.track('q', at)
    panes.track('brief', at)
    for (const id of ['p', 'q', 'brief']) panes.mark(id, 'background')
    panes.mark('brief', 'waiting-turn')
    fire()
    expect(attention.mock.calls).toEqual([[2, 'claude', 'account-b']])
    panes.mark('p', 'needs-user')
    fire()
    expect(attention).toHaveBeenCalledTimes(1)
  })

  it('logs each state and reason once, with short ids only', () => {
    const { panes, log } = list()
    panes.track('p', at)
    for (let i = 0; i < 5; i++) panes.finish('p', 'locked', 'account-b', seen)
    expect(log.mock.calls.map((c) => c[2])).toEqual(['queued target=account- try=0', 'queued reason=locked target=account- try=1'])
  })
})
