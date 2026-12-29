// @vitest-environment happy-dom
// StorageSection + useStorageUsage together: the section draws what the
// composable holds, so the two are exercised through one host component the
// way the Resource Manager hosts them.
import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import StorageSection from '../StorageSection.vue'
import { useStorageUsage } from '../../composables/useStorageUsage'
import { i18n } from '@navide/plugin-ui/foundation'
import { createMockBackend } from '../../composables/__tests__/mockBackend'

function report() {
  return {
    generatedAt: '2026-07-29T00:00:00.000Z',
    staleDays: 30,
    totalBytes: 3_500_000_000,
    disk: { totalBytes: 500_000_000_000, freeBytes: 120_000_000_000 },
    groups: [
      {
        id: 'appData',
        rootPath: '/Users/test/Library/Application Support/Navide',
        totalBytes: 1_200_000_000,
        items: [
          {
            id: 'rotatedLogs',
            bytes: 900_000_000,
            fileCount: 4200,
            paths: ['/Users/test/Library/Application Support/Navide/Cache'],
            risk: 'safe',
            cleanable: true,
            handledBy: 'backend',
            note: null,
          },
          {
            id: 'storeBackups',
            bytes: 300_000_000,
            fileCount: 120,
            paths: ['/Users/test/Library/Application Support/Navide/logs'],
            risk: 'safe',
            cleanable: true,
            handledBy: 'backend',
            note: 'Rotated daily',
          },
          {
            id: 'appDataOther',
            bytes: 10_000_000,
            fileCount: 8,
            paths: ['/Users/test/Library/Application Support/Navide/sessions'],
            risk: 'danger',
            cleanable: false,
            handledBy: 'backend',
            note: null,
          },
        ],
      },
      {
        id: 'electron',
        rootPath: '/Users/test/Library/Application Support/Navide',
        totalBytes: 800_000_000,
        items: [
          {
            id: 'chromiumCache',
            bytes: 800_000_000,
            fileCount: 900,
            paths: ['/Users/test/Library/Application Support/Navide/Cache/Cache_Data'],
            risk: 'safe',
            cleanable: true,
            handledBy: 'electron',
            note: null,
          },
        ],
      },
      {
        id: 'workspaces',
        rootPath: '/Users/test/code',
        totalBytes: 1_500_000_000,
        items: [
          {
            id: 'pipelineLogs',
            bytes: 1_500_000_000,
            fileCount: 90_000,
            paths: ['/Users/test/code/demo/node_modules'],
            risk: 'caution',
            cleanable: true,
            handledBy: 'backend',
            note: null,
          },
        ],
      },
    ],
    errors: [{ path: '/Users/test/Library/Caches/locked', message: 'permission denied' }],
  }
}

/** Hosts the composable the way ResourceManagerModal does. */
const Host = defineComponent({
  props: { backend: { type: Object, required: true } },
  setup(props) {
    const storage = useStorageUsage({
      backend: props.backend as never,
      workspacePaths: () => ['/Users/test/code/demo'],
    })
    return () => h(StorageSection, { storage })
  },
})

async function mountSection(opts: { rejectCleanup?: Error; scan?: boolean } = {}) {
  const mock = createMockBackend('connected')
  mock.setResponse('storage.usage', report())
  mock.setResponse('storage.paneTemp', { totalBytes: 0, pending: false, projects: [], unassigned: null, unsupported: false })
  mock.setResponse('storage.cleanup', { totalFreedBytes: 1_200_000_000, results: [] })
  if (opts.rejectCleanup) {
    // The real backend.send REJECTS on timeout — it does not resolve ok:false.
    const inner = mock.backend.send
    const failure = opts.rejectCleanup
    ;(mock.backend as { send: typeof inner }).send = ((
      type: string,
      payload: Record<string, unknown>,
      timeoutMs?: number
    ) =>
      type === 'storage.cleanup'
        ? Promise.reject(failure)
        : inner(type, payload, timeoutMs)) as typeof inner
  }
  const wrapper = mount(Host, {
    props: { backend: mock.backend },
    global: { plugins: [i18n] },
  })
  await flushPromises()
  if (opts.scan !== false) {
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
  }
  return { wrapper, mock }
}

