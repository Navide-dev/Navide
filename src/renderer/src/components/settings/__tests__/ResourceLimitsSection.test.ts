// @vitest-environment happy-dom
// Settings → General → Resource limits. Two promises are pinned here for every
// limit: its default is "what Navide did before" (nothing changes until the
// user turns it on), and changing it writes the key the backend reads.
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'
import { settingsGet } from '@navide/plugin-ui/shared'
import { __resetSettingsForTest } from '@navide/plugin-ui/shared/testing'

import ResourceLimitsSection from '../ResourceLimitsSection.vue'
import { createMockBackend } from '../../../composables/__tests__/mockBackend'
import {
  DEFER_HEAVY_JOBS_KEY,
  EVOLVE_RECLAIM_KEY,
  FOCUSED_RECLAIM_KEY,
  MEMORY_RECLAIM_IDLE_KEY,
  MEMORY_RECLAIM_KEY,
  MEMORY_RECLAIM_MAX_KEY,
  STUCK_CHILD_TIMEOUT_KEY,
  TRACK_DETACHED_KEY,
  TEST_MAX_WORKERS_KEY,
  _resetResourceLimitsForTest,
} from '../../../composables/useResourceLimits'
import {
  RESOURCE_ALERTS_SETTING_KEY,
  RESOURCE_MONITOR_SETTING_KEY,
  RESOURCE_SNAPSHOT_SETTING_KEY,
} from '../../../lib/resourceLevel'

const here = dirname(fileURLToPath(import.meta.url))

function mountSection(mock = createMockBackend()) {
  return mount(ResourceLimitsSection, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
}

describe('Resource limits — test-runner worker cap', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  it('is off by default and writes nothing', () => {
    const w = mountSection()
    const toggle = w.get('[data-testid="limit-test-workers-toggle"]')
    expect(toggle.attributes('aria-checked')).toBe('false')
    expect(w.find('[data-testid="limit-test-workers-value"]').exists()).toBe(false)
    expect(settingsGet(TEST_MAX_WORKERS_KEY, 'unset')).toBe('unset')
  })

  it('turning it on stores a cap the backend reads, and the value is adjustable', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-test-workers-toggle"]').trigger('click')
    expect(settingsGet(TEST_MAX_WORKERS_KEY, 0)).toBe(4)

    const input = w.get('[data-testid="limit-test-workers-value"]')
    await input.setValue('2')
    await input.trigger('change')
    expect(settingsGet(TEST_MAX_WORKERS_KEY, 0)).toBe(2)
  })

  it('turning it back off stores 0, which the backend reads as off', async () => {
    const w = mountSection()
    const toggle = w.get('[data-testid="limit-test-workers-toggle"]')
    await toggle.trigger('click')
    await toggle.trigger('click')
    expect(settingsGet(TEST_MAX_WORKERS_KEY, -1)).toBe(0)
  })

  it('ignores an out-of-range value instead of storing it', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-test-workers-toggle"]').trigger('click')
    const input = w.get('[data-testid="limit-test-workers-value"]')
    await input.setValue('500')
    await input.trigger('change')
    expect(settingsGet(TEST_MAX_WORKERS_KEY, 0)).toBe(4)
  })
})

describe('Resource limits — evolve timeout reclaim', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  it('is on at 30 minutes by default without writing anything', () => {
    const w = mountSection()
    expect(w.get('[data-testid="limit-evolve-reclaim-toggle"]').attributes('aria-checked')).toBe('true')
    expect((w.get('[data-testid="limit-evolve-reclaim-value"]').element as HTMLInputElement).value).toBe('30')
    expect(settingsGet(EVOLVE_RECLAIM_KEY, 'unset')).toBe('unset')
  })

  it('switching it off stores 0, which the backend reads as never', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-evolve-reclaim-toggle"]').trigger('click')
    expect(settingsGet(EVOLVE_RECLAIM_KEY, -1)).toBe(0)
    expect(w.find('[data-testid="limit-evolve-reclaim-value"]').exists()).toBe(false)
  })

  it('stores a changed grace', async () => {
    const w = mountSection()
    const input = w.get('[data-testid="limit-evolve-reclaim-value"]')
    await input.setValue('90')
    await input.trigger('change')
    expect(settingsGet(EVOLVE_RECLAIM_KEY, 0)).toBe(90)
  })
})

