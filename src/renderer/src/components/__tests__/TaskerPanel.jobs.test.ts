// @vitest-environment happy-dom
// Navide's own jobs in the Tasker tab (SchedulerJobRow + useSchedulerJobs) and
// JobEditorModal — the four status lights, the failed ×N | repair pill, the ▶
// grace window, the target_gone row, same-named panes told apart by id, editor
// validation, and where a job lands among the timeline (and its fixed-interval
// tail) / other / disabled groups next to the crontab rows.
// The backend is a prop, so every assertion is on the real wire payloads.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref, type Component } from 'vue'
import { i18n } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../../composables/useBackend'
import { formatClock, type SchedulerJob } from '../../lib/schedulerJobs'

const t = (key: string, params?: Record<string, unknown>): string =>
  params ? i18n.global.t(key, params) : i18n.global.t(key)

const WS = '/Users/t/proj'
const PANE_A = 'aaaaaaaa-1111-4111-8111-111111111111'
const PANE_B = 'bbbbbbbb-2222-4222-8222-222222222222'

const wire = {
  calls: [] as { type: string; payload: Record<string, unknown> }[],
  jobs: [] as SchedulerJob[],
  roster: [] as Record<string, unknown>[],
  overrides: new Map<string, unknown>(),
  envelopeErrors: new Map<string, string>(),
  listeners: new Map<string, Set<(p: unknown) => void>>(),
}

function job(id: string, over: Partial<SchedulerJob> = {}): SchedulerJob {
  return {
    id,
    name: `job-${id}`,
    enabled: true,
    schedule: { kind: 'daily', at: '09:00', tz: 'UTC' },
    action: { kind: 'message', workspace: WS, pane_id: PANE_A, pane_name: '週報', text: 'hi' },
    policy: { catch_up: 'once', max_runs_per_day: 24 },
    state: { next_run_at: 1_900_000_000_000, consecutive_errors: 0, last_status: null },
    ...over,
  }
}

function fakeBackend(): ReturnType<typeof useBackend> {
  return {
    status: ref('connected'),
    send: vi.fn(async (type: string, payload: Record<string, unknown> = {}) => {
      wire.calls.push({ type, payload })
      const envelopeError = wire.envelopeErrors.get(type)
      if (envelopeError !== undefined) {
        return { id: 'r', type, ok: false, payload: null, error: { message: envelopeError }, timestamp: '' }
      }
      const override = wire.overrides.get(type)
      let body: unknown = { ok: true }
      if (override !== undefined) body = override
      else if (type === 'scheduler.list') body = { ok: true, jobs: wire.jobs, now: Date.now() }
      else if (type === 'agent_msg.list') body = { panes: wire.roster }
      else if (type === 'pipelines.list') body = { pipelines: [{ id: 'pl-1', name: 'Nightly' }], active_pipeline_id: 'pl-1', path: '' }
      else if (type === 'scheduler.upsert')
        body = { ok: true, job: { ...(payload.job as object), id: 'new-id', state: {} } }
      else if (type === 'scheduler.run_now') body = { ok: true, enqueued: true }
      else if (type === 'executions.list')
        body = {
          platform: 'darwin',
          scanned_at: 1_770_000_000,
          crontab: {
            supported: true,
            error: null,
            entries: [
              {
                id: 'c1',
                name: 'backup-photos',
                schedule: '30 2 * * *',
                schedule_kind: 'standard',
                command: '~/bin/backup.sh',
                raw: '30 2 * * * ~/bin/backup.sh',
                enabled: true,
              },
            ],
          },
          launch_agents: { supported: true, error: null, agents: [] },
        }
      return { id: 'r', type, ok: true, payload: body, error: null, timestamp: '' }
    }),
    on: (type: string, cb: (p: unknown) => void) => {
      let set = wire.listeners.get(type)
      if (!set) {
        set = new Set()
        wire.listeners.set(type, set)
      }
      set.add(cb)
      return () => set!.delete(cb)
    },
  } as unknown as ReturnType<typeof useBackend>
}

function emit(type: string, payload: unknown): void {
  for (const cb of wire.listeners.get(type) ?? []) cb(payload)
}

const mountOpts = (backend: ReturnType<typeof useBackend>) => ({
  props: { backend },
  global: { plugins: [i18n], stubs: { teleport: true } },
})

/** Freshly imported per test: TaskerPanel caches its last scan at module scope. */
let TaskerPanel: Component

/** Mounts the panel with every group expanded, so each job row is reachable
 *  whichever group its fixture lands in (most fixtures carry no next_run_at). */
