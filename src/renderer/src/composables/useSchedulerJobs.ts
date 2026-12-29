// Navide's own scheduled jobs for the Tasker tab: the list, the status light
// of each job, and the ▶ / toggle mutations. The backend owns timing and state
// (`scheduler.*` RPC, `scheduler.changed` broadcast); this only mirrors it.
//
// Status light, in priority order:
//   orange  running (state.running_at), or inside the ▶ grace window
//   grey    disabled
//   red     consecutive_errors > 0 — with the "failed ×N | repair" pill
//   grey    last run skipped — with the reason
//   green   last run ok
//   hollow  never run yet (none of the four is true of it)
//
// Ownership: this window acts as the user and may change every job; the
// labels only say which ones an agent created, which of those no agent can
// change any more (creator gone), and when an agent's periodic job expires.
// The exception is a system job (owner.kind 'system', e.g. workspace
// self-evolution): the backend refuses every mutation of it, so its row is
// read-only and points at the workspace that manages it.
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from './useBackend'
import { createTrashToast } from '../lib/schedulerTrashToast'
import {
  formatClock,
  schedulerFailReason,
  shortId,
  type JobOwner,
  type SchedulerJob,
  type SchedulerLimits,
} from '../lib/schedulerJobs'

/** After ▶ the row stays orange for at most this long, so a click never looks
 *  ignored while the backend is still waking the pane (NT-ClawLaunch's rule). */
const GRACE_MS = 60_000
const RPC_TIMEOUT_MS = 15_000

export type Light = 'running' | 'off' | 'err' | 'skip' | 'ok' | 'new'

// One window can hold several instances (App.vue's behind the agent console,
// TaskerPanel's), and the backend leaves the requesting window out of its
// scheduler.changed broadcast: the window refreshes itself. So a list any
// instance fetches goes to every mounted one, and the request number is shared
// so an older list still in flight never overwrites a newer one.
type ListApplier = (jobs: SchedulerJob[], limits: SchedulerLimits | null) => void
const mountedInstances = new Set<ListApplier>()
let listSeq = 0

// The delete toast (lib/schedulerTrashToast.ts) listens once per window, held
// by whichever instances are mounted: App.vue's keeps it up while the window
// is open, and a second instance must not show every deletion twice.
let trashToastUsers = 0
let detachTrashToast: (() => void) | null = null

function holdTrashToast(backend: ReturnType<typeof useBackend>, t: (key: string, params?: Record<string, unknown>) => string): void {
  trashToastUsers += 1
  if (trashToastUsers > 1) return
  const toaster = createTrashToast({
    notify: useNotify(),
    t,
    restore: async (id) => {
      const resp = await backend.send<{ ok: boolean }>('scheduler.trash.restore', { id }, RPC_TIMEOUT_MS)
      return resp.ok && resp.payload?.ok !== false
    },
  })
  const off = backend.on('scheduler.trashed', (p) => {
    const job = p as { id?: unknown; name?: unknown } | null
    if (typeof job?.id === 'string') toaster.push({ id: job.id, name: String(job.name ?? '') })
  })
  detachTrashToast = () => {
    off()
    toaster.dispose()
  }
}

function releaseTrashToast(): void {
  trashToastUsers -= 1
  if (trashToastUsers > 0) return
  detachTrashToast?.()
  detachTrashToast = null
}