// Memory auto-reclaim (plan mac-1129_572d9a, S2): on by default, and each value
// lands under the key backend auto_reclaim.py reads.
describe('Resource limits — memory auto-reclaim', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  it('is on at 10 minutes and 40 CLIs by default without writing anything', () => {
    const w = mountSection()
    expect(w.get('[data-testid="limit-memory-reclaim-toggle"]').attributes('aria-checked')).toBe('true')
    expect((w.get('[data-testid="limit-memory-reclaim-idle"]').element as HTMLInputElement).value).toBe('10')
    expect((w.get('[data-testid="limit-memory-reclaim-max"]').element as HTMLInputElement).value).toBe('40')
    expect(settingsGet(MEMORY_RECLAIM_KEY, 'unset')).toBe('unset')
  })

  it('switching it off stores false and hides the values', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-memory-reclaim-toggle"]').trigger('click')
    expect(settingsGet(MEMORY_RECLAIM_KEY, true)).toBe(false)
    expect(w.find('[data-testid="limit-memory-reclaim-idle"]').exists()).toBe(false)
    expect(w.find('[data-testid="limit-memory-reclaim-max"]').exists()).toBe(false)
  })

  it('stores changed minutes and limit, and ignores an out-of-range one', async () => {
    const w = mountSection()
    const idle = w.get('[data-testid="limit-memory-reclaim-idle"]')
    await idle.setValue('25')
    await idle.trigger('change')
    const max = w.get('[data-testid="limit-memory-reclaim-max"]')
    await max.setValue('12')
    await max.trigger('change')
    expect(settingsGet(MEMORY_RECLAIM_IDLE_KEY, 0)).toBe(25)
    expect(settingsGet(MEMORY_RECLAIM_MAX_KEY, 0)).toBe(12)
    await max.setValue('0')
    await max.trigger('change')
    expect(settingsGet(MEMORY_RECLAIM_MAX_KEY, 0)).toBe(12)
    expect((max.element as HTMLInputElement).value).toBe('12')
  })
})

describe('Resource limits — stuck child-process notice', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  it('is on at 20 minutes by default without writing anything', () => {
    const w = mountSection()
    expect(w.get('[data-testid="limit-stuck-child-toggle"]').attributes('aria-checked')).toBe('true')
    expect((w.get('[data-testid="limit-stuck-child-value"]').element as HTMLInputElement).value).toBe('20')
    expect(settingsGet(STUCK_CHILD_TIMEOUT_KEY, 'unset')).toBe('unset')
  })

  it('switching it off stores 0, which the backend reads as off', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-stuck-child-toggle"]').trigger('click')
    expect(settingsGet(STUCK_CHILD_TIMEOUT_KEY, -1)).toBe(0)
    expect(w.find('[data-testid="limit-stuck-child-value"]').exists()).toBe(false)
  })

  it('stores a changed timeout', async () => {
    const w = mountSection()
    const input = w.get('[data-testid="limit-stuck-child-value"]')
    await input.setValue('45')
    await input.trigger('change')
    expect(settingsGet(STUCK_CHILD_TIMEOUT_KEY, 0)).toBe(45)
  })
})

describe('Resource limits — defer heavy scheduled jobs', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  it('is on by default and writes nothing', () => {
    const w = mountSection()
    expect(w.get('[data-testid="limit-defer-heavy-jobs-toggle"]').attributes('aria-checked')).toBe('true')
    expect(settingsGet(DEFER_HEAVY_JOBS_KEY, 'unset')).toBe('unset')
  })

  it('switching it off stores false, and back on stores true', async () => {
    const w = mountSection()
    const toggle = w.get('[data-testid="limit-defer-heavy-jobs-toggle"]')
    await toggle.trigger('click')
    expect(settingsGet(DEFER_HEAVY_JOBS_KEY, true)).toBe(false)
    expect(toggle.attributes('aria-checked')).toBe('false')
    await toggle.trigger('click')
    expect(settingsGet(DEFER_HEAVY_JOBS_KEY, false)).toBe(true)
  })
})

