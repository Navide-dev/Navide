import { watch } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import { progress, useProgressIsland, type ProgressJob } from './useProgressIsland'

// Three readings App.vue's status bar used to show as items of their own, now
// reported to the progress island: the app update download, the token-history
// backfill and the window's pipeline run.

export interface StatusBarIslandSources {
  update: () => { status: string; percent?: number | null; availableVersion?: string | null }
  /** Opens Settings on its Updates page (what the old update item did while downloading). */
  openUpdates: () => void
  backfill: () => { active: boolean; count: number }
  pipeline: () => {
    state: 'idle' | 'running' | 'completed' | 'aborted'
    stageIndex: number
    /** 0 while the stage list is not loaded yet. */
    totalStages: number
    /** The gate the run is waiting on, if any. */
    gateLabel: string | null
  }
}

export function useStatusBarIslandJobs(sources: StatusBarIslandSources): () => void {
  const t = i18n.global.t
  const { dismiss } = useProgressIsland()

  // Only the download moves here; available / downloaded / error keep their
  // status bar item, so the job ends quietly whatever comes next.
  let updateJob: ProgressJob | null = null
  const stopUpdate = watch(
    () => {
      const state = sources.update()
      return [state.status, state.percent ?? 0, state.availableVersion ?? ''] as const
    },
    ([status, percent, version]) => {
      if (status !== 'downloading') {
        updateJob?.finish()
        updateJob = null
        return
      }
      updateJob ??= progress.start({
        label: version ? t('progressIsland.job.appUpdateVersion', { version }) : t('progressIsland.job.appUpdate'),
        total: 100,
        percent: true,
        action: { label: t('progressIsland.view'), run: sources.openUpdates },
      })
      updateJob.update({ done: percent })
    },
    { immediate: true },
  )

  let backfillJob: ProgressJob | null = null
  const stopBackfill = watch(
    () => {
      const state = sources.backfill()
      return [state.active, state.count] as const
    },
    ([active, count]) => {
      if (!active) {
        backfillJob?.finish()
        backfillJob = null
        return
      }
      const label = t('backfill.tidying', { count })
      backfillJob ??= progress.start({ label, hint: t('backfill.title') })
      backfillJob.update({ label })
    },
    { immediate: true },
  )

  // An ended run (completed or aborted) stays until dismissed or until the
  // run is reset, restarted, resumed or its workspace closed.
  let pipelineJob: ProgressJob | null = null
  let pipelineEndedId: number | null = null
  const clearEnded = (): void => {
    if (pipelineEndedId !== null) dismiss(pipelineEndedId)
    pipelineEndedId = null
  }
  const stopPipeline = watch(
    () => {
      const run = sources.pipeline()
      return [run.state, run.stageIndex, run.totalStages, run.gateLabel] as const
    },
    ([state, stageIndex, totalStages, gateLabel], previous) => {
      // An ended run shows once, whatever else changes while it stays ended.
      if (state === previous?.[0] && (state === 'completed' || state === 'aborted')) return
      if (state === 'running') {
        clearEnded()
        const label = gateLabel
          ? t('pipelineEditor.run.gate', { name: gateLabel })
          : t('label.pipeline-pill-stage', { current: stageIndex + 1, total: totalStages || '?' })
        pipelineJob ??= progress.start({ label })
        pipelineJob.update({ label })
        return
      }
      if (state === 'completed') {
        clearEnded()
        const job = pipelineJob ?? progress.start({ label: '' })
        job.finish({ summary: t('label.pipeline-pill-completed'), sticky: true })
        pipelineEndedId = job.id
        pipelineJob = null
        return
      }
      if (state === 'aborted') {
        clearEnded()
        const job = pipelineJob ?? progress.start({ label: '' })
        job.fail({ summary: t('label.pipeline-pill-aborted') })
        pipelineEndedId = job.id
        pipelineJob = null
        return
      }
      pipelineJob?.finish()
      pipelineJob = null
      clearEnded()
    },
    { immediate: true },
  )

  return () => {
    stopUpdate()
    stopBackfill()
    stopPipeline()
    for (const job of [updateJob, backfillJob, pipelineJob]) job?.finish()
    clearEnded()
  }
}
