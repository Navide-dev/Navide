import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createStoredCommandLookup } from './stored-command-lookup'
import type { StoredCommandItem, StoredCommandLookup, StoredCommandLookupDeps, StoredCommandReply } from './stored-command-lookup'

const WS = '/work/project'
const LIMIT = 10_000
const PAUSE = 500
const GATHER = 25
const CHUNK = 25
const PROBE = 5_000

type Query = StoredCommandLookupDeps['query']

const item = (n: number | string): StoredCommandItem => ({ paneId: `p${n}`, command: `run ${n}` })
const panes = (count: number): StoredCommandItem[] => Array.from({ length: count }, (_, i) => item(i))
const ids = (items: StoredCommandItem[]): string[] => items.map((i) => i.paneId)
const allKnown = (items: StoredCommandItem[], value = true): StoredCommandReply =>
  ({ status: 'ok', known: Object.fromEntries(items.map((i) => [i.paneId, value])) })
const hang = (): Promise<never> => new Promise(() => { /* never answers */ })
const after = <T>(ms: number, value: T): Promise<T> => new Promise((r) => setTimeout(() => r(value), ms))

function setup(impl: Query, over: Partial<StoredCommandLookupDeps> = {}) {
  const query = vi.fn(impl)
  const onUnanswered = vi.fn()
  const lookup = createStoredCommandLookup({
    query,
    sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
    timeoutMs: LIMIT,
    intervalMs: PAUSE,
    gatherMs: GATHER,
    chunkSize: CHUNK,
    probeMs: PROBE,
    onUnanswered,
    ...over,
  })
  return { query, onUnanswered, lookup }
}

/** Record when a verdict lands, on the fake clock. */
function track(p: Promise<string>) {
  const seen: { verdict?: string; at?: number } = {}
  const t0 = Date.now()
  void p.then((v) => { seen.verdict = v; seen.at = Date.now() - t0 })
  return seen
}

/** Resolve every item, `width` at a time, as a cold restore does. */
function drain(lookup: StoredCommandLookup, items: StoredCommandItem[], width: number) {
  const seen: { verdicts: Record<string, string>; doneAt?: number } = { verdicts: {} }
  const t0 = Date.now()
  let next = 0
  const worker = async () => {
    while (next < items.length) {
      const it = items[next++]
      seen.verdicts[it.paneId] = await lookup.resolve(WS, it)
    }
  }
  void Promise.all(Array.from({ length: width }, worker)).then(() => { seen.doneAt = Date.now() - t0 })
  return seen
}
const count = (verdicts: Record<string, string>, v: string) => Object.values(verdicts).filter((x) => x === v).length

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers() })

describe('what is asked, and in which requests', () => {
  it('asks a few panes per request, each pane once', async () => {
    const { query, lookup } = setup(async (_ws, items) => allKnown(items))
    const items = panes(200)
    lookup.beginWave(ids(items))
    const seen = drain(lookup, items, 200)
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(count(seen.verdicts, 'registered')).toBe(200)
    expect(query).toHaveBeenCalledTimes(200 / CHUNK)
    expect(query.mock.calls.flatMap(([, its]) => ids(its))).toEqual(ids(items))
  })

  it('never asks about a pane of the wave that does not need an answer', async () => {
    const { query, lookup } = setup(async (_ws, items) => allKnown(items))
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(5), 5)
    await vi.advanceTimersByTimeAsync(LIMIT * 2)
    expect(count(seen.verdicts, 'registered')).toBe(5)
    expect(query.mock.calls.map(([, its]) => ids(its))).toEqual([ids(panes(5))])
  })

  it('sends nothing for a wave in which no pane needs an answer', async () => {
    const { query, onUnanswered, lookup } = setup(async (_ws, items) => allKnown(items))
    const wave = lookup.beginWave(ids(panes(5)))
    await vi.advanceTimersByTimeAsync(LIMIT * 2)
    wave.end()
    expect(query).not.toHaveBeenCalled()
    expect(onUnanswered).not.toHaveBeenCalled()
  })

  it('answers each pane with its own verdict', async () => {
    const { lookup } = setup(async () => ({ status: 'ok', known: { p0: true, p1: false } }))
    lookup.beginWave(['p0', 'p1'])
    const seen = drain(lookup, panes(2), 2)
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(seen.verdicts).toEqual({ p0: 'registered', p1: 'unregistered' })
  })

  it('releases panes as a slow store works through them, not all or nothing', async () => {
    // 50 ms per pane, one request at a time: 200 panes take the whole limit.
    let tail: Promise<unknown> = Promise.resolve()
    const { lookup } = setup((_ws, items) => {
      const reply = tail.then(() => after(50 * items.length, allKnown(items)))
      tail = reply
      return reply
    })
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(200), 200)
    await vi.advanceTimersByTimeAsync(GATHER + 50 * CHUNK)
    expect(count(seen.verdicts, 'registered')).toBe(CHUNK)
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(count(seen.verdicts, 'registered')).toBeGreaterThanOrEqual(200 - CHUNK)
    expect(Object.keys(seen.verdicts)).toHaveLength(200)
  })
})

