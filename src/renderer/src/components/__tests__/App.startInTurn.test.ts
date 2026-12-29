import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import ts from 'typescript'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { COLD_RESTORE_SETTLE_TIMEOUT_MS, COLD_RESTORE_STARTING_LIMIT, createStartingSlots, waitUntil } from '../../lib/resumeBehavior'

// App.vue cannot be mounted: startInTurn is taken from its source and run.
const app = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
function cut(start: string, end: string): string {
  const i = app.indexOf(start)
  expect(i, start).toBeGreaterThan(-1)
  return app.slice(i, app.indexOf(end, i) + end.length)
}
const js = ts.transpileModule(cut('const inTurn = new Set<string>()', '\n}\n'), { compilerOptions: { target: ts.ScriptTarget.ES2020 } }).outputText

type Start = (id: string) => Promise<void>
function build(start: Start, ids: string[], owned: string[] = []) {
  const panes = { value: ids.map((id) => ({ id, preparationStatus: 'ready' })) }
  const slots = createStartingSlots(COLD_RESTORE_STARTING_LIMIT)
  const fns = new Function(
    'startingSlots', 'acp', 'heldStarts', 'panes', 'waitUntil', 'COLD_RESTORE_SETTLE_TIMEOUT_MS',
    `${js}\nreturn { startInTurn, inTurn }`,
  )(slots, { owns: (id: string) => owned.includes(id), startWaiting: start }, { startWaiting: start }, panes, waitUntil, COLD_RESTORE_SETTLE_TIMEOUT_MS) as
    { startInTurn(ids: string[]): void; inTurn: Set<string> }
  return { ...fns, panes, slots }
}

describe('panes that need not wait for the user any more start a few at a time', () => {
  beforeEach(() => { vi.useFakeTimers() })
  afterEach(() => { vi.useRealTimers() })
  const ten = Array.from({ length: 10 }, (_, i) => `p${i}`)

  it('never more than a restore starts at once, in order, chat panes too', async () => {
    const over: Array<() => void> = []
    const begun: string[] = []
    const { startInTurn, inTurn } = build((id) => { begun.push(id); return new Promise((r) => over.push(r)) }, ten, ['p1', 'p6'])
    startInTurn(ten)
    await vi.advanceTimersByTimeAsync(1000)
    expect(begun).toEqual(ten.slice(0, 4))
    expect([...inTurn]).toEqual(ten.slice(4))
    over[0]()
    await vi.advanceTimersByTimeAsync(1000)
    expect(begun).toEqual(ten.slice(0, 5))
    while (begun.length < 10 || over.length) {
      over.splice(0).forEach((done) => done())
      await vi.advanceTimersByTimeAsync(1000)
    }
    expect(begun).toEqual(ten)
    expect(inTurn.size).toBe(0)
  })

  it('a pane still being prepared keeps its place, one that is closed does not', async () => {
    const begun: string[] = []
    const { startInTurn, panes } = build(async (id) => { begun.push(id) }, ten)
    for (const p of panes.value.slice(0, 4)) p.preparationStatus = 'preparing'
    startInTurn(ten)
    await vi.advanceTimersByTimeAsync(5000)
    expect(begun).toHaveLength(4)
    panes.value.splice(0, 1)
    await vi.advanceTimersByTimeAsync(5000)
    expect(begun).toHaveLength(10)
  })

  it('one that never comes up, or fails, does not keep the others', async () => {
    const begun: string[] = []
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const { startInTurn } = build((id) => {
      begun.push(id)
      return id < 'p3' ? new Promise(() => {}) : Promise.reject(new Error('no'))
    }, ten)
    startInTurn(ten)
    await vi.advanceTimersByTimeAsync(10_000)
    expect(begun).toHaveLength(10)
    expect(warn).toHaveBeenCalledTimes(7)
    warn.mockRestore()
  })

  it('places taken by a restore count, and are given back after the time limit', async () => {
    const begun: string[] = []
    const { startInTurn, slots } = build((id) => { begun.push(id); return new Promise(() => {}) }, ten)
    const taken = await Promise.all([slots.acquire(), slots.acquire(), slots.acquire()])
    startInTurn(ten)
    await vi.advanceTimersByTimeAsync(1000)
    expect(begun).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(COLD_RESTORE_SETTLE_TIMEOUT_MS)
    expect(begun).toHaveLength(2)
    taken.forEach((release) => release())
    await vi.advanceTimersByTimeAsync(1000)
    expect(begun).toHaveLength(5)
  })

  it('switched off twice, a pane is in the line once', async () => {
    const begun: string[] = []
    const { startInTurn, slots } = build(async (id) => { begun.push(id) }, ten)
    const taken = await Promise.all(Array.from({ length: COLD_RESTORE_STARTING_LIMIT }, () => slots.acquire()))
    startInTurn(ten)
    startInTurn(ten)
    taken.forEach((release) => release())
    await vi.advanceTimersByTimeAsync(10_000)
    expect(begun).toEqual(ten)
  })

  it('is what "guard-off" does, before anything a user answers', () => {
    const on = cut("backend.on('folder_start.changed'", '\n})\n')
    expect(on).toContain("if (state === 'guard-off') {\n    startInTurn([...acp.guardOff(), ...heldStarts.guardOff()])\n    return")
  })
})