async function mountSection(): Promise<VueWrapper> {
  const wrapper = mount(TaskerPanel, mountOpts(fakeBackend()))
  await flushPromises()
  for (const btn of wrapper.findAll('.tk-group')) {
    if (btn.attributes('aria-expanded') !== 'true') await btn.trigger('click')
  }
  return wrapper
}

async function openGroup(wrapper: VueWrapper, id: string): Promise<void> {
  const btn = wrapper.get(`[data-section="${id}"] .tk-group`)
  if (btn.attributes('aria-expanded') !== 'true') await btn.trigger('click')
}

function groupOf(wrapper: VueWrapper, id: string): string | null | undefined {
  return row(wrapper, id).element.closest('[data-section]')?.getAttribute('data-section')
}

function row(wrapper: VueWrapper, id: string) {
  return wrapper.get(`[data-job-id="${id}"]`)
}
function lightOf(wrapper: VueWrapper, id: string): string | undefined {
  return row(wrapper, id).attributes('data-light')
}
/** Re-queried on every use: a wrapper held across re-renders goes stale. */
function editorOf(wrapper: VueWrapper) {
  return wrapper.get('[data-test="job-editor"]')
}
function callsOf(type: string) {
  return wire.calls.filter((c) => c.type === type)
}
/** Settles the awaited send() chain without touching (possibly fake) timers. */
async function settle(): Promise<void> {
  for (let i = 0; i < 10; i++) await Promise.resolve()
  await nextTick()
}