describe('Resource limits — servers left behind by closed panes', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  const leftover = { pid: 4242, started_at: 1700000000.5, command: 'next-server PORT=3219', cwd: '/repo', rss: 47185920 }

  it('tracks by default, writes nothing, and scans nothing until asked', () => {
    const mock = createMockBackend()
    const w = mountSection(mock)
    expect(w.get('[data-testid="limit-detached-toggle"]').attributes('aria-checked')).toBe('true')
    expect(settingsGet(TRACK_DETACHED_KEY, 'unset')).toBe('unset')
    expect(mock.sent.some((m) => m.type === 'limits.detached.list')).toBe(false)
  })

  it('switching it off stores false and hides the list', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-detached-toggle"]').trigger('click')
    expect(settingsGet(TRACK_DETACHED_KEY, true)).toBe(false)
    expect(w.find('[data-testid="limit-detached-find"]').exists()).toBe(false)
  })

  it('lists leftovers on request and stops one only when clicked', async () => {
    const mock = createMockBackend()
    mock.setResponse('limits.detached.list', { ok: true, enabled: true, items: [leftover] })
    mock.setResponse('limits.detached.stop', { ok: true })
    const w = mountSection(mock)

    await w.get('[data-testid="limit-detached-find"]').trigger('click')
    await flushPromises()
    const rows = w.findAll('[data-testid="limit-detached-row"]')
    expect(rows).toHaveLength(1)
    expect(rows[0].text()).toContain('next-server PORT=3219')
    expect(rows[0].text()).toContain('/repo')
    expect(mock.sent.some((m) => m.type === 'limits.detached.stop')).toBe(false)

    await rows[0].get('[data-testid="limit-detached-stop"]').trigger('click')
    await flushPromises()
    const stop = mock.sent.filter((m) => m.type === 'limits.detached.stop')
    expect(stop.map((m) => m.payload)).toEqual([{ pid: 4242, started_at: 1700000000.5 }])
    expect(w.findAll('[data-testid="limit-detached-row"]')).toHaveLength(0)
  })

  it('says so when nothing is left behind', async () => {
    const mock = createMockBackend()
    mock.setResponse('limits.detached.list', { ok: true, enabled: true, items: [] })
    const w = mountSection(mock)
    await w.get('[data-testid="limit-detached-find"]').trigger('click')
    await flushPromises()
    expect(w.find('[data-testid="limit-detached-empty"]').exists()).toBe(true)
  })

  it('keeps the row and shows why when a stop is refused', async () => {
    const mock = createMockBackend()
    mock.setResponse('limits.detached.list', { ok: true, enabled: true, items: [leftover] })
    mock.setResponse('limits.detached.stop', { ok: false, error: 'that process has already exited' })
    const w = mountSection(mock)
    await w.get('[data-testid="limit-detached-find"]').trigger('click')
    await flushPromises()
    await w.get('[data-testid="limit-detached-stop"]').trigger('click')
    await flushPromises()
    expect(w.findAll('[data-testid="limit-detached-row"]')).toHaveLength(1)
    expect(w.get('[data-testid="limit-detached-error"]').text()).toContain('already exited')
  })
})

describe('Resource limits — reclaim the focused pane too', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  it('is off by default (the focused pane is never reclaimed) and writes nothing', () => {
    const w = mountSection()
    expect(w.get('[data-testid="limit-focused-reclaim-toggle"]').attributes('aria-checked')).toBe('false')
    expect(w.find('[data-testid="limit-focused-reclaim-value"]').exists()).toBe(false)
    expect(settingsGet(FOCUSED_RECLAIM_KEY, 'unset')).toBe('unset')
  })

  it('turning it on stores hours the sweep reads, and they are adjustable', async () => {
    const w = mountSection()
    await w.get('[data-testid="limit-focused-reclaim-toggle"]').trigger('click')
    expect(settingsGet(FOCUSED_RECLAIM_KEY, 0)).toBe(4)
    const input = w.get('[data-testid="limit-focused-reclaim-value"]')
    await input.setValue('12')
    await input.trigger('change')
    expect(settingsGet(FOCUSED_RECLAIM_KEY, 0)).toBe(12)
  })

  it('turning it off stores 0', async () => {
    const w = mountSection()
    const toggle = w.get('[data-testid="limit-focused-reclaim-toggle"]')
    await toggle.trigger('click')
    await toggle.trigger('click')
    expect(settingsGet(FOCUSED_RECLAIM_KEY, -1)).toBe(0)
  })
})

