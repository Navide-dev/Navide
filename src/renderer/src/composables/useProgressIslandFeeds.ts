import { watch } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { progress, type ProgressJob } from './useProgressIsland'
import type { useBackend } from './useBackend'

// Backend transfers every window hears about, shown in the status bar's
// progress island whatever page is open: skill files syncing as blobs
// (`skills.sync_progress`, also read by SkillsPane) and the voice model
// download (`voice.model.progress`, also read by VoiceSettingsSection).

function record(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : null
}

export function useProgressIslandFeeds(backend: Pick<ReturnType<typeof useBackend>, 'on' | 'status'>): () => void {
  const t = i18n.global.t

  // One job per skill name. The event carries no outcome, so an ended
  // transfer leaves without a summary.
  const skillJobs = new Map<string, ProgressJob>()
  const offSkills = backend.on('skills.sync_progress', (raw) => {
    const event = record(raw)
    if (!event || typeof event.name !== 'string') return
    const transfer = record(event.transfer)
    const done = Number(transfer?.done)
    const total = Number(transfer?.total)
    const direction = transfer?.direction
    if (!transfer || (direction !== 'upload' && direction !== 'download') || !Number.isFinite(done) || !(total > 0)) {
      skillJobs.get(event.name)?.finish()
      skillJobs.delete(event.name)
      return
    }
    let job = skillJobs.get(event.name)
    if (!job) {
      const key = direction === 'upload' ? 'progressIsland.job.skillUpload' : 'progressIsland.job.skillDownload'
      job = progress.start({ label: t(key, { name: event.name }), total, percent: true })
      skillJobs.set(event.name, job)
    }
    job.update({ done, total })
  })

  let voiceJob: ProgressJob | null = null
  const offVoice = backend.on('voice.model.progress', (raw) => {
    const event = record(raw)
    if (!event) return
    const bytes = Number(event.bytes ?? 0)
    const total = Number(event.total ?? 0)
    if (event.done === true) {
      if (!voiceJob) return
      const error = typeof event.error === 'string' ? event.error : ''
      if (error) voiceJob.fail({ summary: t('progressIsland.job.voiceModelFailed'), details: [error] })
      else voiceJob.finish({ summary: t('progressIsland.job.voiceModelDone') })
      voiceJob = null
      return
    }
    voiceJob ??= progress.start({ label: t('progressIsland.job.voiceModel'), percent: true })
    voiceJob.update({ done: bytes, total })
  })

  // A lost backend sends no end event: its transfers leave the island.
  const stopWatch = watch(backend.status, (status) => {
    if (status === 'connected') return
    for (const job of skillJobs.values()) job.finish()
    skillJobs.clear()
    voiceJob?.finish()
    voiceJob = null
  })

  return () => {
    offSkills()
    offVoice()
    stopWatch()
  }
}
