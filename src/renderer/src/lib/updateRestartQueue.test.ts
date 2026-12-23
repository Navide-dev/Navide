import { describe, expect, it } from 'vitest'
import {
  UPDATE_RESTART_PRIORITY,
  createPriorityGate,
  updateRestartConcurrency,
  updateRestartPriority,
} from './updateRestartQueue'

const tick = (): Promise<void> => new Promise((resolve) => setTimeout(resolve, 0))

describe('updateRestartConcurrency', () => {
  it('starts one CLI per four cores, never more than the resume setting', () => {
    // 12-16: 64 panes resumed within a minute on a 10-core Mac, load 7 → 26.
    expect(updateRestartConcurrency(10, 3)).toBe(2)
    expect(updateRestartConcurrency(16, 3)).toBe(3)
    expect(updateRestartConcurrency(32, 6)).toBe(6)
    expect(updateRestartConcurrency(4, 3)).toBe(1)
  })

  it('still starts one at a time when the core count is unknown or small', () => {
    expect(updateRestartConcurrency(0, 3)).toBe(1)
    expect(updateRestartConcurrency(Number.NaN, 3)).toBe(1)
    expect(updateRestartConcurrency(2, 3)).toBe(1)
    expect(updateRestartConcurrency(16, 1)).toBe(1)
  })
})

describe('updateRestartPriority', () => {
  it('puts the panes that were working first, then the workspace on screen', () => {
    expect(updateRestartPriority(true, false)).toBe(UPDATE_RESTART_PRIORITY.interrupted)
    expect(updateRestartPriority(true, true)).toBe(UPDATE_RESTART_PRIORITY.interrupted)
    expect(updateRestartPriority(false, true)).toBe(UPDATE_RESTART_PRIORITY.onScreen)
    expect(updateRestartPriority(false, false)).toBe(UPDATE_RESTART_PRIORITY.offScreen)
    expect(UPDATE_RESTART_PRIORITY.interrupted).toBeLessThan(UPDATE_RESTART_PRIORITY.onScreen)
    expect(UPDATE_RESTART_PRIORITY.onScreen).toBeLessThan(UPDATE_RESTART_PRIORITY.offScreen)
  })
})

describe('createPriorityGate', () => {
  it('never lets more than the limit hold a slot at once', async () => {
    const gate = createPriorityGate(() => 2)
    let active = 0
    let peak = 0
    const releases: Array<() => void> = []
    const jobs = Array.from({ length: 10 }, () => gate.acquire(UPDATE_RESTART_PRIORITY.offScreen).then((release) => {
      active += 1
      peak = Math.max(peak, active)
      releases.push(() => { active -= 1; release() })
    }))
    for (let i = 0; i < 10; i++) {
      await tick()
      releases.shift()?.()
    }
    await Promise.all(jobs)
    while (releases.length) releases.shift()?.()
    expect(peak).toBe(2)
  })

  it('hands a freed slot to a waiting interrupted pane before idle ones that queued earlier', async () => {
    const gate = createPriorityGate(() => 1)
    const order: string[] = []
    const first = await gate.acquire(UPDATE_RESTART_PRIORITY.onScreen)
    const take = (name: string, priority: number): Promise<void> =>
      gate.acquire(priority).then((release) => { order.push(name); release() })
    const done = Promise.all([
      take('idle-held', UPDATE_RESTART_PRIORITY.offScreen),
      take('idle-on-screen', UPDATE_RESTART_PRIORITY.onScreen),
      take('working-held', UPDATE_RESTART_PRIORITY.interrupted),
      take('idle-on-screen-2', UPDATE_RESTART_PRIORITY.onScreen),
    ])
    first()
    await done
    expect(order).toEqual(['working-held', 'idle-on-screen', 'idle-on-screen-2', 'idle-held'])
  })

  it('releases once however often a release is called', async () => {
    const gate = createPriorityGate(() => 1)
    const release = await gate.acquire(0)
    release()
    release()
    const a = await gate.acquire(0)
    let second = false
    void gate.acquire(0).then(() => { second = true })
    await tick()
    expect(second).toBe(false)
    a()
    await tick()
    expect(second).toBe(true)
  })
})
