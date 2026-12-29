import { describe, expect, it, vi } from 'vitest'
import { createPaneContinueRegistry } from '../paneContinueRegistry'
import {
  createSwitchRestartCoalescer,
  orderSwitchRestarts,
  screenShowsLimit,
} from '../accountSwitchRestart'
import { LOOP_FAILOVER_RESUME_TIMEOUT_MS } from '../loopFailoverResume'

/** A registry driven by hand: panes, their readiness and what was typed. */
function harness() {
  const live = new Set<string>()
  const ready = new Set<string>()
  const typed: Array<[string, string]> = []
  const gaveUp: string[] = []
  let now = 1_000
  const reg = createPaneContinueRegistry()
  const tick = () => reg.tick(now, {
    exists: (id) => live.has(id),
    limitLit: () => false,
    promptFree: (id) => ready.has(id),
    send: async (id, text) => { typed.push([id, text]); return true },
    giveUp: (id) => { gaveUp.push(id) },
  })
  return { live, ready, typed, gaveUp, reg, tick, advance: (ms: number) => { now += ms }, now: () => now }
}

describe('pane continue registry (fix 1)', () => {
  it('a continue owed to a pane follows it through a rebuild instead of being dropped', async () => {
    const h = harness()
    h.live.add('p1')
    h.reg.arm('p1', 'go on', h.now())
    await h.tick()
    // A second switch rebuilds the pane before it came back to its prompt.
    h.live.delete('p1')
    await h.tick() // mid-swap: neither id is listed — keep waiting
    h.reg.rekey('p1', 'p2', h.now())
    h.live.add('p2')
    h.ready.add('p2')
    await h.tick()
    expect(h.typed).toEqual([['p2', 'go on']])
    expect(h.reg.has('p1')).toBe(false)
    expect(h.reg.has('p2')).toBe(false)
  })

  it('lists the panes still owed a continue, under their current ids', () => {
    const h = harness()
    h.reg.arm('p1', 'go on', h.now())
    h.reg.rekey('p1', 'p2', h.now())
    expect(h.reg.ids()).toEqual(['p2'])
  })

  it('sends once per pane after three switches in a row', async () => {
    const h = harness()
    h.live.add('a')
    h.reg.arm('a', 'to B', h.now())
    h.live.delete('a'); h.reg.rekey('a', 'b', h.now()); h.live.add('b')
    h.reg.arm('b', 'to C', h.now())
    h.live.delete('b'); h.reg.rekey('b', 'c', h.now()); h.live.add('c')
    h.reg.arm('c', 'to D', h.now())
    h.ready.add('c')
    await h.tick()
    await h.tick()
    expect(h.typed).toEqual([['c', 'to D']])
  })

  it('is still sent, once, when the pane is rebuilt in the middle of sending it', async () => {
    const reg = createPaneContinueRegistry()
    const typed: string[] = []
    const giveUp = vi.fn()
    let endFirst = (_ok: boolean): void => {}
    const deps = {
      exists: () => true, limitLit: () => false, promptFree: () => true, giveUp,
      send: (id: string) => {
        if (id === 'p1') return new Promise<boolean>((done) => { endFirst = done })
        typed.push(id)
        return Promise.resolve(true)
      },
    }
    reg.arm('p1', 'go on', 0)
    const first = reg.tick(1, deps)
    reg.rekey('p1', 'p2', 2)
    endFirst(false)
    await first
    await reg.tick(3, deps)
    await reg.tick(4, deps)
    expect(typed).toEqual(['p2'])
    expect(reg.has('p2')).toBe(false)
  })

  it('gives up to the Continue button past the timeout, and forgets a pane that never came back', async () => {
    const h = harness()
    h.live.add('p1')
    h.reg.arm('p1', 'go on', h.now())
    h.reg.arm('gone', 'go on', h.now())
    h.advance(LOOP_FAILOVER_RESUME_TIMEOUT_MS)
    await h.tick()
    expect(h.gaveUp).toEqual(['p1'])
    expect(h.reg.size()).toBe(0)
    expect(h.typed).toEqual([])
  })

  it('a failed send falls back to the Continue button', async () => {
    const reg = createPaneContinueRegistry()
    const giveUp = vi.fn()
    reg.arm('p1', 'go on', 0)
    await reg.tick(1, { exists: () => true, limitLit: () => false, promptFree: () => true, send: async () => false, giveUp })
    expect(giveUp).toHaveBeenCalledWith('p1')
    expect(reg.has('p1')).toBe(false)
  })
})