export function useSchedulerJobs(backend: ReturnType<typeof useBackend>) {
  const { t, te } = useI18n()

  const jobs = ref<SchedulerJob[]>([])
  /** From the last scheduler.list; runs today is not in the change broadcast. */
  const limits = ref<SchedulerLimits | null>(null)
  const listError = ref('')
  const opError = ref('')
  /** Job id → when ▶ was pressed; cleared by a timer at GRACE_MS. */
  const grace = ref<Record<string, number>>({})
  const graceTimers = new Map<string, ReturnType<typeof setTimeout>>()
  const pendingId = ref<string | null>(null)
  const now = ref(Date.now())
  let tick: ReturnType<typeof setInterval> | null = null

  /** The ▶ grace window ends early once the backend reports a finished run
   *  that started after the press. */
  function inGrace(job: SchedulerJob): boolean {
    const since = grace.value[job.id]
    if (since === undefined) return false
    const st = job.state
    return !(st && !st.running_at && typeof st.last_run_at === 'number' && st.last_run_at >= since)
  }

  function light(job: SchedulerJob): Light {
    const st = job.state ?? {}
    if (st.running_at || inGrace(job)) return 'running'
    // A gone target is red even once the backend disabled the job for it:
    // it needs the user to rebind it, not just to switch it back on.
    if (targetGone(job)) return 'err'
    if (!job.enabled) return 'off'
    if ((st.consecutive_errors ?? 0) > 0) return 'err'
    if (st.last_status === 'skipped') return 'skip'
    if (st.last_status === 'ok') return 'ok'
    return 'new'
  }

  function targetGone(job: SchedulerJob): boolean {
    if (job.state?.disabled_reason === 'target_gone') return true
    return job.state?.last_status === 'skipped' && job.state.last_skip_reason === 'target_gone'
  }

  /** Rebound onto its rebuilt pane but still stopped: it waits for someone to switch it on. */
  function rebound(job: SchedulerJob): boolean {
    return !job.enabled && !!job.state?.rebound_needs_enable && !targetGone(job)
  }

  /** Why the last run failed, in the UI language when its code is known. */
  function failReason(job: SchedulerJob): string {
    return schedulerFailReason(t, te, job.state?.last_error_code, job.state?.last_error ?? '', job.state?.last_error_about)
  }

  function skipLabel(job: SchedulerJob): string {
    const reason = job.state?.last_skip_reason
    return reason ? t(`scheduler.skip.${reason}`) : t('scheduler.skip.unknown')
  }

  function targetLabel(job: SchedulerJob): string {
    if (isSystem(job)) return t('scheduler.system.managed-by')
    const a = job.action
    if (a.kind === 'pipeline_start') return t('scheduler.pipeline-target', { name: a.pipeline_name || a.pipeline_id || '' })
    const name = a.pane_name || shortId(a.pane_id)
    return a.pane_id
      ? t('scheduler.target-with-id', { name, id: shortId(a.pane_id) })
      : t('scheduler.target', { name })
  }

  function isAgent(owner: JobOwner | null | undefined): boolean {
    return !!owner && owner.kind !== 'user' && owner.kind !== 'system'
  }

  /** Owned by the app: no enable/disable, remove, edit, run-now, adopt, keep. */
  function isSystem(job: SchedulerJob): boolean {
    return job.owner?.kind === 'system'
  }

  /** The workspace whose panel manages a system job. */
  function systemWorkspace(job: SchedulerJob): string {
    return job.owner?.workspace || job.action.workspace || ''
  }

  /** A system job's name in the UI language. The stored name is a fixed English
   *  string (older jobs included), so it is rebuilt from the owning feature. */
  function displayName(job: SchedulerJob): string {
    const key = !isSystem(job) ? null
      : job.owner?.feature === 'shipped-log' ? 'scheduler.system.name-shipped-log'
        : job.owner?.feature === 'evolve' ? 'scheduler.system.name'
          : null
    if (!key) return job.name
    const ws = systemWorkspace(job)
    return t(key, { workspace: ws.split(/[\\/]/).filter(Boolean).pop() || ws })
  }

  function whoLabel(owner: JobOwner): string {
    return owner.kind === 'pane' ? owner.pane_name || shortId(owner.pane_id) : t('scheduler.owner.external')
  }

  /** '' for the user's own job. */
  function ownerLabel(job: SchedulerJob): string {
    if (!isAgent(job.owner)) return ''
    const owner = job.owner as JobOwner
    return owner.kind === 'pane' ? t('scheduler.owner.agent', { name: whoLabel(owner) }) : whoLabel(owner)
  }

  /** Who created the job, for a job that starts a pipeline even when it is
   *  the user's own (it spends quota unattended); ownerLabel otherwise. */
  function creatorLabel(job: SchedulerJob): string {
    if (job.action.kind !== 'pipeline_start') return ownerLabel(job)
    return ownerLabel(job) || t('scheduler.owner.user')
  }

  function ownerTitle(job: SchedulerJob): string {
    return isAgent(job.owner) ? t('scheduler.owner.agent-title', { name: whoLabel(job.owner as JobOwner) }) : ''
  }

  /** '' unless an agent last changed it. */
  function updatedByLabel(job: SchedulerJob): string {
    return isAgent(job.updated_by) ? t('scheduler.owner.updated-by', { name: whoLabel(job.updated_by as JobOwner) }) : ''
  }

  /** '' unless the job has an end (schedule.until). */
  function untilLabel(job: SchedulerJob): string {
    const until = job.schedule.kind === 'once' ? undefined : job.schedule.until_ms
    if (typeof until !== 'number') return ''
    return t('scheduler.until', { time: new Date(until).toLocaleString() })
  }

  const agentEnabled = computed(() => jobs.value.filter((j) => j.enabled && isAgent(j.owner)).length)

  /** One-line notices for the panel: an agent that created many jobs in a short time. */
  const limitNotices = computed(() =>
    (limits.value?.agent_create_bursts ?? []).map((burst) => ({
      key: `burst-${burst.owner.pane_id ?? burst.owner.kind}-${burst.at}`,
      text: t('scheduler.limit.create-burst', {
        name: whoLabel(burst.owner),
        n: burst.count,
        time: formatClock(burst.at),
      }),
    })),
  )

  /** '' until any agent job exists. */
  const limitMeter = computed(() => {
    const lim = limits.value
    if (!lim || !jobs.value.some((j) => isAgent(j.owner))) return ''
    return t('scheduler.limit.meter', { n: agentEnabled.value })
  })

  /** Only what the timeline's time column cannot say: a backoff hold. */
  function backoffLabel(job: SchedulerJob): string {
    const until = job.state?.backoff_until
    if (!job.enabled || typeof until !== 'number' || until <= now.value) return ''
    return t('scheduler.when-backoff', { time: formatClock(until) })
  }

  const applyList: ListApplier = (list, lim) => {
    jobs.value = list
    limits.value = lim
    listError.value = ''
  }

  async function refresh(): Promise<void> {
    if (backend.status.value !== 'connected') return
    const seq = ++listSeq
    try {
      const resp = await backend.send<{
        ok: boolean
        jobs?: SchedulerJob[]
        limits?: SchedulerLimits
        error?: string
      }>(
        'scheduler.list',
        {},
        RPC_TIMEOUT_MS
      )
      if (seq !== listSeq) return
      if (resp.ok && resp.payload && resp.payload.ok !== false) {
        const list = resp.payload.jobs ?? []
        const lim = resp.payload.limits ?? null
        applyList(list, lim)
        for (const apply of mountedInstances) if (apply !== applyList) apply(list, lim)
      } else listError.value = resp.error?.message ?? resp.payload?.error ?? 'scheduler.list failed'
    } catch (err) {
      if (seq !== listSeq) return
      listError.value = String((err as Error).message ?? err)
    }
  }

  /** Send a mutation; `ok: false` at either level lands in `opError`. */
  async function mutate(type: string, payload: Record<string, unknown>): Promise<boolean> {
    opError.value = ''
    try {
      const resp = await backend.send<{ ok: boolean; error?: string; error_code?: string }>(type, payload, RPC_TIMEOUT_MS)
      if (!resp.ok) {
        opError.value = schedulerFailReason(t, te, resp.error?.code, resp.error?.message ?? `${type} failed`)
        return false
      }
      if (resp.payload && resp.payload.ok === false) {
        opError.value = schedulerFailReason(t, te, resp.payload.error_code, resp.payload.error ?? `${type} failed`)
        return false
      }
      return true
    } catch (err) {
      opError.value = String((err as Error).message ?? err)
      return false
    }
  }

  function endGrace(id: string): void {
    const timer = graceTimers.get(id)
    if (timer !== undefined) clearTimeout(timer)
    graceTimers.delete(id)
    if (id in grace.value) {
      const next = { ...grace.value }
      delete next[id]
      grace.value = next
    }
  }

  /** ▶ and "repair" are the same call: run_now also clears the backend's
   *  backoff, and the error count resets on the next successful run. */
  async function runNow(job: SchedulerJob): Promise<void> {
    if (pendingId.value) return
    pendingId.value = job.id
    endGrace(job.id)
    grace.value = { ...grace.value, [job.id]: Date.now() }
    graceTimers.set(job.id, setTimeout(() => endGrace(job.id), GRACE_MS))
    try {
      if (!(await mutate('scheduler.run_now', { id: job.id }))) endGrace(job.id)
    } finally {
      pendingId.value = null
    }
  }

  async function toggleEnabled(job: SchedulerJob): Promise<void> {
    if (pendingId.value) return
    pendingId.value = job.id
    try {
      // The broadcast excludes the sender, so this window re-reads on its own.
      if (await mutate('scheduler.set_enabled', { id: job.id, enabled: !job.enabled })) await refresh()
    } finally {
      pendingId.value = null
    }
  }

  /** "Make it mine": the job becomes the user's. */
  async function claim(job: SchedulerJob, how: 'adopt'): Promise<void> {
    if (pendingId.value) return
    pendingId.value = job.id
    try {
      if (await mutate(`scheduler.${how}`, { id: job.id })) await refresh()
    } finally {
      pendingId.value = null
    }
  }

  let offChanged: (() => void) | null = null

  onMounted(() => {
    mountedInstances.add(applyList)
    holdTrashToast(backend, (key, params) => (params ? t(key, params) : t(key)))
    offChanged = backend.on('scheduler.changed', (p) => {
      const next = (p as { jobs?: SchedulerJob[] } | null)?.jobs
      if (Array.isArray(next)) jobs.value = next
      else void refresh()
    })
    tick = setInterval(() => (now.value = Date.now()), 30_000)
    void refresh()
  })

  watch(
    () => backend.status.value,
    (status, previous) => {
      if (status === 'connected' && previous !== 'connected') void refresh()
    }
  )

  onUnmounted(() => {
    mountedInstances.delete(applyList)
    releaseTrashToast()
    offChanged?.()
    if (tick !== null) clearInterval(tick)
    for (const timer of graceTimers.values()) clearTimeout(timer)
    graceTimers.clear()
  })

  return {
    jobs,
    listError,
    opError,
    pendingId,
    now,
    light,
    targetGone,
    rebound,
    failReason,
    skipLabel,
    targetLabel,
    isSystem,
    systemWorkspace,
    displayName,
    backoffLabel,
    ownerLabel,
    creatorLabel,
    ownerTitle,
    updatedByLabel,
    untilLabel,
    limits,
    limitNotices,
    limitMeter,
    refresh,
    runNow,
    toggleEnabled,
    claim,
  }
}

export type SchedulerJobsApi = ReturnType<typeof useSchedulerJobs>
