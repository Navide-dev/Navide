import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// Module state: each test gets a fresh island.
async function island() {
  vi.resetModules()
  return import('../useProgressIsland')
}

describe('useProgressIsland', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('starts a job with its total and counts it up', async () => {
    const { progress, useProgressIsland } = await island()
    const { jobs } = useProgressIsland()
    const job = progress.start({ label: 'Reopening panes', total: 8 })
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({ label: 'Reopening panes', total: 8, done: 0, status: 'running' })
    job.update({ done: 3 })
    expect(jobs.value[0].done).toBe(3)
  })

  it('keeps a job without a total as unknown (a spinner)', async () => {
    const { progress, useProgressIsland, jobFraction } = await island()
    const { jobs } = useProgressIsland()
    progress.start({ label: 'Installing' })
    progress.start({ label: 'Nothing to count', total: 0 })
    expect(jobs.value.map((job) => job.total)).toEqual([undefined, undefined])
    expect(jobFraction(jobs.value[0])).toBeNull()
  })

  it('shows a finished job briefly, then drops it', async () => {
    const { progress, useProgressIsland, PROGRESS_FINISH_LINGER_MS } = await island()
    const { jobs } = useProgressIsland()
    const job = progress.start({ label: 'Reopening panes', total: 2 })
    job.finish({ summary: '2/2 panes back' })
    expect(jobs.value[0]).toMatchObject({ status: 'done', summary: '2/2 panes back' })
    vi.advanceTimersByTime(PROGRESS_FINISH_LINGER_MS - 1)
    expect(jobs.value).toHaveLength(1)
    vi.advanceTimersByTime(1)
    expect(jobs.value).toHaveLength(0)
  })

  it('drops a job finished without a summary at once', async () => {
    const { progress, useProgressIsland } = await island()
    const { jobs } = useProgressIsland()
    progress.start({ label: 'Installing' }).finish()
    expect(jobs.value).toHaveLength(0)
  })

  it('keeps a failed job with its details until it is dismissed', async () => {
    const { progress, useProgressIsland } = await island()
    const { jobs, dismiss } = useProgressIsland()
    const job = progress.start({ label: 'Reopening panes', total: 3 })
    job.fail({ summary: '1/3 panes back', details: ['a: needs opening by hand', 'b: could not reopen'] })
    vi.advanceTimersByTime(60_000)
    expect(jobs.value[0]).toMatchObject({ status: 'failed', summary: '1/3 panes back', details: ['a: needs opening by hand', 'b: could not reopen'] })
    dismiss(job.id)
    expect(jobs.value).toHaveLength(0)
  })

  it('ignores updates and a second ending once a job has ended, and never dismisses a running one', async () => {
    const { progress, useProgressIsland } = await island()
    const { jobs, dismiss } = useProgressIsland()
    const running = progress.start({ label: 'Running', total: 4 })
    dismiss(running.id)
    expect(jobs.value).toHaveLength(1)
    running.fail({ summary: 'failed' })
    running.update({ done: 4 })
    running.finish({ summary: 'done' })
    expect(jobs.value[0]).toMatchObject({ status: 'failed', done: 0, summary: 'failed' })
  })

  it('tracks several jobs at once', async () => {
    const { progress, useProgressIsland } = await island()
    const { jobs } = useProgressIsland()
    const a = progress.start({ label: 'A', total: 2 })
    progress.start({ label: 'B' })
    progress.start({ label: 'C', total: 100, percent: true })
    expect(jobs.value.map((job) => job.label)).toEqual(['A', 'B', 'C'])
    expect(jobs.value[2].percent).toBe(true)
    a.finish()
    expect(jobs.value.map((job) => job.label)).toEqual(['B', 'C'])
  })

  it('keeps a sticky finished job until it is dismissed', async () => {
    const { progress, useProgressIsland, PROGRESS_FINISH_LINGER_MS } = await island()
    const { jobs, dismiss } = useProgressIsland()
    const job = progress.start({ label: 'Run' })
    job.finish({ summary: 'completed', sticky: true })
    vi.advanceTimersByTime(PROGRESS_FINISH_LINGER_MS * 10)
    expect(jobs.value[0]).toMatchObject({ status: 'done', summary: 'completed', sticky: true })
    dismiss(job.id)
    expect(jobs.value).toHaveLength(0)
  })

  it('keeps a job’s action, and starts one without it when none is given', async () => {
    const { progress, useProgressIsland } = await island()
    const { jobs } = useProgressIsland()
    const run = vi.fn()
    progress.start({ label: 'Downloading update', total: 100, percent: true, action: { label: 'View', run } })
    progress.start({ label: 'B' })
    expect(jobs.value[0].action?.label).toBe('View')
    jobs.value[0].action?.run()
    expect(run).toHaveBeenCalledTimes(1)
    expect(jobs.value[1]).not.toHaveProperty('action')
  })
})
