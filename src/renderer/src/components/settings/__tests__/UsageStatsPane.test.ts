// @vitest-environment happy-dom
// Settings → General → Usage statistics: one period drives every section, the
// switch and retention are saved through the backend, "Clear statistics" asks
// first, and nothing on the page or in its code reaches the network.
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import UsageStatsPane from '../UsageStatsPane.vue'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'
import { buildChart, formatCompact, formatCount, MONTHLY_AFTER_DAYS, type UsageReport } from '../../../lib/usageStats'

function report(period: UsageReport['period'], calls: number, overrides: Partial<UsageReport> = {}): UsageReport {
  return {
    period,
    since_day: period === 'all' ? null : '2026-12-15',
    today: '2026-12-21',
    totals: { calls, tokens: 9_400_000, panes: 3, sessions: 4, automation: 5, errors: 2 },
    daily: [
      { day: '2026-12-20', vendor: 'claude', calls: 10 },
      { day: '2026-12-21', vendor: 'codex', calls: 4 },
    ],
    models: [{ vendor: 'claude', model: 'opus', calls: 10, tokens: 1200 }],
    features: [{ id: 'pane_opened', count: calls }, { id: 'message_sent', count: 1 }],
    other: { quota_cycles: 1, ships: 0, evolve_runs: 0, schedule_runs: 2, pipeline_runs: 3 },
    errors: [{ group: 'timeout', count: 2 }, { group: 'quota', count: 0 }, { group: 'login', count: 0 }, { group: 'other', count: 0 }],
    settings: { record: true, retention_days: 90 },
    ...overrides,
  }
}

async function mountPane(first = report('7d', 7)) {
  const mock = createMockBackend()
  mock.setResponse('usage_stats.get', first)
  const w = mount(UsageStatsPane, { props: { backend: mock.backend }, global: { plugins: [i18n] }, attachTo: document.body })
  await flushPromises()
  return { w, mock }
}

const tile = (key: string) => `[data-testid="usage-stats-tile-${key}"]`

describe('Settings → Usage statistics', () => {
  it('asks for 7 days first and shows the tiles', async () => {
    const { w, mock } = await mountPane()
    expect(mock.sent[0]).toMatchObject({ type: 'usage_stats.get', payload: { period: '7d' } })
    expect(w.get(tile('calls')).text()).toContain('7')
    expect(w.get(tile('tokens')).text()).toContain('9.4')
    expect(w.find('[data-testid="usage-stats-chart"]').exists()).toBe(true)
    w.unmount()
  })

  it('a period change reloads the whole page for that period', async () => {
    const { w, mock } = await mountPane()
    mock.setResponse('usage_stats.get', report('30d', 30, { models: [{ vendor: 'codex', model: 'gpt', calls: 30, tokens: 5 }] }))
    await w.get('[data-testid="usage-stats-period-30d"]').trigger('click')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'usage_stats.get', payload: { period: '30d' } })
    expect(w.get(tile('calls')).text()).toContain('30')
    expect(w.get('[data-testid="usage-stats-models"]').text()).toContain('gpt')
    expect(w.get('[data-testid="usage-stats-features"]').text()).toContain('30')
    expect(w.get('[data-testid="usage-stats-period-30d"]').attributes('aria-checked')).toBe('true')
    w.unmount()
  })

  it('the switch is on by default and turning it off is saved', async () => {
    const { w, mock } = await mountPane()
    const toggle = w.get('[data-testid="usage-stats-record"]')
    expect(toggle.attributes('aria-checked')).toBe('true')
    mock.setResponse('usage_stats.settings_set', { ok: true, settings: { record: false, retention_days: 90 } })
    await toggle.trigger('click')
    await flushPromises()
    expect(mock.sent.at(-1)).toMatchObject({ type: 'usage_stats.settings_set', payload: { record: false } })
    expect(w.get('[data-testid="usage-stats-record"]').attributes('aria-checked')).toBe('false')
    w.unmount()
  })

  it('retention takes days or "keep all"', async () => {
    const { w, mock } = await mountPane()
    mock.setResponse('usage_stats.settings_set', { ok: true, settings: { record: true, retention_days: 30 } })
    await w.get('[data-testid="usage-stats-retention-days"]').setValue('30')
    await flushPromises()
    expect(mock.sent.find((m) => m.type === 'usage_stats.settings_set')?.payload).toEqual({ retention_days: 30 })
    const before = mock.sent.length
    await w.get('[data-testid="usage-stats-retention-days"]').setValue('0')
    await flushPromises()
    expect(mock.sent.length).toBe(before)
    mock.setResponse('usage_stats.settings_set', { ok: true, settings: { record: true, retention_days: null } })
    mock.setResponse('usage_stats.get', report('7d', 7, { settings: { record: true, retention_days: null } }))
    await w.get('[data-testid="usage-stats-retention-keep-all"]').setValue(true)
    await flushPromises()
    expect(mock.sent.filter((m) => m.type === 'usage_stats.settings_set').at(-1)?.payload).toEqual({ retention_days: null })
    expect(w.find('[data-testid="usage-stats-retention-days"]').exists()).toBe(false)
    w.unmount()
  })

  it('clearing asks first; cancel sends nothing, confirm clears', async () => {
    const { w, mock } = await mountPane()
    await w.get('[data-testid="usage-stats-clear"]').trigger('click')
    await flushPromises()
    expect(document.querySelector('[data-testid="usage-stats-confirm"]')).not.toBeNull()
    ;(document.querySelector('.us-cancel') as HTMLButtonElement).click()
    await flushPromises()
    expect(document.querySelector('[data-testid="usage-stats-confirm"]')).toBeNull()
    expect(mock.sent.some((m) => m.type === 'usage_stats.clear')).toBe(false)
    await w.get('[data-testid="usage-stats-clear"]').trigger('click')
    await flushPromises()
    mock.setResponse('usage_stats.clear', { ok: true, deleted: 3 })
    ;(document.querySelector('[data-testid="usage-stats-confirm-clear"]') as HTMLButtonElement).click()
    await flushPromises()
    expect(mock.sent.some((m) => m.type === 'usage_stats.clear')).toBe(true)
    expect(mock.sent.at(-1)?.type).toBe('usage_stats.get')
    expect(document.querySelector('[data-testid="usage-stats-confirm"]')).toBeNull()
    w.unmount()
  })
})