describe('one time limit per wave', () => {
  it.each([200, 4])('holds 200 panes in one limit when the store never replies, %i at a time', async (width) => {
    const { query, onUnanswered, lookup } = setup(hang)
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(200), width)
    await vi.advanceTimersByTimeAsync(LIMIT - 1)
    expect(Object.keys(seen.verdicts)).toHaveLength(0)
    await vi.advanceTimersByTimeAsync(1)
    expect(seen.doneAt).toBe(LIMIT)
    expect(count(seen.verdicts, 'unknown')).toBe(200)
    expect(query).toHaveBeenCalledTimes(Math.ceil(width / CHUNK))
    expect(onUnanswered).toHaveBeenCalledTimes(1)
    expect(onUnanswered).toHaveBeenCalledWith(width, 'no reply')
  })

  it('counts from the first pane that asks, not from each pane', async () => {
    const { lookup } = setup(hang)
    lookup.beginWave(['p0', 'p1'])
    track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT - 1000)
    const late = track(lookup.resolve(WS, item(1)))
    await vi.advanceTimersByTimeAsync(1000)
    expect(late).toEqual({ verdict: 'unknown', at: 1000 })
  })

  it('does not run while nobody waits, so a long restore on a healthy store holds nothing', async () => {
    const { lookup } = setup(async (_ws, items) => allKnown(items))
    lookup.beginWave(ids(panes(50)))
    for (const it of panes(50)) {
      const seen = track(lookup.resolve(WS, it))
      await vi.advanceTimersByTimeAsync(3000)
      expect(seen.verdict).toBe('registered')
    }
  })

  it('lets panes the store does answer through while others are left out', async () => {
    const missing = new Set(['p0', 'p10', 'p20', 'p30'])
    const { lookup } = setup(async (_ws, items) => allKnown(items.filter((i) => !missing.has(i.paneId))))
    lookup.beginWave(ids(panes(40)))
    const seen = drain(lookup, panes(40), 4)
    await vi.advanceTimersByTimeAsync(LIMIT + 1000)
    expect(seen.doneAt).toBeLessThanOrEqual(LIMIT + 1000)
    expect(Object.entries(seen.verdicts).filter(([, v]) => v === 'unknown').map(([id]) => id).sort()).toEqual([...missing].sort())
    expect(count(seen.verdicts, 'registered')).toBe(36)
  })

  it('still asks once and always ends with a limit of zero', async () => {
    const { query, lookup } = setup(hang, { timeoutMs: 0, gatherMs: 0 })
    const seen = track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(0)
    expect(query).toHaveBeenCalledTimes(1)
    expect(seen.verdict).toBe('unknown')
  })
})

