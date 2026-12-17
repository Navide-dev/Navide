import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, reactive, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { PROGRESS_FINISH_LINGER_MS, useProgressIsland } from '../useProgressIsland'
import { useStatusBarIslandJobs } from '../useStatusBarIslandJobs'

type PipelineState = 'idle' | 'running' | 'completed' | 'aborted'

function setup() {
  const update = ref<{ status: string; percent?: number | null; availableVersion?: string | null }>({ status: 'idle' })
  const backfill = reactive({ active: false, count: 0 })
  const pipeline = reactive({ state: 'idle' as PipelineState, stageIndex: -1, totalStages: 0, gateLabel: null as string | null })
  const openUpdates = vi.fn()
  const stop = useStatusBarIslandJobs({
    update: () => update.value,
    openUpdates,
    backfill: () => backfill,
    pipeline: () => ({ ...pipeline }),
  })
  return { update, backfill, pipeline, openUpdates, stop }
}

describe('useStatusBarIslandJobs', () => {
  const { jobs, dismiss } = useProgressIsland()
  let saved: typeof i18n.global.locale.value
  let stop: () => void = () => {}
  beforeEach(() => {
    saved = i18n.global.locale.value
    i18n.global.locale.value = 'en-US'
    vi.useFakeTimers()
  })
  afterEach(() => {
    stop()
    vi.runAllTimers()
    for (const job of [...jobs.value]) dismiss(job.id)
    i18n.global.locale.value = saved
    vi.useRealTimers()
  })

  it('shows the update download as a percentage with a View action, and drops it when the download ends', async () => {
    const s = setup()
    stop = s.stop
    s.update.value = { status: 'downloading', percent: 42, availableVersion: '0.2.58' }
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({ label: 'Downloading v0.2.58', total: 100, done: 42, percent: true, status: 'running' })
    expect(jobs.value[0].action?.label).toBe('View')
    jobs.value[0].action?.run()
    expect(s.openUpdates).toHaveBeenCalledTimes(1)
    s.update.value = { status: 'downloading', percent: 80, availableVersion: '0.2.58' }
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0].done).toBe(80)
    // downloaded / error keep their own status bar item.
    s.update.value = { status: 'downloaded', percent: 100, availableVersion: '0.2.58' }
    await nextTick()
    expect(jobs.value).toHaveLength(0)
  })

  it('names the download without a version when none is known', async () => {
    const s = setup()
    stop = s.stop
    s.update.value = { status: 'downloading', percent: null, availableVersion: null }
    await nextTick()
    expect(jobs.value[0]).toMatchObject({ label: 'Downloading update', done: 0 })
  })

  it('shows the backfill as a spinner counting its files, gone when it stops', async () => {
    const s = setup()
    stop = s.stop
    s.backfill.active = true
    s.backfill.count = 1
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({
      label: 'tidying token history… 1 file',
      total: undefined,
      status: 'running',
      hint: 'Backfilling historical token usage in the background',
    })
    s.backfill.count = 12
    await nextTick()
    expect(jobs.value[0].label).toBe('tidying token history… 12 files')
    s.backfill.active = false
    await nextTick()
    expect(jobs.value).toHaveLength(0)
  })

  it('follows a pipeline run stage by stage, shows a waiting gate, and keeps completed until the run is reset', async () => {
    const s = setup()
    stop = s.stop
    Object.assign(s.pipeline, { state: 'running', stageIndex: 0, totalStages: 3 })
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({ label: 'Stage 1 / 3', total: undefined, status: 'running' })
    s.pipeline.gateLabel = 'Review'
    await nextTick()
    expect(jobs.value[0].label).toBe('Waiting for your approval at Review')
    Object.assign(s.pipeline, { stageIndex: 1, gateLabel: null })
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0].label).toBe('Stage 2 / 3')
    s.pipeline.state = 'completed'
    await nextTick()
    expect(jobs.value[0]).toMatchObject({ status: 'done', summary: 'completed', sticky: true })
    vi.advanceTimersByTime(PROGRESS_FINISH_LINGER_MS * 10)
    expect(jobs.value).toHaveLength(1)
    // Still completed: nothing new is listed.
    s.pipeline.stageIndex = 2
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    // Reset or the workspace closed: it goes.
    s.pipeline.state = 'idle'
    await nextTick()
    expect(jobs.value).toHaveLength(0)
  })

  it('drops a kept completed run when a new run starts', async () => {
    const s = setup()
    stop = s.stop
    Object.assign(s.pipeline, { state: 'running', stageIndex: 0, totalStages: 2 })
    await nextTick()
    s.pipeline.state = 'completed'
    await nextTick()
    Object.assign(s.pipeline, { state: 'running', stageIndex: 0 })
    await nextTick()
    expect(jobs.value.map((job) => job.status)).toEqual(['running'])
  })

  it('shows ? for the stage total until the stages load', async () => {
    const s = setup()
    stop = s.stop
    Object.assign(s.pipeline, { state: 'running', stageIndex: 0, totalStages: 0 })
    await nextTick()
    expect(jobs.value[0].label).toBe('Stage 1 / ?')
  })

  it('keeps an aborted run as failed until the run resumes, is reset, or is dismissed', async () => {
    const s = setup()
    stop = s.stop
    Object.assign(s.pipeline, { state: 'running', stageIndex: 1, totalStages: 3 })
    await nextTick()
    s.pipeline.state = 'aborted'
    await nextTick()
    vi.advanceTimersByTime(60_000)
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({ status: 'failed', summary: 'aborted' })
    // Still aborted: nothing new is listed.
    s.pipeline.stageIndex = 2
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    // Resumed: the failure goes, the run is followed again.
    s.pipeline.state = 'running'
    await nextTick()
    expect(jobs.value.map((job) => job.status)).toEqual(['running'])
    s.pipeline.state = 'aborted'
    await nextTick()
    // Reset or the workspace closed: the failure goes too.
    s.pipeline.state = 'idle'
    await nextTick()
    expect(jobs.value).toHaveLength(0)
  })

  it('shows a run that is already ended when the window starts', async () => {
    const s = setup()
    stop = s.stop
    s.pipeline.state = 'aborted'
    await nextTick()
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({ status: 'failed', summary: 'aborted' })
  })

  it('stops following once stopped', async () => {
    const s = setup()
    s.stop()
    s.backfill.active = true
    await nextTick()
    expect(jobs.value).toHaveLength(0)
  })
})