describe('Resource limits — Spotlight indexing', () => {
  const api = window as unknown as { agentTeam?: { openSpotlightSettings?: () => Promise<{ ok: boolean }> } }
  let open: ReturnType<typeof vi.fn>

  beforeEach(() => {
    open = vi.fn(async () => ({ ok: true }))
    api.agentTeam = { openSpotlightSettings: open }
  })
  afterEach(() => {
    delete api.agentTeam
    vi.unstubAllGlobals()
  })

  it('changes nothing on its own: the system settings open only on a click', async () => {
    vi.stubGlobal('navigator', { ...navigator, platform: 'MacIntel', userAgent: 'Macintosh' })
    const w = mountSection()
    expect(open).not.toHaveBeenCalled()
    await w.get('[data-testid="limit-spotlight-open"]').trigger('click')
    expect(open).toHaveBeenCalledTimes(1)
  })

  it('is not offered off macOS', () => {
    vi.stubGlobal('navigator', { ...navigator, platform: 'Win32', userAgent: 'Windows NT 10.0' })
    const w = mountSection()
    expect(w.find('[data-testid="limit-spotlight-open"]').exists()).toBe(false)
  })
})

describe('Resource limits — placement', () => {
  it('sits in Settings → General', () => {
    const modal = readFileSync(resolve(here, '../../SettingsModal.vue'), 'utf8')
    const general = modal.slice(modal.indexOf(`v-show="activeTab === 'general'"`), modal.indexOf(`v-show="activeTab === 'appearance'"`))
    expect(general).toContain('<ResourceLimitsSection :backend="backend"')
  })

  it.each(['en-US', 'zh-TW', 'ja-JP'] as const)('has its strings in %s', (locale) => {
    for (const key of [
      'settings.section.resource-limits',
      'settings.limits.hint',
      'settings.limits.test-workers',
      'settings.limits.test-workers-hint',
      'settings.limits.test-workers-value',
      'settings.limits.evolve-reclaim',
      'settings.limits.evolve-reclaim-hint',
      'settings.limits.evolve-reclaim-value',
      'settings.limits.stuck-child',
      'settings.limits.stuck-child-hint',
      'settings.limits.stuck-child-value',
      'settings.limits.defer-heavy-jobs',
      'settings.limits.defer-heavy-jobs-hint',
      'settings.limits.focused-reclaim',
      'settings.limits.focused-reclaim-hint',
      'settings.limits.focused-reclaim-value',
      'settings.limits.memory-reclaim',
      'settings.limits.memory-reclaim-hint',
      'settings.limits.memory-reclaim-idle',
      'settings.limits.memory-reclaim-max',
      'resource.auto-reclaimed',
      'settings.limits.spotlight',
      'settings.limits.spotlight-hint',
      'settings.limits.spotlight-open',
      'settings.limits.detached',
      'settings.limits.detached-hint',
      'settings.limits.detached-find',
      'settings.limits.detached-empty',
      'settings.limits.detached-stop',
    ]) {
      expect(i18n.global.te(key, locale), `${locale}: ${key}`).toBe(true)
    }
  })
})

describe('Resource limits — memory pressure monitor, snapshot and alert', () => {
  beforeEach(() => {
    __resetSettingsForTest()
    _resetResourceLimitsForTest()
  })

  const SWITCHES = [
    ['resource-monitor', RESOURCE_MONITOR_SETTING_KEY],
    ['resource-snapshot', RESOURCE_SNAPSHOT_SETTING_KEY],
    ['resource-alerts', RESOURCE_ALERTS_SETTING_KEY],
  ] as const

  it.each(SWITCHES)('%s is on by default and writes nothing', (name, key) => {
    const w = mountSection()
    expect(w.get(`[data-testid="limit-${name}-toggle"]`).attributes('aria-checked')).toBe('true')
    expect(settingsGet(key, 'unset')).toBe('unset')
  })

  it.each(SWITCHES)('%s switched off stores false, and back on stores true', async (name, key) => {
    const w = mountSection()
    const toggle = w.get(`[data-testid="limit-${name}-toggle"]`)
    await toggle.trigger('click')
    expect(settingsGet(key, true)).toBe(false)
    await toggle.trigger('click')
    expect(settingsGet(key, false)).toBe(true)
  })

  it('uses the keys resource_monitor.py reads, all under agentTeam.resources', () => {
    const backend = readFileSync(resolve(here, '../../../../../../backend/agent_team_backend/resource_monitor.py'), 'utf8')
    expect(backend).toContain(`MONITOR_KEY = "${RESOURCE_MONITOR_SETTING_KEY}"`)
    expect(backend).toContain(`SNAPSHOT_KEY = "${RESOURCE_SNAPSHOT_SETTING_KEY}"`)
    expect(backend).toContain(`ALERTS_KEY = "${RESOURCE_ALERTS_SETTING_KEY}"`)
    for (const [, key] of SWITCHES) expect(key.startsWith('agentTeam.resources.')).toBe(true)
  })
})