describe('a store that comes back after the limit', () => {
  /** Silent until `up`, then answers; a request sent while silent never returns. */
  function flapping() {
    const state = { up: false }
    return { state, ...setup((_ws, items) => (state.up ? Promise.resolve(allKnown(items)) : hang()), {}) }
  }

  it('is probed with one held pane every few seconds, and that pane stays held', async () => {
    const { query, lookup } = setup(async () => ({ status: 'unavailable' }))
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(100), 100)
    await vi.advanceTimersByTimeAsync(LIMIT)
    query.mockClear()
    await vi.advanceTimersByTimeAsync(PROBE * 4)
    expect(query).toHaveBeenCalledTimes(4)
    expect(query.mock.calls.every(([, its]) => its.length === 1)).toBe(true)
    query.mockImplementation(async (_ws, items) => allKnown(items))
    await vi.advanceTimersByTimeAsync(PROBE)
    expect(count(seen.verdicts, 'unknown')).toBe(100)
  })

  it('answers the panes whose turn comes later, and stops probing', async () => {
    let up = false
    const { query, lookup } = setup(async (_ws, items) => (up ? allKnown(items) : { status: 'unavailable' }))
    lookup.beginWave(['p0', 'p1', 'p2'])
    const first = track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(first.verdict).toBe('unknown')
    expect(await lookup.resolve(WS, item(1))).toBe('unknown')
    up = true
    await vi.advanceTimersByTimeAsync(PROBE)
    const later = track(lookup.resolve(WS, item(2)))
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(later.verdict).toBe('registered')
    query.mockClear()
    await vi.advanceTimersByTimeAsync(PROBE * 4)
    expect(query).not.toHaveBeenCalled()
  })

  it('is waited on once more if it falls silent again, and never a third time', async () => {
    const { state, query, lookup } = flapping()
    lookup.beginWave(ids(panes(10)))
    track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    state.up = true
    await vi.advanceTimersByTimeAsync(PROBE)
    state.up = false
    const second = track(lookup.resolve(WS, item(1)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(second).toEqual({ verdict: 'unknown', at: LIMIT })
    state.up = true
    query.mockClear()
    await vi.advanceTimersByTimeAsync(PROBE * 4)
    expect(await lookup.resolve(WS, item(3))).toBe('unknown')
    expect(query).not.toHaveBeenCalled()
  })

  it('is found again when, after the limit, it only fails for a moment', async () => {
    // One pane is never answered, so the wave spends its limit on a healthy
    // store; later the store fails for a second and recovers.
    let failing = false
    const { lookup } = setup(async (_ws, items) => {
      if (failing) throw new Error('WebSocket closed')
      return allKnown(items.filter((i) => i.paneId !== 'p0'))
    })
    lookup.beginWave(ids(panes(10)))
    track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    failing = true
    const during = track(lookup.resolve(WS, item(1)))
    await vi.advanceTimersByTimeAsync(1000)
    expect(during.verdict).toBe('unknown')
    failing = false
    await vi.advanceTimersByTimeAsync(PROBE)
    const later = track(lookup.resolve(WS, item(2)))
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(later.verdict).toBe('registered')
  })

  it('never makes a wave wait longer than twice the limit in all', async () => {
    const { lookup } = setup((_ws, items) => after(LIMIT - 100, allKnown(items)))
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(200), 4)
    await vi.advanceTimersByTimeAsync(LIMIT * 2)
    expect(seen.doneAt).toBeLessThanOrEqual(LIMIT * 2)
    expect(Object.keys(seen.verdicts)).toHaveLength(200)
  })
})

describe('only an explicit answer counts', () => {
  const silent: Array<[string, Query]> = [
    ['an unavailable store', async () => ({ status: 'unavailable' })],
    ['an unavailable store that still lists the pane', async () => ({ status: 'unavailable', known: { p0: true } })],
    ['an unavailable store that lists the pane as false', async () => ({ status: 'unavailable', known: { p0: false } })],
    ['an empty reply', async () => null],
    ['a failed request', async () => { throw new Error('WebSocket closed') }],
    ['a reply without the pane', async () => ({ status: 'ok', known: {} })],
    ['a reply without any list', async () => ({ status: 'ok' })],
    ['an answer that is not a boolean', async () => ({ status: 'ok', known: { p0: 'true' } })],
  ]
  it.each(silent)('%s is retried, then unknown', async (_name, impl) => {
    const { query, lookup } = setup(impl)
    const seen = track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT - 1)
    expect(seen.verdict).toBeUndefined()
    expect(query.mock.calls.length).toBeGreaterThan(1)
    await vi.advanceTimersByTimeAsync(1)
    expect(seen).toEqual({ verdict: 'unknown', at: LIMIT })
  })

  it('does not read an inherited property name as an answer', async () => {
    const { lookup } = setup(async () => ({ status: 'ok', known: {} }))
    const seen = track(lookup.resolve(WS, { paneId: 'toString', command: 'x' }))
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(seen.verdict).toBe('unknown')
  })

  it('asks again only for the panes left out', async () => {
    let calls = 0
    const { query, lookup } = setup(async (_ws, items) => {
      calls++
      return calls === 1 ? { status: 'ok', known: { p0: true, p2: false } } : allKnown(items)
    })
    lookup.beginWave(ids(panes(4)))
    const seen = drain(lookup, panes(4), 4)
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(seen.verdicts).toEqual({ p0: 'registered', p2: 'unregistered' })
    await vi.advanceTimersByTimeAsync(PAUSE)
    expect(seen.verdicts).toEqual({ p0: 'registered', p1: 'registered', p2: 'unregistered', p3: 'registered' })
    expect(query.mock.calls[1][1]).toEqual([item(1), item(3)])
  })

  it('uses an answer that arrives late but inside the limit', async () => {
    const { lookup } = setup((_ws, items) => after(LIMIT - GATHER - 1, allKnown(items)))
    const seen = track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT - 1)
    expect(seen.verdict).toBe('registered')
  })
})

