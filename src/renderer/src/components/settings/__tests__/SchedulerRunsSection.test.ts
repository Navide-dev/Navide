// @vitest-environment happy-dom
// Settings → General → Scheduler: the two daily run counts live in the
// backend; each field writes only its own key, and "no cap" sends null.
import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import SchedulerRunsSection from '../SchedulerRunsSection.vue'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'

const MINUTE = 60_000
const DAY = 86_400_000
const INTERVALS = { agent_min_every_ms: MINUTE, max_every_ms: 366 * DAY }
const DEFAULTS = { max_runs_per_day: null, agent_max_runs_per_day: null, ...INTERVALS }
const SET = { max_runs_per_day: 24, agent_max_runs_per_day: 288, ...INTERVALS }

async function mountSection(settings: Record<string, number | null> = SET) {
  const mock = createMockBackend()
  mock.setResponse('scheduler.settings.get', { ok: true, settings })
  const w = mount(SchedulerRunsSection, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
  await flushPromises()
  return { w, mock }
}

describe('Settings → Scheduler daily runs', () => {
  it('shows no cap by default, and no daily total across jobs', async () => {
    const { w } = await mountSection(DEFAULTS)
    expect((w.get('[data-testid="scheduler-per-job-no-cap"]').element as HTMLInputElement).checked).toBe(true)
    expect((w.get('[data-testid="scheduler-agent-job-no-cap"]').element as HTMLInputElement).checked).toBe(true)
    expect(w.find('[data-testid="scheduler-per-job-value"]').exists()).toBe(false)
    expect(w.find('[data-testid^="scheduler-agent-total"]').exists()).toBe(false)
  })

  it('shows the values the user set', async () => {
    const { w } = await mountSection()
    expect((w.get('[data-testid="scheduler-per-job-value"]').element as HTMLInputElement).value).toBe('24')
    expect((w.get('[data-testid="scheduler-agent-job-value"]').element as HTMLInputElement).value).toBe('288')
    expect((w.get('[data-testid="scheduler-per-job-no-cap"]').element as HTMLInputElement).checked).toBe(false)
  })

  it('writes only the field that changed', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('scheduler.settings.set', { ok: true, settings: { ...SET, max_runs_per_day: 48 } })
    await w.get('[data-testid="scheduler-per-job-value"]').setValue('48')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'scheduler.settings.set', payload: { settings: { max_runs_per_day: 48 } } })
  })

  it('does not send an out-of-range value', async () => {
    const { w, mock } = await mountSection()
    const before = mock.sent.length
    await w.get('[data-testid="scheduler-agent-job-value"]').setValue('0')
    await flushPromises()
    expect(mock.sent.length).toBe(before)
    expect((w.get('[data-testid="scheduler-agent-job-value"]').element as HTMLInputElement).value).toBe('288')
  })

  it('"no cap" sends null and hides the number; unticking starts a cap', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('scheduler.settings.set', { ok: true, settings: { ...SET, agent_max_runs_per_day: null } })
    await w.get('[data-testid="scheduler-agent-job-no-cap"]').setValue(true)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { agent_max_runs_per_day: null } })
    expect(w.find('[data-testid="scheduler-agent-job-value"]').exists()).toBe(false)
    mock.setResponse('scheduler.settings.set', { ok: true, settings: SET })
    await w.get('[data-testid="scheduler-agent-job-no-cap"]').setValue(false)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { agent_max_runs_per_day: 288 } })
  })

  it('shows the intervals in minutes and days; the shortest one cannot be turned off', async () => {
    const { w } = await mountSection(DEFAULTS)
    expect((w.get('[data-testid="scheduler-agent-min-every-value"]').element as HTMLInputElement).value).toBe('1')
    expect((w.get('[data-testid="scheduler-max-every-value"]').element as HTMLInputElement).value).toBe('366')
    expect(w.find('[data-testid="scheduler-agent-min-every-no-cap"]').exists()).toBe(false)
    expect((w.get('[data-testid="scheduler-max-every-no-cap"]').element as HTMLInputElement).checked).toBe(false)
  })

  it('sends the intervals in milliseconds, and "no cap" turns the longest one off', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('scheduler.settings.set', { ok: true, settings: { ...SET, agent_min_every_ms: 5 * MINUTE } })
    await w.get('[data-testid="scheduler-agent-min-every-value"]').setValue('5')
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { agent_min_every_ms: 5 * MINUTE } })
    mock.setResponse('scheduler.settings.set', { ok: true, settings: { ...SET, max_every_ms: 30 * DAY } })
    await w.get('[data-testid="scheduler-max-every-value"]').setValue('30')
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { max_every_ms: 30 * DAY } })
    mock.setResponse('scheduler.settings.set', { ok: true, settings: { ...SET, max_every_ms: null } })
    await w.get('[data-testid="scheduler-max-every-no-cap"]').setValue(true)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { max_every_ms: null } })
    expect(w.find('[data-testid="scheduler-max-every-value"]').exists()).toBe(false)
    mock.setResponse('scheduler.settings.set', { ok: true, settings: SET })
    await w.get('[data-testid="scheduler-max-every-no-cap"]').setValue(false)
    await flushPromises()
    expect(mock.sent.at(-1)?.payload).toEqual({ settings: { max_every_ms: 366 * DAY } })
  })

  it('does not send an interval under one minute', async () => {
    const { w, mock } = await mountSection()
    const before = mock.sent.length
    await w.get('[data-testid="scheduler-agent-min-every-value"]').setValue('0')
    await flushPromises()
    expect(mock.sent.length).toBe(before)
    expect((w.get('[data-testid="scheduler-agent-min-every-value"]').element as HTMLInputElement).value).toBe('1')
  })

  it('says so when saving fails', async () => {
    const { w, mock } = await mountSection()
    mock.setResponse('scheduler.settings.set', null, { ok: false, error: { code: 'BAD_REQUEST', message: 'nope' } })
    await w.get('[data-testid="scheduler-per-job-value"]').setValue('30')
    await flushPromises()
    expect(w.get('[data-testid="scheduler-runs-error"]').text()).toBe('nope')
  })
})