describe('switch restart coalescer (fix 2)', () => {
  it('three switches in quick succession run one follow-up, not one restart round each', async () => {
    let release!: () => void
    const runs: Array<{ limited: string[]; since: number }> = []
    let clock = 0
    const co = createSwitchRestartCoalescer(async (_agent, req) => {
      runs.push({ limited: [...req.limited.keys()], since: req.since })
      if (runs.length === 1) await new Promise<void>((r) => { release = r })
    }, () => clock)
    const first = co.request('claude', new Map([['a', 1]]))
    clock = 10
    const second = co.request('claude', new Map([['b', 2]]))
    clock = 20
    const third = co.request('claude', new Map([['c', 3]]))
    // Neither later request starts a round of its own while the first runs.
    expect(runs).toHaveLength(1)
    release()
    await Promise.all([first, second, third])
    expect(runs).toEqual([
      { limited: ['a'], since: 0 },
      // One follow-up for both, carrying every pane either saw at its limit,
      // judged from the latest switch.
      { limited: ['b', 'c'], since: 20 },
    ])
  })

  it('keeps the user in a follow-up any one of its switches was theirs', async () => {
    let release!: () => void
    const seen: Array<boolean | undefined> = []
    const co = createSwitchRestartCoalescer(async (_agent, req) => {
      seen.push(req.byUser)
      if (seen.length === 1) await new Promise<void>((r) => { release = r })
    }, () => 0)
    const rounds = [co.request('claude', new Map()), co.request('claude', new Map(), true), co.request('claude', new Map())]
    release()
    await Promise.all(rounds)
    expect(seen).toEqual([false, true])
  })

  it('does not hold a request back when nothing is running', async () => {
    const run = vi.fn(async () => {})
    const co = createSwitchRestartCoalescer(run, () => 5)
    await co.request('claude', new Map())
    await co.request('codex', new Map())
    expect(run).toHaveBeenCalledTimes(2)
  })

  it('a failing round does not wedge the agent', async () => {
    let calls = 0
    const co = createSwitchRestartCoalescer(async () => { calls++; if (calls === 1) throw new Error('x') }, () => 0)
    await co.request('claude', new Map()).catch(() => {})
    await co.request('claude', new Map())
    expect(calls).toBe(2)
  })
})

describe('restart order (fix 5)', () => {
  it('puts panes the limit stopped first, then chat-bound ones, keeping order otherwise', () => {
    const order = orderSwitchRestarts(['idle1', 'bound', 'limited', 'idle2', 'both'], {
      atLimit: (id) => id === 'limited' || id === 'both',
      chatBound: (id) => id === 'bound' || id === 'both',
    })
    expect(order).toEqual(['limited', 'both', 'bound', 'idle1', 'idle2'])
  })
})

describe('limit on screen (fix 3)', () => {
  const MENU = [
    "You've hit your limit · resets 4pm",
    'What do you want to do?',
    '❯ 1. Stop and wait for limit to reset',
    '  2. Wait here, then continue automatically at 4pm',
    '  3. Switch to usage credits',
    'Enter to confirm · Esc to cancel',
  ].join('\n')

  it('sees the limit menu', () => {
    expect(screenShowsLimit(MENU, () => false)).toBe(true)
  })

  it('sees the limit sentence in the last lines, with the prompt box under it', () => {
    const screen = ['old work', ...Array(30).fill('line'), "⎿ You've hit your limit · resets 4pm", '', '╭──╮', '│ > │', '╰──╯'].join('\n')
    const seen: string[] = []
    expect(screenShowsLimit(screen, (tail) => { seen.push(tail); return tail.includes('hit your limit') })).toBe(true)
    // Only the last lines are judged.
    expect(seen[0]).not.toContain('old work')
  })

  it('a sentence far up the screen is not the pane being stopped now', () => {
    const screen = ["You've hit your limit · resets 4pm", ...Array(30).fill('later output')].join('\n')
    expect(screenShowsLimit(screen, (tail) => tail.includes('hit your limit'))).toBe(false)
  })
})