describe('a request that fails holds only its own panes', () => {
  it('leaves the other requests alone when one never returns', async () => {
    const { lookup } = setup((_ws, items) => (items.some((i) => i.paneId === 'p30') ? hang() : Promise.resolve(allKnown(items))))
    lookup.beginWave(ids(panes(100)))
    const seen = drain(lookup, panes(100), 100)
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(count(seen.verdicts, 'registered')).toBe(75)
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(count(seen.verdicts, 'unknown')).toBe(CHUNK)
  })

  it.each(['INTERNAL_ERROR', 'STORAGE_UNAVAILABLE', 'SOMETHING_NEW', ''])('does not blame the panes for %j: it is retried', async (code) => {
    let failing = true
    const { query, onUnanswered, lookup } = setup(async (_ws, items) => (failing ? { error: code } : allKnown(items)))
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(200), 200)
    await vi.advanceTimersByTimeAsync(1000)
    expect(Object.keys(seen.verdicts)).toHaveLength(0)
    expect(query.mock.calls.length).toBeLessThanOrEqual(3 * (200 / CHUNK))
    failing = false
    await vi.advanceTimersByTimeAsync(PAUSE)
    expect(count(seen.verdicts, 'registered')).toBe(200)
    expect(onUnanswered).not.toHaveBeenCalled()
  })

  it('holds the panes at the limit when such an error never clears', async () => {
    const { query, onUnanswered, lookup } = setup(async () => ({ error: 'INTERNAL_ERROR' }))
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(200), 200)
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(seen.doneAt).toBe(LIMIT)
    expect(count(seen.verdicts, 'unknown')).toBe(200)
    expect(query.mock.calls.length).toBeLessThanOrEqual((LIMIT / PAUSE) * (200 / CHUNK))
    expect(onUnanswered).toHaveBeenCalledWith(200, 'error: INTERNAL_ERROR')
  })

  const final: Array<[string, number]> = [['UNKNOWN_TYPE', 200], ['UNKNOWN_TYPE', 4], ['unknown_type', 200], ['BAD_REQUEST', 200], ['BAD_REQUEST', 4]]
  it.each(final)('holds the panes at once and asks no more after %s, %i at a time', async (code, width) => {
    const { query, onUnanswered, lookup } = setup(async () => ({ error: code }))
    lookup.beginWave(ids(panes(200)))
    const seen = drain(lookup, panes(200), width)
    await vi.advanceTimersByTimeAsync(GATHER * (200 / Math.min(width, CHUNK)))
    expect(count(seen.verdicts, 'unknown')).toBe(200)
    // Each pane is part of exactly one request.
    expect(query.mock.calls.flatMap(([, its]) => ids(its)).sort()).toEqual(ids(panes(200)).sort())
    expect(onUnanswered).toHaveBeenCalledWith(Math.min(width, CHUNK), `error: ${code}`)
    query.mockClear()
    await vi.advanceTimersByTimeAsync(LIMIT * 2)
    expect(query).not.toHaveBeenCalled()
  })

  it('holds only the pane the store marks as unusable', async () => {
    const { query, lookup } = setup(async (_ws, items) => ({
      status: 'ok',
      folder_used: WS,
      known: Object.fromEntries(items.map((i) => [i.paneId, i.paneId !== 'p3'])),
      rejected: { p3: 'bad-command' },
    }))
    lookup.beginWave(ids(panes(10)))
    const seen = drain(lookup, panes(10), 10)
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(seen.verdicts.p3).toBe('unregistered')
    expect(count(seen.verdicts, 'registered')).toBe(9)
    expect(query).toHaveBeenCalledTimes(1)
  })
})