describe('TaskerPanel — Navide jobs', () => {
  let wrapper: VueWrapper | undefined

  beforeEach(async () => {
    localStorage.clear()
    vi.resetModules()
    TaskerPanel = ((await import('../TaskerPanel.vue')) as { default: Component }).default
    wire.calls.length = 0
    wire.jobs = []
    wire.roster = []
    wire.overrides.clear()
    wire.envelopeErrors.clear()
    wire.listeners.clear()
  }, 30_000)

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.useRealTimers()
  })

  it('maps job state to the four lights', async () => {
    wire.jobs = [
      job('ok', { state: { last_status: 'ok', consecutive_errors: 0 } }),
      job('run', { state: { running_at: 1, last_status: 'ok', consecutive_errors: 0 } }),
      job('err', { state: { last_status: 'error', consecutive_errors: 2 } }),
      job('skip', { state: { last_status: 'skipped', last_skip_reason: 'no_window', consecutive_errors: 0 } }),
      job('off', { enabled: false, state: { last_status: 'ok', consecutive_errors: 0 } }),
    ]
    wrapper = await mountSection()
    await openGroup(wrapper, 'disabled')
    expect(lightOf(wrapper, 'ok')).toBe('ok')
    expect(lightOf(wrapper, 'run')).toBe('running')
    expect(lightOf(wrapper, 'err')).toBe('err')
    expect(lightOf(wrapper, 'skip')).toBe('skip')
    expect(lightOf(wrapper, 'off')).toBe('off')
    // Grey carries its reason; a disabled job sits in the Disabled group.
    expect(row(wrapper, 'skip').get('[data-test="skip-tag"]').text()).toBe(t('scheduler.skip.no_window'))
    expect(groupOf(wrapper, 'off')).toBe('disabled')
  })

  it('shows the failed ×N | repair pill and repair re-runs the job', async () => {
    wire.jobs = [job('err', { state: { last_status: 'error', consecutive_errors: 3, last_error: 'timeout' } })]
    wrapper = await mountSection()
    const pill = row(wrapper, 'err').get('[data-test="fail-pill"]')
    expect(pill.text()).toContain(t('scheduler.failed', { n: 3 }))

    await pill.get('[data-test="repair"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.run_now').map((c) => c.payload)).toEqual([{ id: 'err' }])
    // Inside the grace window the row reads as running, not failed.
    expect(lightOf(wrapper, 'err')).toBe('running')
    expect(row(wrapper, 'err').find('[data-test="fail-pill"]').exists()).toBe(false)
  })

  it('holds orange for at most 60 s after ▶, and drops it when run_now is refused', async () => {
    wire.jobs = [job('ok', { state: { last_status: 'ok', consecutive_errors: 0, last_run_at: 1 } })]
    wrapper = await mountSection()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    vi.setSystemTime(1_800_000_000_000)

    await row(wrapper, 'ok').get('[data-test="run-now"]').trigger('click')
    await settle()
    expect(lightOf(wrapper, 'ok')).toBe('running')

    vi.advanceTimersByTime(59_000)
    await nextTick()
    expect(lightOf(wrapper, 'ok')).toBe('running')

    vi.advanceTimersByTime(1_001)
    await nextTick()
    expect(lightOf(wrapper, 'ok')).toBe('ok')

    // A refused run_now must not leave a fake "running" behind.
    wire.overrides.set('scheduler.run_now', { ok: false, error: 'already running' })
    await row(wrapper, 'ok').get('[data-test="run-now"]').trigger('click')
    await settle()
    expect(lightOf(wrapper, 'ok')).toBe('ok')
    expect(wrapper.get('[data-test="op-error"]').text()).toBe('already running')
  })

  it('ends the grace window early once a run that started after ▶ has finished', async () => {
    wire.jobs = [job('ok', { state: { last_status: 'ok', consecutive_errors: 0, last_run_at: 1 } })]
    wrapper = await mountSection()
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    vi.setSystemTime(1_800_000_000_000)
    await row(wrapper, 'ok').get('[data-test="run-now"]').trigger('click')
    await settle()
    expect(lightOf(wrapper, 'ok')).toBe('running')

    emit('scheduler.changed', {
      jobs: [job('ok', { state: { last_status: 'ok', consecutive_errors: 0, last_run_at: 1_800_000_005_000 } })],
    })
    await nextTick()
    expect(lightOf(wrapper, 'ok')).toBe('ok')
  })

  it('shows a job the backend disabled for a gone target in red, with why and rebind', async () => {
    wire.jobs = [
      job('stopped', {
        enabled: false,
        state: {
          last_status: 'skipped', last_skip_reason: 'target_gone', consecutive_errors: 0,
          consecutive_target_gone: 3, disabled_reason: 'target_gone',
        },
      }),
    ]
    wrapper = await mountSection()
    const r = row(wrapper, 'stopped')
    expect(r.attributes('data-light')).toBe('err')
    expect(r.get('[data-test="target-gone"]').text()).toContain(t('scheduler.gone-disabled', { n: 3 }))
    expect(r.find('[data-test="retarget"]').exists()).toBe(true)
  })

  it('drops the red once a rebuild rebound the job, and asks to switch a stopped one back on', async () => {
    wire.jobs = [
      job('stopped', {
        enabled: false,
        state: {
          last_status: 'skipped', last_skip_reason: null, consecutive_errors: 0,
          consecutive_target_gone: 0, disabled_reason: null, rebound_from: PANE_A,
          rebound_needs_enable: true,
        },
      }),
      // Rebound, switched back on, then stopped by hand: the ask was answered.
      job('stopped-later', {
        enabled: false,
        state: { last_status: 'ok', consecutive_errors: 0, rebound_from: PANE_A, rebound_needs_enable: false },
      }),
      job('running', {
        state: {
          last_status: 'skipped', last_skip_reason: null, consecutive_errors: 0,
          consecutive_target_gone: 0, disabled_reason: null, rebound_from: PANE_A,
        },
      }),
    ]
    wrapper = await mountSection()
    const stopped = row(wrapper, 'stopped')
    expect(stopped.attributes('data-light')).toBe('off')
    expect(stopped.find('[data-test="target-gone"]').exists()).toBe(false)
    expect(stopped.get('[data-test="rebound"]').text()).toContain(t('scheduler.rebound-reenable'))
    expect(row(wrapper, 'stopped-later').find('[data-test="rebound"]').exists()).toBe(false)
    const running = row(wrapper, 'running')
    expect(running.attributes('data-light')).toBe('skip')
    expect(running.find('[data-test="target-gone"]').exists()).toBe(false)
    expect(running.find('[data-test="rebound"]').exists()).toBe(false)
  })

  it('shows a gone target and opens the editor from "retarget"', async () => {
    wire.jobs = [
      job('gone', {
        state: { last_status: 'skipped', last_skip_reason: 'target_gone', consecutive_errors: 0 },
      }),
    ]
    wire.roster = [{ pane_id: PANE_B, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    const r = row(wrapper, 'gone')
    // Red, but not a failure: no failed ×N pill for a skip.
    expect(r.attributes('data-light')).toBe('err')
    expect(r.find('[data-test="fail-pill"]').exists()).toBe(false)
    expect(r.get('[data-test="target-gone"]').text()).toContain(t('scheduler.skip.target_gone'))
    expect(r.get('[data-test="retarget"]').text()).toBe(t('scheduler.retarget'))
    expect(r.find('[data-test="skip-tag"]').exists()).toBe(false)

    await r.get('[data-test="retarget"]').trigger('click')
    await flushPromises()
    expect((editorOf(wrapper).get('[data-field="name"]').element as HTMLInputElement).value).toBe('job-gone')
    // The vanished pane stays selected as its own "gone" option — never
    // silently swapped for the live pane that happens to share its name.
    const select = editorOf(wrapper).get('[data-field="target"]').element as HTMLSelectElement
    expect(select.value).toBe(PANE_A)
    expect(editorOf(wrapper).get('option[data-missing="true"]').text()).toContain('#aaaaaaaa')
  })

  it('tells same-named panes apart by id, in the picker and on the row', async () => {
    wire.roster = [
      { pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' },
      { pane_id: PANE_B, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'codex' },
      { pane_id: 'cccccccc-x', name: 'other', workspace_path: '/elsewhere', workspace_label: 'elsewhere', agent_key: 'claude' },
    ]
    wrapper = await mountSection()
    await wrapper.get('[data-test="add-job"]').trigger('click')
    await flushPromises()

    await editorOf(wrapper).get('[data-field="name"]').setValue('週報整理')
    await editorOf(wrapper).get('[data-field="workspace"]').setValue(WS)
    const labels = editorOf(wrapper).findAll('[data-field="target"] option').map((o) => o.text())
    expect(labels).toContain(t('scheduler.editor.pane-option', { name: '週報', agent: 'claude', id: 'aaaaaaaa' }))
    expect(labels).toContain(t('scheduler.editor.pane-option', { name: '週報', agent: 'codex', id: 'bbbbbbbb' }))
    // Only the chosen workspace's panes are offered.
    expect(labels.some((l) => l.includes('cccccccc'))).toBe(false)

    await editorOf(wrapper).get('[data-field="target"]').setValue(PANE_B)
    await editorOf(wrapper).get('[data-field="text"]').setValue('整理昨天的 commit')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()

    const [upsert] = callsOf('scheduler.upsert')
    const sent = upsert.payload.job as Record<string, unknown>
    expect(sent.id).toBeUndefined()
    expect(sent.action).toEqual({
      kind: 'message',
      workspace: WS,
      pane_id: PANE_B,
      pane_name: '週報',
      text: '整理昨天的 commit',
    })
    expect(wrapper.find('[data-test="job-editor"]').exists()).toBe(false)

    // The row names the pane with its short id.
    wire.jobs = [job('j', { action: { kind: 'message', workspace: WS, pane_id: PANE_B, pane_name: '週報', text: 'x' } })]
    emit('scheduler.changed', { jobs: wire.jobs })
    await nextTick()
    expect(row(wrapper, 'j').get('[data-test="target"]').text()).toBe(
      t('scheduler.target-with-id', { name: '週報', id: 'bbbbbbbb' })
    )
  })

  it('validates the editor before sending, and shows a BAD_REQUEST reason', async () => {
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    await wrapper.get('[data-test="add-job"]').trigger('click')
    await flushPromises()
    // One workspace open: preselected.
    expect((editorOf(wrapper).get('[data-field="workspace"]').element as HTMLSelectElement).value).toBe(WS)

    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.upsert')).toHaveLength(0)
    for (const f of ['name', 'target', 'text']) expect(editorOf(wrapper).find(`[data-error="${f}"]`).exists()).toBe(true)

    await editorOf(wrapper).get('[data-freq="every"]').trigger('click')
    await editorOf(wrapper).get('[data-field="every"]').setValue(0)
    expect(editorOf(wrapper).get('[data-error="schedule"]').text()).toBe(t('scheduler.editor.err-every', { max: 366 * 24 * 60 }))
    await editorOf(wrapper).get('[data-field="every"]').setValue(15)
    expect(editorOf(wrapper).find('[data-error="schedule"]').exists()).toBe(false)

    await editorOf(wrapper).get('[data-freq="weekly"]').trigger('click')
    for (const d of [1, 2, 3, 4, 5]) await editorOf(wrapper).get(`[data-day="${d}"]`).trigger('click')
    expect(editorOf(wrapper).get('[data-error="schedule"]').text()).toBe(t('scheduler.editor.err-days'))
    await editorOf(wrapper).get('[data-day="3"]').trigger('click')
    await editorOf(wrapper).get('[data-field="tz"]').setValue('Not/AZone')
    expect(editorOf(wrapper).get('[data-error="schedule"]').text()).toBe(t('scheduler.editor.err-tz'))
    await editorOf(wrapper).get('[data-field="tz"]').setValue('Asia/Taipei')
    expect(editorOf(wrapper).find('[data-test="next-preview"]').exists()).toBe(true)

    await editorOf(wrapper).get('[data-field="name"]').setValue('週報')
    await editorOf(wrapper).get('[data-field="target"]').setValue(PANE_A)
    await editorOf(wrapper).get('[data-field="text"]').setValue('go')
    wire.envelopeErrors.set('scheduler.upsert', 'schedule.at must be HH:MM')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.upsert')).toHaveLength(1)
    expect((callsOf('scheduler.upsert')[0].payload.job as { schedule: unknown }).schedule).toEqual({
      kind: 'weekly',
      days: [3],
      at: '09:00',
      tz: 'Asia/Taipei',
      until_ms: null,
    })
    expect(editorOf(wrapper).get('[data-test="editor-error"]').text()).toBe('schedule.at must be HH:MM')
  })

  it('sets, shows and clears a repeating job\'s end time', async () => {
    const until = new Date(2031, 0, 2, 18, 30).getTime()
    wire.jobs = [job('e', { schedule: { kind: 'daily', at: '09:00', tz: 'UTC', until_ms: until } })]
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    expect(row(wrapper, 'e').get('[data-test="until"]').text()).toBe(
      t('scheduler.until', { time: new Date(until).toLocaleString() })
    )
    await row(wrapper, 'e').get('.sj-name').trigger('click')
    await flushPromises()
    const field = editorOf(wrapper).get('[data-field="until"]')
    expect((field.element as HTMLInputElement).value).toBe('2031-01-02T18:30')
    // Untouched: the stored end goes back as it was.
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect((callsOf('scheduler.upsert')[0].payload.job as { schedule: { until_ms: unknown } }).schedule.until_ms).toBe(until)
    // A past end is refused before sending; clearing sends null.
    await row(wrapper, 'e').get('.sj-name').trigger('click')
    await flushPromises()
    await editorOf(wrapper).get('[data-field="until"]').setValue('2020-01-01T00:00')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect(editorOf(wrapper).get('[data-error="until"]').text()).toBe(t('scheduler.editor.err-until'))
    expect(callsOf('scheduler.upsert')).toHaveLength(1)
    await editorOf(wrapper).get('[data-test="until-clear"]').trigger('click')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect((callsOf('scheduler.upsert')[1].payload.job as { schedule: { until_ms: unknown } }).schedule.until_ms).toBeNull()
    // A once job has no end field.
    await wrapper.get('[data-test="add-job"]').trigger('click')
    await flushPromises()
    await editorOf(wrapper).get('[data-freq="once"]').trigger('click')
    expect(editorOf(wrapper).find('[data-field="until"]').exists()).toBe(false)
  })

  it('creates a job that starts a pipeline: pipeline and task instead of pane and text', async () => {
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    await wrapper.get('[data-test="add-job"]').trigger('click')
    await flushPromises()
    await editorOf(wrapper).get('[data-field="action-kind"]').setValue('pipeline_start')
    expect(editorOf(wrapper).find('[data-field="target"]').exists()).toBe(false)
    expect(editorOf(wrapper).get('[data-test="pipeline-cost"]').text()).toBe(t('scheduler.editor.pipeline-cost'))
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.upsert')).toHaveLength(0)
    expect(editorOf(wrapper).get('[data-error="target"]').text()).toBe(t('scheduler.editor.err-pipeline'))
    expect(editorOf(wrapper).get('[data-error="text"]').text()).toBe(t('scheduler.editor.err-task'))
    await editorOf(wrapper).get('[data-field="name"]').setValue('nightly')
    await editorOf(wrapper).get('[data-field="pipeline"]').setValue('pl-1')
    await editorOf(wrapper).get('[data-field="text"]').setValue('refresh the report')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect((callsOf('scheduler.upsert')[0].payload.job as { action: unknown }).action).toEqual({
      kind: 'pipeline_start', workspace: WS, pipeline_id: 'pl-1', task: 'refresh the report',
    })
  })

  it('marks a pipeline job and who created it, the user included', async () => {
    wire.jobs = [
      job('p1', { action: { kind: 'pipeline_start', workspace: WS, pipeline_name: 'Nightly', task: 't' }, owner: { kind: 'user' } }),
      job('p2', { action: { kind: 'pipeline_start', workspace: WS, pipeline_id: 'pl-1', task: 't' }, owner: { kind: 'pane', pane_id: PANE_B, pane_name: 'worker' } }),
      job('m1'),
    ]
    wrapper = await mountSection()
    expect(row(wrapper, 'p1').get('[data-test="pipeline-tag"]').text()).toBe(t('scheduler.pipeline-tag'))
    expect(row(wrapper, 'p1').get('[data-test="owner"]').text()).toBe(t('scheduler.owner.user'))
    expect(row(wrapper, 'p1').get('[data-test="target"]').text()).toBe(t('scheduler.pipeline-target', { name: 'Nightly' }))
    expect(row(wrapper, 'p2').get('[data-test="owner"]').text()).toBe(t('scheduler.owner.agent', { name: 'worker' }))
    expect(row(wrapper, 'm1').find('[data-test="pipeline-tag"]').exists()).toBe(false)
    // A user's own message job still shows no owner, as before.
    expect(row(wrapper, 'm1').find('[data-test="owner"]').exists()).toBe(false)
  })

  it('describes a once job, and a spent one as done', async () => {
    const atMs = new Date(2031, 8, 24, 14, 0).getTime()
    wire.jobs = [
      job('pending', { schedule: { kind: 'once', at_ms: atMs }, state: { next_run_at: atMs, consecutive_errors: 0 } }),
      job('spent', {
        enabled: false,
        schedule: { kind: 'once', at_ms: atMs },
        state: { next_run_at: null, last_status: 'skipped', consecutive_errors: 0 },
      }),
    ]
    wrapper = await mountSection()
    await openGroup(wrapper, 'disabled')
    expect(groupOf(wrapper, 'pending')).toBe('timeline')
    expect(row(wrapper, 'pending').get('[data-test="desc"]').text()).toBe(
      t('scheduler.once-at', { time: new Date(atMs).toLocaleString(undefined, {
        month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
      }) })
    )
    expect(row(wrapper, 'spent').get('[data-test="desc"]').text()).toBe(t('scheduler.once-done'))
  })

  it('edits a once job as once, keeping its exact moment when the time is untouched', async () => {
    // A past moment with seconds: re-saving must send it back unchanged.
    const atMs = new Date(2020, 0, 2, 3, 4, 56).getTime()
    wire.jobs = [
      job('o', {
        enabled: false,
        schedule: { kind: 'once', at_ms: atMs },
        state: { next_run_at: null, last_status: 'ok', consecutive_errors: 0 },
      }),
    ]
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    await openGroup(wrapper, 'disabled')
    await row(wrapper, 'o').get('.sj-name').trigger('click')
    await flushPromises()
    expect(editorOf(wrapper).get('[data-freq="once"]').classes()).toContain('on')
    expect((editorOf(wrapper).get('[data-field="once"]').element as HTMLInputElement).value).toBe('2020-01-02T03:04')
    await editorOf(wrapper).get('[data-field="name"]').setValue('renamed')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    const sent = callsOf('scheduler.upsert')[0].payload.job as { schedule: unknown; enabled: boolean }
    expect(sent.schedule).toEqual({ kind: 'once', at_ms: atMs })
    expect(sent.enabled).toBe(false)
  })

  it('daily runs: an empty field follows Settings → Scheduler, shown as the placeholder', async () => {
    wire.jobs = [job('d', { policy: { catch_up: 'once' } })]
    wire.overrides.set('scheduler.settings.get', { ok: true, settings: { max_runs_per_day: 48 } })
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    await row(wrapper, 'd').get('.sj-name').trigger('click')
    await flushPromises()
    const field = editorOf(wrapper).get('[data-field="max-runs"]').element as HTMLInputElement
    expect(field.value).toBe('')
    expect(field.placeholder).toContain('48')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    const sent = callsOf('scheduler.upsert')[0].payload.job as { policy: Record<string, unknown> }
    expect(sent.policy.max_runs_per_day).toBeNull()
  })

  it('every: up to 366 days by default, the longest interval in Settings, or none', async () => {
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    const DAY_MIN = 24 * 60
    // Opens a new job's editor on "every", with its errors shown (a save was tried).
    const openEvery = async (): Promise<VueWrapper> => {
      wrapper?.unmount()
      const w = await mountSection()
      wrapper = w
      await w.get('[data-test="add-job"]').trigger('click')
      await flushPromises()
      await editorOf(w).get('[data-freq="every"]').trigger('click')
      await editorOf(w).get('[data-test="save"]').trigger('click')
      await flushPromises()
      return w
    }
    const every = async (w: VueWrapper, minutes: number) => {
      await editorOf(w).get('[data-field="every"]').setValue(minutes)
      return editorOf(w).find('[data-error="schedule"]')
    }
    let w = await openEvery()
    expect((await every(w, 1)).exists()).toBe(false)
    expect((await every(w, 366 * DAY_MIN)).exists()).toBe(false)
    expect((await every(w, 367 * DAY_MIN)).text()).toBe(t('scheduler.editor.err-every', { max: 366 * DAY_MIN }))

    wire.overrides.set('scheduler.settings.get', { ok: true, settings: { max_runs_per_day: null, max_every_ms: null } })
    w = await openEvery()
    expect((await every(w, 3650 * DAY_MIN)).exists()).toBe(false)
    expect(editorOf(w).get('[data-field="every"]').attributes('max')).toBeUndefined()
    expect((await every(w, 0)).text()).toBe(t('scheduler.editor.err-every-no-max'))

    wire.overrides.set('scheduler.settings.get', { ok: true, settings: { max_runs_per_day: null, max_every_ms: 7 * 86_400_000 } })
    w = await openEvery()
    expect((await every(w, 8 * DAY_MIN)).text()).toBe(t('scheduler.editor.err-every', { max: 7 * DAY_MIN }))
  })

  it('creates a once job from a date and time, and refuses one in the past', async () => {
    wire.roster = [{ pane_id: PANE_A, name: '週報', workspace_path: WS, workspace_label: 'proj', agent_key: 'claude' }]
    wrapper = await mountSection()
    await wrapper.get('[data-test="add-job"]').trigger('click')
    await flushPromises()
    await editorOf(wrapper).get('[data-freq="once"]').trigger('click')
    await editorOf(wrapper).get('[data-field="name"]').setValue('wake')
    await editorOf(wrapper).get('[data-field="target"]').setValue(PANE_A)
    await editorOf(wrapper).get('[data-field="text"]').setValue('continue')
    await editorOf(wrapper).get('[data-field="once"]').setValue('2020-01-01T09:00')
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.upsert')).toHaveLength(0)
    expect(editorOf(wrapper).get('[data-error="schedule"]').text()).toBe(t('scheduler.editor.err-once'))

    await editorOf(wrapper).get('[data-field="once"]').setValue('2099-09-24T14:00')
    expect(editorOf(wrapper).find('[data-test="next-preview"]').exists()).toBe(true)
    await editorOf(wrapper).get('[data-test="save"]').trigger('click')
    await flushPromises()
    expect((callsOf('scheduler.upsert')[0].payload.job as { schedule: unknown }).schedule).toEqual({
      kind: 'once',
      at_ms: new Date(2099, 8, 24, 14, 0).getTime(),
    })
  })

  it('toggles a job and re-reads the list (the broadcast skips the sender)', async () => {
    wire.jobs = [job('a')]
    wrapper = await mountSection()
    const before = callsOf('scheduler.list').length
    await row(wrapper, 'a').get('[data-test="toggle"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.set_enabled').map((c) => c.payload)).toEqual([{ id: 'a', enabled: false }])
    expect(callsOf('scheduler.list').length).toBe(before + 1)
  })

  it('places each job by its schedule, next to the crontab rows', async () => {
    wire.jobs = [
      job('daily'),
      job('minutely', { schedule: { kind: 'every', every_ms: 60_000 } }),
      job('off', { enabled: false }),
      job('unscheduled', { state: { consecutive_errors: 0 } }),
    ]
    wrapper = await mountSection()
    await openGroup(wrapper, 'other')
    await openGroup(wrapper, 'disabled')

    // The backend's next_run_at puts a job on the timeline, with its time.
    expect(groupOf(wrapper, 'daily')).toBe('timeline')
    expect(row(wrapper, 'daily').element.closest('.tk-item')?.querySelector('[data-test="when-col"]')).not.toBeNull()
    // A heartbeat job sits in the timeline's fixed-interval tail, shown as its interval.
    expect(groupOf(wrapper, 'minutely')).toBe('timeline')
    expect(row(wrapper, 'minutely').element.closest('.tk-item')?.querySelector('[data-test="interval-col"]')?.textContent?.trim()).toBe(
      t('executions.interval.minutes', { n: 1 })
    )
    expect(groupOf(wrapper, 'off')).toBe('disabled')
    expect(groupOf(wrapper, 'unscheduled')).toBe('other')
    // The OS rows share the same timeline.
    expect(wrapper.get('[data-section="timeline"]').find('[data-entry-id="c1"]').exists()).toBe(true)
    // Every job row names its source.
    expect(row(wrapper, 'daily').get('.sj-src').text()).toBe('Navide')
  })

  it('counts a failing job in the failure bar', async () => {
    wire.jobs = [job('err', { state: { last_status: 'error', consecutive_errors: 2, next_run_at: 1_900_000_000_000 } })]
    wrapper = await mountSection()
    expect(wrapper.get('[data-test="failing-bar"]').text()).toContain(t('executions.failing', { count: 1 }))
    await wrapper.get('[data-test="only-failing"]').trigger('click')
    expect(groupOf(wrapper, 'err')).toBe('failing')
  })

  it('tells the user to restart when the backend predates scheduler.*', async () => {
    wire.envelopeErrors.set('scheduler.list', "Unsupported message type: 'scheduler.list'")
    wrapper = await mountSection()
    const hint = wrapper.get('[data-test="jobs-error"]')
    expect(hint.text()).toContain(t('executions.backend-outdated'))
    // The raw protocol error stays reachable, and the line offers a retry.
    expect(hint.attributes('title')).toContain('scheduler.list')

    wire.envelopeErrors.clear()
    await hint.get('.tk-hint-btn').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-test="jobs-error"]').exists()).toBe(false)
  })

  it('shows any other list failure with its message', async () => {
    wire.envelopeErrors.set('scheduler.list', 'database is locked')
    wrapper = await mountSection()
    expect(wrapper.get('[data-test="jobs-error"] .tk-hint-text').text()).toBe(
      t('scheduler.list-failed', { message: 'database is locked' })
    )
    // No "create your first job" prompt while the list is unknown.
    expect(wrapper.find('[data-test="jobs-empty"]').exists()).toBe(false)
  })

  it('still shows Navide jobs on a platform with no crontab or launchd (win32)', async () => {
    wire.jobs = [job('a')]
    wire.overrides.set('executions.list', {
      platform: 'win32',
      scanned_at: 1_770_000_000,
      crontab: { supported: false, error: null, entries: [] },
      launch_agents: { supported: false, error: null, agents: [] },
    })
    wrapper = await mountSection()
    expect(wrapper.find('[data-test="executions-no-source"]').exists()).toBe(true)
    expect(wrapper.find('[data-entry-id]').exists()).toBe(false)
    expect(wrapper.get('[data-section="timeline"]').find('[data-job-id="a"]').exists()).toBe(true)
  })

  const AGENT = { kind: 'pane' as const, pane_id: PANE_B, pane_name: '排程功能', workspace: WS }
  const LIMITS = { agent_enabled: 1, agent_create_bursts: [] }

  it('labels agent jobs with their creator and last editor; the user\'s carry none; nothing expires', async () => {
    wire.jobs = [
      job('mine', { owner: { kind: 'user' } }),
      job('theirs', { owner: AGENT, updated_by: AGENT }),
      job('ext', { owner: { kind: 'external' }, updated_by: { kind: 'user' } }),
    ]
    wire.overrides.set('scheduler.list', { ok: true, jobs: wire.jobs, now: Date.now(), limits: LIMITS })
    wrapper = await mountSection()
    expect(row(wrapper, 'mine').find('[data-test="owner"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="expiry"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="keep"]').exists()).toBe(false)
    const theirs = row(wrapper, 'theirs')
    expect(theirs.get('[data-test="owner"]').text()).toBe(t('scheduler.owner.agent', { name: '排程功能' }))
    expect(theirs.get('[data-test="updated-by"]').text()).toBe(
      t('scheduler.owner.updated-by', { name: '排程功能' })
    )
    const ext = row(wrapper, 'ext')
    expect(ext.get('[data-test="owner"]').text()).toBe(t('scheduler.owner.external'))
    // Changed by the user: no "last changed by".
    expect(ext.find('[data-test="updated-by"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="agent-meter"]').text()).toBe(
      t('scheduler.limit.meter', { n: 2 })
    )
    expect(wrapper.find('[data-test^="agent-limit-"]').exists()).toBe(false)
  })

  it('offers "make it mine" when the creator is gone', async () => {
    wire.jobs = [job('orphan', { owner: AGENT, owner_gone: true })]
    wrapper = await mountSection()
    const orphan = row(wrapper, 'orphan')
    expect(orphan.get('[data-test="owner-gone"]').text()).toContain(t('scheduler.owner.gone'))
    const before = callsOf('scheduler.list').length
    await orphan.get('[data-test="adopt"]').trigger('click')
    await flushPromises()
    expect(callsOf('scheduler.adopt').map((c) => c.payload)).toEqual([{ id: 'orphan' }])
    expect(callsOf('scheduler.list').length).toBe(before + 1)
  })

  it('shows a notice when an agent created many jobs in a short time, and none past 100 enabled', async () => {
    wire.jobs = Array.from({ length: 101 }, (_, i) => job(`a${i}`, { owner: AGENT }))
    const at = Date.now() - 60_000
    wire.overrides.set('scheduler.list', {
      ok: true,
      jobs: wire.jobs,
      now: Date.now(),
      limits: { agent_enabled: 101, agent_create_bursts: [{ owner: AGENT, count: 21, at }] },
    })
    wrapper = await mountSection()
    const notices = wrapper.findAll('[data-test^="agent-limit-"]')
    expect(notices).toHaveLength(1)
    expect(notices[0].text()).toBe(
      t('scheduler.limit.create-burst', { name: '排程功能', n: 21, time: formatClock(at) })
    )
    expect(wrapper.get('[data-test="agent-meter"]').text()).toBe(t('scheduler.limit.meter', { n: 101 }))
  })
})
