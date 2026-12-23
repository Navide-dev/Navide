import { describe, expect, it, vi } from 'vitest'
import { backgroundTaskSeeds, createBackgroundTaskSeeder } from '../backgroundTaskSeeds'

// A window reload rebuilds each pane under a new id, and the background tasks
// that kept its badge RUNNING lived in the old terminal's memory. The backend
// hands them back with the register answer; these put them into the terminal,
// whichever of the two shows up first.

describe('backgroundTaskSeeds', () => {
  it('turns ages into start times', () => {
    expect(backgroundTaskSeeds([{ id: 'b1', age_ms: 5_000 }], 100_000)).toEqual([{ id: 'b1', at: 95_000 }])
  })

  it('drops entries that are not tasks', () => {
    expect(backgroundTaskSeeds(undefined, 1)).toEqual([])
    expect(backgroundTaskSeeds([{ id: '', age_ms: 1 }, { id: 'b', age_ms: -1 }], 1)).toEqual([])
  })
})

describe('createBackgroundTaskSeeder', () => {
  const seeds = [{ id: 'bsleep1', at: 1_000 }]

  it('seeds a terminal that is already there', () => {
    const note = vi.fn()
    const seeder = createBackgroundTaskSeeder()
    seeder.offer('p', seeds, { noteBackgroundTasks: note })
    expect(note).toHaveBeenCalledWith('start', ['bsleep1'], 1_000)
  })

  it('holds the tasks when the register answer comes before the terminal', () => {
    const note = vi.fn()
    const seeder = createBackgroundTaskSeeder()
    seeder.offer('p', seeds, null)
    expect(note).not.toHaveBeenCalled()
    seeder.attach('p', { noteBackgroundTasks: note })
    expect(note).toHaveBeenCalledWith('start', ['bsleep1'], 1_000)
    // Once only: a later re-render of the same pane seeds nothing.
    seeder.attach('p', { noteBackgroundTasks: note })
    expect(note).toHaveBeenCalledTimes(1)
  })

  it('drops what a closed pane was holding', () => {
    const note = vi.fn()
    const seeder = createBackgroundTaskSeeder()
    seeder.offer('p', seeds, null)
    seeder.forget('p')
    seeder.attach('p', { noteBackgroundTasks: note })
    expect(note).not.toHaveBeenCalled()
  })
})