describe('an answer belongs to one workspace, pane, command and moment', () => {
  it('never puts two commands for one pane in the same request', async () => {
    const { query, lookup } = setup(async (_ws, items) => allKnown(items, items[0].command === 'run 0'))
    lookup.beginWave(['p0'])
    const a = track(lookup.resolve(WS, item(0)))
    const b = track(lookup.resolve(WS, { paneId: 'p0', command: 'something else' }))
    await vi.advanceTimersByTimeAsync(GATHER)
    expect([a.verdict, b.verdict]).toEqual(['registered', 'unregistered'])
    expect(query.mock.calls.every(([, its]) => its.length === 1)).toBe(true)
  })

  it('asks each workspace about its own panes', async () => {
    const { lookup } = setup(async (ws, items) => allKnown(items, ws === WS))
    lookup.beginWave(['p0', 'p1'])
    const a = track(lookup.resolve(WS, item(0)))
    const b = track(lookup.resolve('/work/other', item(1)))
    await vi.advanceTimersByTimeAsync(GATHER)
    expect([a.verdict, b.verdict]).toEqual(['registered', 'unregistered'])
  })

  it('never reuses an answer, within a wave or after it', async () => {
    let registered = true
    const { query, lookup } = setup(async (_ws, items) => allKnown(items, registered), { gatherMs: 0 })
    const wave = lookup.beginWave(['p0'])
    const ask = async () => {
      const seen = track(lookup.resolve(WS, item(0)))
      await vi.advanceTimersByTimeAsync(0)
      return seen.verdict
    }
    expect(await ask()).toBe('registered')
    registered = false
    expect(await ask()).toBe('unregistered')
    wave.end()
    registered = true
    expect(await ask()).toBe('registered')
    expect(query).toHaveBeenCalledTimes(3)
  })
})

describe('waves', () => {
  it('stops probing when the wave ends', async () => {
    const { query, lookup } = setup(async () => ({ status: 'unavailable' }))
    const wave = lookup.beginWave(['p0'])
    track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    wave.end()
    query.mockClear()
    await vi.advanceTimersByTimeAsync(LIMIT * 3)
    expect(query).not.toHaveBeenCalled()
  })

  it('gives a pane outside the wave a full limit of its own, though the wave is spent', async () => {
    const { lookup } = setup(hang)
    lookup.beginWave(['p0'])
    track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    const other = track(lookup.resolve(WS, item(1)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(other).toEqual({ verdict: 'unknown', at: LIMIT })
  })

  it('keeps two open waves apart', async () => {
    const { lookup } = setup((_ws, items) => (items.some((i) => i.paneId === 'p0') ? hang() : Promise.resolve(allKnown(items))))
    const first = lookup.beginWave(['p0', 'p1'])
    lookup.beginWave(['p2'])
    const held = track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(held.verdict).toBe('unknown')
    first.end()
    const other = track(lookup.resolve(WS, item(2)))
    await vi.advanceTimersByTimeAsync(GATHER)
    expect(other.verdict).toBe('registered')
  })
})

describe('retrying a held command', () => {
  it('asks again with a full time limit and returns the new verdict', async () => {
    let up = false
    const { lookup } = setup(async (_ws, items) => (up ? allKnown(items) : { status: 'unavailable' }))
    const first = track(lookup.resolve(WS, item(0)))
    await vi.advanceTimersByTimeAsync(LIMIT)
    expect(first.verdict).toBe('unknown')
    const retry = track(lookup.resolve(WS, { paneId: 'new-id', command: 'run 0' }))
    await vi.advanceTimersByTimeAsync(LIMIT - PAUSE - GATHER - 1)
    expect(retry.verdict).toBeUndefined()
    up = true
    await vi.advanceTimersByTimeAsync(PAUSE)
    expect(retry.verdict).toBe('registered')
  })
})
