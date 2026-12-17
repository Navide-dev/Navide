import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nextTick, ref } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { useProgressIsland } from '../useProgressIsland'
import { useProgressIslandFeeds } from '../useProgressIslandFeeds'

function fakeBackend() {
  const handlers = new Map<string, (payload: unknown) => void>()
  return {
    status: ref('connected'),
    on: (type: string, handler: (payload: unknown) => void) => {
      handlers.set(type, handler)
      return () => handlers.delete(type)
    },
    emit: (type: string, payload: unknown) => handlers.get(type)?.(payload),
  }
}

describe('useProgressIslandFeeds', () => {
  const { jobs, dismiss } = useProgressIsland()
  let saved: typeof i18n.global.locale.value
  let stop: () => void = () => {}
  beforeEach(() => {
    saved = i18n.global.locale.value
    i18n.global.locale.value = 'en-US'
  })
  afterEach(() => {
    stop()
    for (const job of [...jobs.value]) dismiss(job.id)
    i18n.global.locale.value = saved
  })

  it('shows a skill transfer as a percentage and drops it when it ends', () => {
    const backend = fakeBackend()
    stop = useProgressIslandFeeds(backend as never)
    backend.emit('skills.sync_progress', { name: 'deploy', transfer: { direction: 'download', done: 50, total: 200 } })
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0]).toMatchObject({ label: 'Downloading skill deploy', done: 50, total: 200, percent: true })
    backend.emit('skills.sync_progress', { name: 'deploy', transfer: { direction: 'download', done: 150, total: 200 } })
    expect(jobs.value).toHaveLength(1)
    expect(jobs.value[0].done).toBe(150)
    backend.emit('skills.sync_progress', { name: 'deploy', transfer: null })
    expect(jobs.value).toHaveLength(0)
  })

  it('shows the voice model download, then its result', () => {
    const backend = fakeBackend()
    stop = useProgressIslandFeeds(backend as never)
    backend.emit('voice.model.progress', { bytes: 10, total: 100, done: false })
    expect(jobs.value[0]).toMatchObject({ label: 'Downloading the voice model', done: 10, total: 100 })
    backend.emit('voice.model.progress', { bytes: 40, total: 100, done: true, error: 'disk full' })
    expect(jobs.value[0]).toMatchObject({ status: 'failed', summary: 'Voice model download failed', details: ['disk full'] })
  })

  it('takes running transfers off when the backend goes away', async () => {
    const backend = fakeBackend()
    stop = useProgressIslandFeeds(backend as never)
    backend.emit('voice.model.progress', { bytes: 10, total: 100, done: false })
    backend.emit('skills.sync_progress', { name: 'deploy', transfer: { direction: 'upload', done: 1, total: 2 } })
    expect(jobs.value).toHaveLength(2)
    backend.status.value = 'disconnected'
    await nextTick()
    expect(jobs.value).toHaveLength(0)
  })
})