describe('usage statistics chart', () => {
  it('one bar per day of the period, vendors stacked by their totals', () => {
    const chart = buildChart(report('7d', 7))
    expect(chart.buckets).toHaveLength(7)
    expect(chart.vendors).toEqual(['claude', 'codex'])
    expect(chart.buckets.at(-1)).toMatchObject({ key: '2026-12-21', total: 4, values: [0, 4] })
    expect(chart.max).toBe(10)
    expect(chart.byMonth).toBe(false)
  })

  it('a long "all" is drawn by month', () => {
    const chart = buildChart({ since_day: null, today: '2026-12-21', daily: [
      { day: '2026-01-03', vendor: 'claude', calls: 2 }, { day: '2026-01-30', vendor: 'claude', calls: 3 },
    ] })
    expect(MONTHLY_AFTER_DAYS).toBeLessThan(350)
    expect(chart.byMonth).toBe(true)
    expect(chart.buckets[0]).toMatchObject({ key: '2026-01', total: 5 })
    expect(chart.buckets).toHaveLength(12)
  })

  it('numbers past a million are short', () => {
    expect(formatCount(2180, 'en-US')).toBe('2,180')
    expect(formatCount(9_400_000, 'en-US')).toBe('9.4M')
  })

  it('the token column uses one short form for every size', () => {
    expect(formatCompact(488_962, 'en-US')).toBe('489K')
    expect(formatCompact(1_674_000, 'en-US')).toBe('1.7M')
    expect(formatCompact(512, 'en-US')).toBe('512')
  })
})

// No outbound connection of any kind: the page's own files never name a
// network API; they only talk to the local backend through `backend.send`.
const NETWORK = /\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|sendBeacon|\brequire\(\s*['"](?:node:)?(?:http|https|net|tls|dgram)['"]|from\s+['"](?:node:)?(?:http|https|net|tls|dgram|axios|ws)['"]|import\(\s*['"](?:node:)?(?:http|https|net)['"]/

describe('usage statistics reaches no network', () => {
  for (const file of ['../UsageStatsPane.vue', '../../../lib/usageStats.ts']) {
    it(file, () => {
      const source = readFileSync(resolve(__dirname, file), 'utf8')
      expect(source.match(NETWORK)).toBeNull()
    })
  }
})