describe('StorageSection', () => {
  let wrapper: VueWrapper | undefined

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    delete (window as unknown as Record<string, unknown>).agentTeam
  })

  // The scan walks several large trees, so nothing may ask for it on mount.
  it('stays collapsed and unscanned until asked', async () => {
    const mounted = await mountSection({ scan: false })
    wrapper = mounted.wrapper
    expect(mounted.mock.sent.filter((s) => s.type === 'storage.usage')).toHaveLength(0)
    expect(wrapper.get('[data-part="storage"]').attributes('data-open')).toBe('false')
    expect(wrapper.find('[data-part="storage-body"]').exists()).toBe(false)
    expect(wrapper.get('[data-part="storage-summary"]').text()).toBe(
      i18n.global.t('resource.storage.unscanned')
    )
    expect(wrapper.get('[data-act="rescan"]').text()).toBe(i18n.global.t('resource.storage.scan'))
  })

  it('scans on request, opens, and renders every group and item', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper

    const scans = mounted.mock.sent.filter((s) => s.type === 'storage.usage')
    expect(scans).toHaveLength(1)
    expect(scans[0].payload).toEqual({
      workspacePaths: ['/Users/test/code/demo'],
      staleDays: 30,
    })
    expect(wrapper.get('[data-part="storage"]').attributes('data-open')).toBe('true')
    expect(wrapper.get('[data-part="storage-summary"]').text()).toContain('3.3 GB')
    // Safe cleanable: rotatedLogs + storeBackups + chromiumCache = 2 GB.
    expect(wrapper.get('[data-part="storage-summary"]').text()).toContain('1.9 GB')

    expect(wrapper.findAll('.su-item')).toHaveLength(5)
    const cache = wrapper.get('[data-item-id="rotatedLogs"]')
    // Labels resolve through resource.storage.item.<id>.label.
    expect(cache.get('.su-item-label').text()).toBe('Rotated backend logs')
    expect(cache.get('.su-size').text()).toBe('858 MB')
    expect(cache.get('.su-count').text()).toContain('4200')
    expect(cache.get('.su-risk').text()).toBe('Safe')
    // The backend note renders as secondary text.
    expect(wrapper.get('[data-item-id="storeBackups"]').get('.su-item-note').text()).toBe(
      'Rotated daily'
    )
    // One bar segment per group, sized by share of the total.
    const segs = wrapper.findAll('[data-part="storage-bar"] .su-bar-seg')
    expect(segs.map((s) => s.attributes('data-group'))).toEqual(['appData', 'electron', 'workspaces'])
    expect(segs[2].attributes('style')).toContain('42.9%')
    // Permission problems are a warning, not a failed scan.
    expect(wrapper.get('.su-warnings').text()).toContain('permission denied')
    expect(wrapper.find('.su-error').exists()).toBe(false)
  })

  it('collapses and re-opens on the header toggle without rescanning', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    await wrapper.get('[data-act="toggle-storage"]').trigger('click')
    expect(wrapper.find('[data-part="storage-body"]').exists()).toBe(false)
    await wrapper.get('[data-act="toggle-storage"]').trigger('click')
    expect(wrapper.find('[data-part="storage-body"]').exists()).toBe(true)
    expect(mounted.mock.sent.filter((s) => s.type === 'storage.usage')).toHaveLength(1)
  })

  it('sorts items inside a group by size descending', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    // Groups render in backend order, so the first three rows are the appData group.
    const ids = wrapper
      .findAll('[data-item-id]')
      .map((el) => el.attributes('data-item-id'))
      .slice(0, 3)
    expect(ids).toEqual(['rotatedLogs', 'storeBackups', 'appDataOther'])
  })

  it('renders no checkbox for non-cleanable items', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    expect(wrapper.get('[data-item-id="appDataOther"]').find('.su-check').exists()).toBe(false)
    expect(wrapper.get('[data-item-id="appDataOther"]').classes()).toContain('su-item-locked')
    expect(wrapper.get('[data-item-id="rotatedLogs"]').find('.su-check').exists()).toBe(true)
  })

  it('cleans only safe cleanable items, and never sends electron-handled ids to the backend', async () => {
    const clearElectronCaches = vi
      .fn()
      .mockResolvedValue({ ok: true, freedBytes: 800_000_000, error: null })
    ;(window as unknown as Record<string, unknown>).agentTeam = {
      storage: { clearElectronCaches },
    }
    const mounted = await mountSection()
    wrapper = mounted.wrapper

    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    await flushPromises()
    // One summary confirm, listing exactly the safe cleanable items.
    const confirmIds = wrapper
      .findAll('[data-confirm-id]')
      .map((el) => el.attributes('data-confirm-id'))
    expect(confirmIds).toEqual(['rotatedLogs', 'storeBackups', 'chromiumCache'])

    await wrapper.get('.su-confirm-ok').trigger('click')
    await flushPromises()

    const cleanups = mounted.mock.sent.filter((s) => s.type === 'storage.cleanup')
    expect(cleanups).toHaveLength(1)
    // chromiumCache is handledBy: 'electron' → bridge only.
    expect(cleanups[0].payload.itemIds).toEqual(['rotatedLogs', 'storeBackups'])
    expect(clearElectronCaches).toHaveBeenCalledWith({ chromium: true, updater: false })

    // Freed bytes are summed across both paths, then the section rescans.
    expect(wrapper.get('.su-result').text()).toContain('1.9 GB')
    expect(mounted.mock.sent.filter((s) => s.type === 'storage.usage')).toHaveLength(2)
  })

  it('surfaces a clear message when the electron cache bridge is missing', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper

    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    await flushPromises()
    await wrapper.get('.su-confirm-ok').trigger('click')
    await flushPromises()

    expect(wrapper.get('.su-cleanup-warning').text()).toContain('desktop bridge is unavailable')
  })

  it('still reports freed bytes when the electron pass only partially succeeds', async () => {
    ;(window as unknown as Record<string, unknown>).agentTeam = {
      storage: {
        clearElectronCaches: vi.fn().mockResolvedValue({
          ok: false,
          freedBytes: 800_000_000,
          error: 'An update download is in progress — the updater cache was left untouched.',
        }),
      },
    }
    const mounted = await mountSection()
    wrapper = mounted.wrapper

    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    await flushPromises()
    await wrapper.get('.su-confirm-ok').trigger('click')
    await flushPromises()

    expect(wrapper.get('.su-result').text()).toContain('1.9 GB')
    expect(wrapper.get('.su-cleanup-warning').text()).toContain('update download is in progress')
    expect(wrapper.find('.su-failures').exists()).toBe(false)
  })

  it('still clears the electron caches when the backend cleanup request rejects', async () => {
    const clearElectronCaches = vi
      .fn()
      .mockResolvedValue({ ok: true, freedBytes: 800_000_000, error: null })
    ;(window as unknown as Record<string, unknown>).agentTeam = {
      storage: { clearElectronCaches },
    }
    const mounted = await mountSection({ rejectCleanup: new Error('request timed out') })
    wrapper = mounted.wrapper

    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    await flushPromises()
    await wrapper.get('.su-confirm-ok').trigger('click')
    await flushPromises()

    // The two passes are independent: the electron pass still ran and its
    // bytes still counted…
    expect(clearElectronCaches).toHaveBeenCalledWith({ chromium: true, updater: false })
    expect(wrapper.get('.su-result').text()).toContain('763 MB')
    // …while the failing pass is named so the user knows which one it was.
    expect(wrapper.get('.su-error').text()).toContain('Backend cleanup failed')
    expect(wrapper.get('.su-error').text()).toContain('request timed out')
  })

  it('enables "Clean Selected" only once a non-safe item is checked', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper

    const cleanSelected = wrapper.get('[data-act="clean-selected"]')
    expect(cleanSelected.attributes('disabled')).toBeDefined()

    // A safe item alone is not enough — that is what "Clean Safe Items" is for.
    await wrapper.get('[data-item-id="rotatedLogs"] .su-check').setValue(true)
    expect(wrapper.get('[data-act="clean-selected"]').attributes('disabled')).toBeDefined()

    await wrapper.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    expect(wrapper.get('[data-act="clean-selected"]').attributes('disabled')).toBeUndefined()

    await wrapper.get('[data-act="clean-selected"]').trigger('click')
    await flushPromises()
    expect(
      wrapper.findAll('[data-confirm-id]').map((el) => el.attributes('data-confirm-id'))
    ).toEqual(['rotatedLogs', 'pipelineLogs'])
  })

  it('cancelling the confirm deletes nothing', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    await wrapper.get('.su-confirm-cancel').trigger('click')
    await flushPromises()
    expect(wrapper.find('.su-confirm').exists()).toBe(false)
    expect(mounted.mock.sent.filter((s) => s.type === 'storage.cleanup')).toHaveLength(0)
  })

  it('opens for the first scan so the skeleton is visible, and requests the long timeout', async () => {
    const mock = createMockBackend('connected')
    let release: (() => void) | undefined
    mock.setResponse('storage.usage', report())
    const inner = mock.backend.send
    ;(mock.backend as { send: typeof inner }).send = ((type: string, payload: Record<string, unknown>, timeoutMs?: number) =>
      type === 'storage.usage'
        ? new Promise((resolve) => { release = () => resolve(inner(type, payload, timeoutMs)) })
        : inner(type, payload, timeoutMs)) as typeof inner
    wrapper = mount(Host, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-part="storage"]').attributes('data-open')).toBe('true')
    expect(wrapper.find('.su-skeleton').exists()).toBe(true)
    release?.()
    await flushPromises()
    expect(wrapper.find('.su-skeleton').exists()).toBe(false)
    // A full disk walk is far slower than the default request timeout.
    expect(mock.sent.find((s) => s.type === 'storage.usage')?.timeoutMs).toBe(120_000)
  })

  it('reopens a collapsed section when a cleanup started from the header finishes', async () => {
    ;(window as unknown as Record<string, unknown>).agentTeam = {
      storage: { clearElectronCaches: vi.fn().mockResolvedValue({ ok: true, freedBytes: 0, error: null }) },
    }
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    await wrapper.get('[data-act="toggle-storage"]').trigger('click')
    expect(wrapper.get('[data-part="storage"]').attributes('data-open')).toBe('false')
    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    await wrapper.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-part="storage"]').attributes('data-open')).toBe('true')
    expect(wrapper.get('.su-result').text()).toContain('1.1 GB')
    expect(mounted.mock.sent.find((s) => s.type === 'storage.cleanup')?.timeoutMs).toBe(120_000)
  })

  it('shows a failed rescan in the header even though the old report is kept', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    mounted.mock.setResponse('storage.usage', {})
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(wrapper.get('[data-part="storage-summary"]').text()).toContain('storage scan failed')
    expect(wrapper.get('[data-part="storage-summary"]').classes()).toContain('su-sub-error')
    expect(wrapper.findAll('.su-item')).toHaveLength(5)
  })

  it('refuses to scan while the backend is away', async () => {
    const mock = createMockBackend('starting')
    mock.setResponse('storage.usage', report())
    wrapper = mount(Host, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
    await flushPromises()
    expect(wrapper.get('[data-act="rescan"]').attributes('disabled')).toBeDefined()
    // Even a programmatic scan is refused rather than queued for 120s.
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(mock.sent.filter((s) => s.type === 'storage.usage')).toHaveLength(0)
  })

  it('warns in the confirm when a danger item is included', async () => {
    const r = report()
    r.groups[2].items[0].risk = 'danger'
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    mounted.mock.setResponse('storage.usage', r)
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    await wrapper.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    await wrapper.get('[data-act="clean-selected"]').trigger('click')
    expect(wrapper.find('.su-confirm-danger').exists()).toBe(true)
    await wrapper.get('.su-confirm-cancel').trigger('click')
    expect(wrapper.find('.su-confirm-danger').exists()).toBe(false)
  })

  it('drops the selection of an item a rescan no longer reports', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    await wrapper.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    expect(wrapper.get('[data-act="clean-selected"]').attributes('disabled')).toBeUndefined()
    const r = report()
    r.groups = r.groups.slice(0, 2)
    mounted.mock.setResponse('storage.usage', r)
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-item-id="pipelineLogs"]').exists()).toBe(false)
    expect(wrapper.get('[data-act="clean-selected"]').attributes('disabled')).toBeDefined()
  })

  it('expands paths on request and collapses the home directory to ~', async () => {
    ;(window as unknown as Record<string, unknown>).agentTeam = {
      getHomeDir: vi.fn().mockResolvedValue('/Users/test'),
    }
    const mounted = await mountSection()
    wrapper = mounted.wrapper
    const item = wrapper.get('[data-item-id="pipelineLogs"]')
    expect(item.find('.su-paths').exists()).toBe(false)
    await item.get('.su-paths-toggle').trigger('click')
    expect(wrapper.get('[data-item-id="pipelineLogs"] .su-paths').text()).toBe('~/code/demo/node_modules')
    expect(wrapper.get('.su-warn-path').text()).toBe('~/Library/Caches/locked')
  })

  it('rescans with the new threshold when staleDays changes', async () => {
    const mounted = await mountSection()
    wrapper = mounted.wrapper

    await wrapper.get('[data-act="stale-days"]').setValue('90')
    await flushPromises()

    const scans = mounted.mock.sent.filter((s) => s.type === 'storage.usage')
    expect(scans).toHaveLength(2)
    expect(scans[1].payload.staleDays).toBe(90)
  })

  it('treats a payload without groups as a failed scan, not a crash', async () => {
    const mock = createMockBackend('connected')
    mock.setResponse('storage.usage', {})
    wrapper = mount(Host, { props: { backend: mock.backend }, global: { plugins: [i18n] } })
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    // The first scan opened the section; the error shows in both places.
    expect(wrapper.get('[data-part="storage"]').attributes('data-open')).toBe('true')
    expect(wrapper.get('[data-part="storage-summary"]').text()).toContain('storage scan failed')
    expect(wrapper.get('.su-error').text()).toContain('storage scan failed')
    expect(wrapper.find('.su-skeleton').exists()).toBe(false)
  })

  it('renders no untranslated i18n keys in either locale', async () => {
    for (const locale of ['zh-TW', 'en-US'] as const) {
      i18n.global.locale.value = locale
      const mounted = await mountSection()
      expect(mounted.wrapper.text()).not.toMatch(/resource\.storage\.[a-zA-Z.-]+/)
      mounted.wrapper.unmount()
    }
    i18n.global.locale.value = 'en-US'
  })

  // ── The panes' temporary folders ──────────────────────────────────────────

  function paneRow(id: string, over: Record<string, unknown> = {}) {
    return {
      id: `paneTemp:${id}`, kind: 'pane', name: id, status: 'closed', cleanable: true, bytes: 1_000_000_000,
      fileCount: 10, folderCount: 1, lastUsedAt: Date.now() - 2 * 86_400_000, complete: true,
      paths: [`/private/tmp/claude-501/s/${id}`], ...over,
    }
  }
  function paneTempReport(over: Record<string, unknown> = {}) {
    return {
      totalBytes: 6_500_000_000,
      pending: false,
      unsupported: false,
      projects: [
        { path: '/Users/test/code/shop', name: 'shop', missing: false, bytes: 1_000_000_000, fileCount: 10, rows: [paneRow('tests')] },
        {
          path: '/Users/test/code/site', name: 'site', missing: false, bytes: 4_500_000_000, fileCount: 40,
          rows: [
            paneRow('redesign', { bytes: 1_500_000_000 }),
            paneRow('docs', { status: 'inUse', cleanable: false }),
            paneRow('api', { status: 'unpushed', cleanable: false }),
            paneRow('x', { id: 'other:/Users/test/code/site', kind: 'other', name: '', status: 'unknown', cleanable: false, folderCount: 3 }),
          ],
        },
      ],
      unassigned: paneRow('y', { id: 'other:', kind: 'other', name: '', status: 'unknown', cleanable: false, complete: false }),
      ...over,
    }
  }
  const site = '[data-item-id="paneTempProject:/Users/test/code/site"]'
  const paneGroup = '.su-group[data-group="paneTemp"]'
  const nothing = { totalBytes: 0, projects: [], unassigned: null }

  async function mountPaneTemp(over: Record<string, unknown> = {}) {
    const mounted = await mountSection({ scan: false })
    mounted.mock.setResponse('storage.paneTemp', paneTempReport(over))
    await mounted.wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    return mounted
  }
  const paneTempIds = (w: VueWrapper): (string | undefined)[] =>
    w.findAll('[data-group="paneTemp"] [data-item-id]').map((el) => el.attributes('data-item-id'))

  it('lists projects by size, their panes on request, and what no project claims last', async () => {
    wrapper = (await mountPaneTemp()).wrapper
    expect(paneTempIds(wrapper)).toEqual([
      'paneTempProject:/Users/test/code/site', 'paneTempProject:/Users/test/code/shop', 'other:',
    ])
    expect(wrapper.get(site).text()).toContain('3 panes')
    expect(wrapper.get(site).text()).toContain('1.4 GB can be cleaned')
    await wrapper.get(`${site} .su-paths-toggle`).trigger('click')
    expect(paneTempIds(wrapper).slice(0, 5)).toEqual([
      'paneTempProject:/Users/test/code/site', 'paneTemp:redesign', 'paneTemp:docs', 'paneTemp:api',
      'other:/Users/test/code/site',
    ])
    expect(wrapper.get('[data-item-id="paneTemp:redesign"]').text()).toContain('2 days ago')
    expect(wrapper.get('[data-item-id="other:"]').text()).toContain('Not fully counted')
    // Counted in the total and the bar, never in what is safe to clean.
    expect(wrapper.get('[data-part="storage-summary"]').text()).toContain('9.3 GB')
    expect(wrapper.get('[data-part="storage-summary"]').text()).toContain('1.9 GB')
    expect(wrapper.find('[data-part="storage-bar"] [data-group="paneTemp"]').exists()).toBe(true)
  })

  it('says why nothing of a project whose folder is gone can be checked', async () => {
    const path = '/Users/test/code/old'
    const rows = [paneRow('z', { id: `other:${path}`, kind: 'other', name: '', status: 'unknown', cleanable: false })]
    wrapper = (await mountPaneTemp({ projects: [{ path, name: 'old', missing: true, bytes: 1, fileCount: 1, rows }] })).wrapper
    const line = wrapper.get(`[data-item-id="paneTempProject:${path}"]`)
    expect(line.text()).toContain('Cannot tell')
    expect(line.text()).toContain('The folder of this project cannot be found.')
    expect(line.find('.su-check').exists()).toBe(false)
  })

  it('offers a checkbox for closed panes only', async () => {
    wrapper = (await mountPaneTemp()).wrapper
    await wrapper.get(`${site} .su-paths-toggle`).trigger('click')
    const checkable = wrapper.findAll('[data-group="paneTemp"] .su-item').filter((i) => i.find('.su-check').exists())
    expect(checkable.map((i) => i.attributes('data-item-id'))).toEqual([
      'paneTempProject:/Users/test/code/site', 'paneTemp:redesign', 'paneTempProject:/Users/test/code/shop',
    ])
    expect(wrapper.get('[data-item-id="paneTemp:api"]').text()).toContain('Push them to clean it')
  })

  it('cleans the closed panes of a checked project through their own request', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', {
      totalFreedBytes: 0,
      results: [{ itemId: 'paneTemp:redesign', ok: false, freedBytes: 0, removedCount: 0, error: 'inUse' }],
    })
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="clean-selected"]').trigger('click')
    expect(w.findAll('[data-confirm-id]').map((el) => el.text())).toEqual(['redesign (site)1.4 GB'])
    expect(w.get('[data-part="confirm-ignored"]').text()).toContain('.env')
    expect(w.get('[data-part="confirm-shared"]').text()).toContain('share space')
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()

    expect(mock.sent.filter((s) => s.type === 'storage.cleanup')).toHaveLength(0)
    expect(mock.sent.find((s) => s.type === 'storage.paneTempCleanup')?.payload).toEqual({
      itemIds: ['paneTemp:redesign'], workspacePaths: ['/Users/test/code/demo'],
    })
    expect(w.get(`${paneGroup} .su-failures`).text()).toBe('redesign (site) — In use again, not cleaned.')
    expect(mock.sent.filter((s) => s.type === 'storage.paneTemp')).toHaveLength(2)
  })

  it('leaves the panes out of the safe sweep and its confirm', async () => {
    wrapper = (await mountPaneTemp()).wrapper
    await wrapper.get('[data-act="clean-safe"]').trigger('click')
    expect(wrapper.findAll('[data-confirm-id]').map((el) => el.attributes('data-confirm-id')))
      .toEqual(['rotatedLogs', 'storeBackups', 'chromiumCache'])
    expect(wrapper.find('[data-part="confirm-ignored"]').exists()).toBe(false)
    expect(wrapper.find('[data-part="confirm-shared"]').exists()).toBe(false)
  })

  it('shows the other groups while the panes are still being measured', async () => {
    const mounted = await mountSection({ scan: false })
    wrapper = mounted.wrapper
    const inner = mounted.mock.backend.send
    let release: (() => void) | undefined
    mounted.mock.setResponse('storage.paneTemp', paneTempReport())
    ;(mounted.mock.backend as { send: typeof inner }).send = ((type: string, payload: Record<string, unknown>, ms?: number) =>
      type === 'storage.paneTemp'
        ? new Promise((resolve) => { release = () => resolve(inner(type, payload, ms)) })
        : inner(type, payload, ms)) as typeof inner
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(wrapper.find('[data-item-id="rotatedLogs"]').exists()).toBe(true)
    expect(wrapper.get('.su-group[data-group="paneTemp"]').text()).toContain('Scanning')
    expect(wrapper.get('[data-act="clean-safe"]').attributes('disabled')).toBeUndefined()
    release?.()
    await flushPromises()
    expect(paneTempIds(wrapper)).toHaveLength(3)
  })

  // The other groups behave as if the panes' folders were not there.

  /** Holds back the (first `count`) answers to `type`; the result lets them go. */
  function hold(mock: Awaited<ReturnType<typeof mountSection>>['mock'], type: string, count = Infinity): () => void {
    const inner = mock.backend.send
    const waiting: Array<() => void> = []
    let held = 0
    ;(mock.backend as { send: typeof inner }).send = (<T>(sent: string, payload: Record<string, unknown>, ms?: number) => {
      const answer = inner<T>(sent, payload, ms)
      return sent === type && held++ < count ? new Promise<Awaited<typeof answer>>((resolve) => { waiting.push(() => resolve(answer)) }) : answer
    }) as typeof inner
    return () => waiting.splice(0).forEach((go) => go())
  }
  const sentCount = (mock: { sent: Array<{ type: string }> }, type: string): number =>
    mock.sent.filter((s) => s.type === type).length
  const isDisabled = (w: VueWrapper, selector: string): boolean => w.get(selector).attributes('disabled') !== undefined
  async function confirmSelected(w: VueWrapper): Promise<void> {
    await w.get('[data-act="clean-selected"]').trigger('click')
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
  }
  async function checkBothAndConfirm(w: VueWrapper): Promise<void> {
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    await confirmSelected(w)
  }
  /** Holds back the other groups' cleanup until told, then ends it as `outcome`. */
  function settleOtherCleanup(mock: Awaited<ReturnType<typeof mountSection>>['mock'], outcome: string): () => void {
    const inner = mock.backend.send
    let settle: () => void = () => {}
    ;(mock.backend as { send: typeof inner }).send = ((type: string, payload: Record<string, unknown>, ms?: number) =>
      type === 'storage.cleanup'
        ? new Promise((resolve, reject) => {
            settle = () => {
              if (outcome === 'fails') reject(new Error('timed out'))
              else if (outcome === 'is refused') resolve({ id: 'r', type, ok: false, payload: null, error: { code: 'X', message: 'no' }, timestamp: '' })
              else resolve(inner(type, payload, ms))
            }
          })
        : inner(type, payload, ms)) as typeof inner
    return () => settle()
  }
  async function expectOtherGroupsUsable(w: VueWrapper): Promise<void> {
    expect(isDisabled(w, '[data-act="clean-safe"]')).toBe(false)
    expect(w.get('[data-act="clean-safe"]').text()).toBe('Clean Safe Items')
    expect(isDisabled(w, '[data-act="rescan"]')).toBe(false)
    expect(isDisabled(w, '[data-act="stale-days"]')).toBe(false)
    expect(isDisabled(w, '[data-item-id="pipelineLogs"] .su-check')).toBe(false)
    await w.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    expect(isDisabled(w, '[data-act="clean-selected"]')).toBe(false)
  }

  it('leaves the other groups usable while the panes are being scanned, and does not queue a second scan', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    await w.get(`${site} .su-check`).setValue(true)
    const release = hold(mock, 'storage.paneTemp')
    await w.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(w.get(`${paneGroup} .su-group-size`).text()).toBe('Scanning…')
    expect(isDisabled(w, `${site} .su-check`)).toBe(true)
    // The pane checked before sits this out; it stays checked.
    expect(isDisabled(w, '[data-act="clean-selected"]')).toBe(true)
    await expectOtherGroupsUsable(w)
    await w.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(sentCount(mock, 'storage.usage')).toBe(3)
    expect(sentCount(mock, 'storage.paneTemp')).toBe(2)
    release()
    await flushPromises()
    expect(isDisabled(w, `${site} .su-check`)).toBe(false)
    expect((w.get(`${site} .su-check`).element as HTMLInputElement).checked).toBe(true)
  })

  it('leaves the other groups usable while the panes are being cleaned', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1_500_000_000, results: [] })
    const release = hold(mock, 'storage.paneTempCleanup')
    await w.get(`${site} .su-check`).setValue(true)
    await confirmSelected(w)
    expect(w.get(`${paneGroup} .su-group-size`).text()).toBe('Cleaning…')
    expect(isDisabled(w, `${site} .su-check`)).toBe(true)
    // Nothing but the panes being cleaned is checked: they cannot be sent again.
    expect(isDisabled(w, '[data-act="clean-selected"]')).toBe(true)
    await expectOtherGroupsUsable(w)

    await w.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(sentCount(mock, 'storage.usage')).toBe(2)
    expect(sentCount(mock, 'storage.paneTemp')).toBe(1)

    await w.get('[data-act="clean-selected"]').trigger('click')
    expect(w.findAll('[data-confirm-id]').map((el) => el.attributes('data-confirm-id'))).toEqual(['pipelineLogs'])
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'storage.cleanup')?.payload).toMatchObject({ itemIds: ['pipelineLogs'] })
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(1)
    expect(w.get(`${paneGroup} .su-group-size`).text()).toBe('Cleaning…')
    expect(w.find(`${paneGroup} .su-result`).exists()).toBe(false)

    release()
    await flushPromises()
    expect(w.get(`${paneGroup} .su-result`).text()).toBe('Freed 1.4 GB.')
    // Its own rescan only; the other groups were rescanned by their own cleanup.
    expect(sentCount(mock, 'storage.paneTemp')).toBe(2)
    expect(sentCount(mock, 'storage.usage')).toBe(3)
  })

  it('confirms both kinds once, sends them apart, and keeps their results apart', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1_500_000_000, results: [] })
    const release = hold(mock, 'storage.paneTempCleanup')
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    await w.get('[data-act="clean-selected"]').trigger('click')
    expect(w.findAll('[data-confirm-id]').map((el) => el.attributes('data-confirm-id')))
      .toEqual(['pipelineLogs', 'paneTemp:redesign'])
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'storage.cleanup')?.payload).toMatchObject({ itemIds: ['pipelineLogs'] })
    expect(mock.sent.find((s) => s.type === 'storage.paneTempCleanup')?.payload).toMatchObject({ itemIds: ['paneTemp:redesign'] })
    const results = (): string[] => w.findAll('.su-result').map((el) => el.text())
    expect(results()).toEqual(['Freed 1.1 GB.'])
    release()
    await flushPromises()
    expect(results()).toEqual(['Freed 1.1 GB.', 'Freed 1.4 GB.'])
    expect(w.get(`${paneGroup} .su-result`).text()).toBe('Freed 1.4 GB.')
  })

  it.each(['answers', 'fails', 'is refused'])('sends the panes once the other cleanup %s, and says so from the start', async (outcome) => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1_500_000_000, results: [] })
    const settle = settleOtherCleanup(mock, outcome)
    await checkBothAndConfirm(w)
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(0)
    expect(w.get(`${paneGroup} .su-group-size`).text()).toBe('Cleaning…')
    expect(isDisabled(w, `${site} .su-check`)).toBe(true)
    settle()
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(1)
    expect(w.get(`${paneGroup} .su-result`).text()).toBe('Freed 1.4 GB.')
    expect(w.find(`${paneGroup} .su-error`).exists()).toBe(false)
    expect(w.findAll('.su-error')).toHaveLength(outcome === 'answers' ? 0 : 1)
  })

  it('drops the cleanup of the panes when the backend went away before it was sent', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    const settle = settleOtherCleanup(mock, 'fails')
    await checkBothAndConfirm(w)
    mock.backend.status.value = 'disconnected'
    settle()
    await flushPromises()
    expect(w.get(`${paneGroup} .su-error`).text()).toContain('the backend is not connected')
    expect(w.get(`${paneGroup} .su-group-size`).text()).toBe('6.1 GB')
    mock.backend.status.value = 'connected'
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(0)
    expect(isDisabled(w, `${site} .su-check`)).toBe(false)
    expect((w.get(`${site} .su-check`).element as HTMLInputElement).checked).toBe(false)
  })

  it('does not queue a cleanup of the panes confirmed while the backend is away', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="clean-selected"]').trigger('click')
    mock.backend.status.value = 'disconnected'
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(w.get(`${paneGroup} .su-error`).text()).toContain('the backend is not connected')
    mock.backend.status.value = 'connected'
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(0)
    expect((w.get(`${site} .su-check`).element as HTMLInputElement).checked).toBe(false)
  })

  // A rescan started behind the open confirm is what lets the two overlap.
  it('does not scan the panes while they are being cleaned, and always does afterwards', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1, results: [] })
    const releaseUsage = hold(mock, 'storage.usage')
    const releaseCleanup = hold(mock, 'storage.paneTempCleanup')
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="clean-selected"]').trigger('click')
    await w.get('[data-act="rescan"]').trigger('click')
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    releaseUsage()
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(1)
    expect(sentCount(mock, 'storage.paneTemp')).toBe(1)
    releaseCleanup()
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTemp')).toBe(2)
  })

  it('shows the list read after the cleanup, not one an earlier scan brings back late', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1, results: [] })
    const releaseScan = hold(mock, 'storage.paneTemp', 1)
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="clean-selected"]').trigger('click')
    await w.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    mock.setResponse('storage.paneTemp', paneTempReport({ projects: [] }))
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTemp')).toBe(3)
    expect(paneTempIds(w)).toEqual(['other:'])
    releaseScan()
    await flushPromises()
    expect(paneTempIds(w)).toEqual(['other:'])
  })

  it('sweeps the safe items without the panes being cleaned', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1, results: [] })
    hold(mock, 'storage.paneTempCleanup')
    await w.get(`${site} .su-check`).setValue(true)
    await confirmSelected(w)
    await w.get('[data-act="clean-safe"]').trigger('click')
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(mock.sent.find((s) => s.type === 'storage.cleanup')?.payload)
      .toMatchObject({ itemIds: ['rotatedLogs', 'storeBackups'] })
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(1)
  })

  it('sends one request however often the confirm is pressed', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1, results: [] })
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="clean-selected"]').trigger('click')
    const ok = w.get('.su-confirm-ok')
    void ok.trigger('click')
    void ok.trigger('click')
    await flushPromises()
    expect(sentCount(mock, 'storage.paneTempCleanup')).toBe(1)
  })

  it('unchecks only what was cleaned', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1, results: [] })
    const checked = (selector: string): boolean => (w.get(`${selector} .su-check`).element as HTMLInputElement).checked
    const release = hold(mock, 'storage.paneTempCleanup')
    await w.get(`${site} .su-check`).setValue(true)
    await confirmSelected(w)
    await w.get('[data-item-id="pipelineLogs"] .su-check').setValue(true)
    release()
    await flushPromises()
    expect(checked(site)).toBe(false)
    expect(checked('[data-item-id="pipelineLogs"]')).toBe(true)

    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="clean-safe"]').trigger('click')
    await w.get('.su-confirm-ok').trigger('click')
    await flushPromises()
    expect(checked(site)).toBe(true)
    expect(checked('[data-item-id="pipelineLogs"]')).toBe(false)
    // Nor are the panes scanned again for it: once at first, once after their own cleanup.
    expect(sentCount(mock, 'storage.paneTemp')).toBe(2)
  })

  it('reports a failed cleanup of the panes in their own group, open or not', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    const inner = mock.backend.send
    ;(mock.backend as { send: typeof inner }).send = ((type: string, payload: Record<string, unknown>, ms?: number) =>
      type === 'storage.paneTempCleanup' ? Promise.reject(new Error('timed out')) : inner(type, payload, ms)) as typeof inner
    await w.get(`${site} .su-check`).setValue(true)
    await w.get('[data-act="toggle-storage"]').trigger('click')
    await confirmSelected(w)
    expect(w.get(`${paneGroup} .su-error`).text()).toContain('timed out')
    expect(w.findAll('.su-error')).toHaveLength(1)
    expect(w.find('.su-result').exists()).toBe(false)
    expect(isDisabled(w, `${site} .su-check`)).toBe(false)
  })

  it('keeps the result on screen when nothing is left to list', async () => {
    const { wrapper: w, mock } = await mountPaneTemp()
    wrapper = w
    mock.setResponse('storage.paneTempCleanup', { totalFreedBytes: 1_500_000_000, results: [] })
    await w.get(`${site} .su-check`).setValue(true)
    mock.setResponse('storage.paneTemp', paneTempReport(nothing))
    await confirmSelected(w)
    expect(paneTempIds(w)).toEqual([])
    expect(w.get(`${paneGroup} .su-result`).text()).toBe('Freed 1.4 GB.')
    expect(w.get(`${paneGroup} .su-group-size`).text()).toBe('0 B')
  })

  it('leaves the size out where there is none to tell', async () => {
    const size = (): string => wrapper!.get(`${paneGroup} .su-group-size`).text()
    // Windows: no list at all. Without lsof the sizes are still real.
    wrapper = (await mountPaneTemp({ ...nothing, unsupported: true })).wrapper
    expect(size()).toBe('')
    expect(wrapper.find('[data-part="storage-bar"] [data-group="paneTemp"]').exists()).toBe(false)
    expect(wrapper.find('.su-legend [data-group="paneTemp"]').exists()).toBe(false)
    wrapper.unmount()
    wrapper = (await mountPaneTemp({ unsupported: true })).wrapper
    expect(size()).toBe('6.1 GB')
    wrapper.unmount()
    wrapper = (await mountPaneTemp({ ...nothing, pending: true })).wrapper
    expect(size()).toBe('0 B')
  })

  it('leaves the size out when the first scan of the panes fails, and keeps the last one after that', async () => {
    const failing = (mock: Awaited<ReturnType<typeof mountSection>>['mock']): void => {
      const inner = mock.backend.send
      ;(mock.backend as { send: typeof inner }).send = ((type: string, payload: Record<string, unknown>, ms?: number) =>
        type === 'storage.paneTemp' ? Promise.reject(new Error('timed out')) : inner(type, payload, ms)) as typeof inner
    }
    const first = await mountSection({ scan: false })
    wrapper = first.wrapper
    failing(first.mock)
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(wrapper.get(`${paneGroup} .su-error`).text()).toContain('timed out')
    expect(wrapper.get(`${paneGroup} .su-group-size`).text()).toBe('')
    wrapper.unmount()

    const later = await mountPaneTemp()
    wrapper = later.wrapper
    failing(later.mock)
    await wrapper.get('[data-act="rescan"]').trigger('click')
    await flushPromises()
    expect(wrapper.get(`${paneGroup} .su-error`).text()).toContain('timed out')
    expect(wrapper.get(`${paneGroup} .su-group-size`).text()).toBe('6.1 GB')
  })

  it('says when something is left to count, and hides the group when there is nothing', async () => {
    wrapper = (await mountPaneTemp({ pending: true })).wrapper
    expect(wrapper.get('.su-pane-temp-pending').text()).toContain('Rescan')
    wrapper.unmount()
    wrapper = (await mountPaneTemp({ totalBytes: 0, projects: [], unassigned: null })).wrapper
    expect(wrapper.find('.su-group[data-group="paneTemp"]').exists()).toBe(false)
  })

  it('says so when this computer cannot tell what is in use', async () => {
    wrapper = (await mountPaneTemp({ totalBytes: 0, projects: [], unassigned: null, unsupported: true })).wrapper
    expect(wrapper.get('.su-group[data-group="paneTemp"] [data-part="unsupported"]').text()).toContain('Cannot tell')
    expect(paneTempIds(wrapper)).toEqual([])
  })
})
