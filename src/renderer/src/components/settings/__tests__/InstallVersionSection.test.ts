// @vitest-environment happy-dom
// Settings → Updates → Install another version. Pinned: the latest ten show
// until expanded; the button follows the platform's installer (install,
// download, or disabled); yellow lists its impacts; red cannot be confirmed
// until "I understand" is ticked and sends acknowledgedRisk; a failure says why
// and that the running version is untouched; manual installs show their steps;
// the reattach prompt calls reattachData.
import { describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

import { i18n } from '@navide/plugin-ui/foundation'

import InstallVersionSection from '../InstallVersionSection.vue'
import type {
  CatalogAsset,
  CatalogListResult,
  CatalogPlatform,
  CatalogRelease,
  DataReattachState,
  VersionInstallProgress,
  VersionsBridge,
} from '../../../../../shared/releaseCatalog'

function asset(fileName: string, install: CatalogAsset['install'] = 'auto'): CatalogAsset {
  return { fileName, url: `https://example.invalid/${fileName}`, githubUrl: `https://example.invalid/gh/${fileName}`, sha512: `${'A'.repeat(86)}==`, size: 1, install }
}

function release(version: string, grade: CatalogRelease['grade'], impacts: CatalogRelease['impacts'], assets: CatalogRelease['assets']): CatalogRelease {
  return { version, publishedAt: '2026-12-01T00:00:00Z', prerelease: false, grade, impacts, assets }
}

const mac = (v: string, install: CatalogAsset['install'] = 'auto') => ({ 'mac-arm64': asset(`Navide-${v}.zip`, install) })

function catalog(): CatalogRelease[] {
  const rows: CatalogRelease[] = [
    release('0.2.54', 'green', [], { ...mac('0.2.54'), 'linux-deb': asset('Navide-0.2.54-amd64.deb', 'manual') }),
    release('0.2.50', 'yellow', ['relogin-claude', 'finished-schedules-may-rerun'], mac('0.2.50')),
    release('0.2.13', 'red', ['separate-data'], mac('0.2.13')),
    release('0.2.1', 'red', ['separate-data'], { 'win-x64': asset('Navide-0.2.1-win-x64.exe') }),
    release('0.1.49', 'red', ['separate-data', 'manual-install'], mac('0.1.49', 'manual')),
  ]
  for (let p = 40; p < 48; p++) rows.push(release(`0.1.${p}`, 'red', ['separate-data'], mac(`0.1.${p}`)))
  return rows
}

function makeBridge(overrides: Partial<VersionsBridge> = {}, platform: CatalogPlatform = 'mac-arm64') {
  let emit: (p: VersionInstallProgress) => void = () => {}
  const listResult: CatalogListResult = {
    ok: true,
    catalog: { schemaVersion: 1, generatedAt: '2026-12-08T00:00:00Z', releases: catalog() },
    source: 'site',
    currentVersion: '0.2.55',
    platform,
  }
  const bridge: VersionsBridge = {
    list: vi.fn(async () => listResult),
    install: vi.fn(async () => ({ ok: true })),
    cancelInstall: vi.fn(async () => ({ ok: true })),
    onInstallProgress: (cb) => {
      emit = cb
      return () => {}
    },
    openBackupFolder: vi.fn(async () => ({ ok: true })),
    getReattachState: vi.fn(async () => ({ available: false, promptDismissed: false })),
    reattachData: vi.fn(async () => ({ ok: true })),
    dismissReattachPrompt: vi.fn(async () => {}),
    onReattachStateChanged: () => () => {},
    ...overrides,
  }
  return { bridge, emit: (p: VersionInstallProgress) => emit(p) }
}

async function mountSection(bridge: VersionsBridge) {
  i18n.global.locale.value = 'en-US'
  const w = mount(InstallVersionSection, { props: { bridge }, global: { plugins: [i18n] } })
  await flushPromises()
  return w
}

describe('Install another version', () => {
  it('shows the latest ten and expands to all', async () => {
    const w = await mountSection(makeBridge().bridge)
    expect(w.findAll('[data-testid^="iv-row-"]')).toHaveLength(10)
    await w.get('[data-testid="iv-show-all"]').trigger('click')
    expect(w.findAll('[data-testid^="iv-row-"]')).toHaveLength(13)
  })

  it('offers install, download or nothing depending on this platform', async () => {
    const w = await mountSection(makeBridge().bridge)
    expect(w.get('[data-testid="iv-install-0.2.54"]').text()).toBe('Install')
    expect(w.get('[data-testid="iv-install-0.1.49"]').text()).toBe('Download')
    const missing = w.get('[data-testid="iv-install-0.2.1"]')
    expect(missing.attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="iv-row-0.2.1"]').text()).toContain('Not available on this platform')
  })

  it('confirms a green version with only the restart and the interrupted panes', async () => {
    const { bridge } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    const items = w.findAll('[data-testid="iv-dialog"] li')
    expect(items.map((li) => li.text())).toEqual(['Navide restarts after the install.', 'Every running pane is interrupted.'])
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(bridge.install).toHaveBeenCalledWith({ version: '0.2.54' })
  })

  it('lists a yellow version\'s impacts and installs without a risk acknowledgement', async () => {
    const { bridge } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.50"]').trigger('click')
    expect(w.get('[data-testid="iv-dialog"]').attributes('data-grade')).toBe('yellow')
    expect(w.findAll('[data-testid="iv-dialog-impact"]')).toHaveLength(2)
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(bridge.install).toHaveBeenCalledWith({ version: '0.2.50' })
  })

  it('holds a red version until "I understand" is ticked, then sends acknowledgedRisk', async () => {
    const { bridge } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.13"]').trigger('click')
    expect(w.get('[data-testid="iv-dialog-relogin"]').text()).toContain('sign in to Claude')
    const ok = w.get('[data-testid="iv-dialog-ok"]')
    expect(ok.attributes('disabled')).toBeDefined()
    await ok.trigger('click')
    expect(bridge.install).not.toHaveBeenCalled()
    await w.get('[data-testid="iv-ack"]').setValue(true)
    expect(w.get('[data-testid="iv-dialog-ok"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(bridge.install).toHaveBeenCalledWith({ version: '0.2.13', acknowledgedRisk: true })
  })

  it('says why an install failed and that the current version still works', async () => {
    const { bridge, emit } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    emit({ version: '0.2.54', phase: 'downloading', percent: 40 })
    await flushPromises()
    expect(w.get('[data-testid="iv-status"]').text()).toContain('40%')
    expect(w.get('[data-testid="iv-install-0.2.50"]').attributes('disabled')).toBeDefined()
    emit({ version: '0.2.54', phase: 'failed', failure: 'checksum-mismatch' })
    await flushPromises()
    expect(w.get('[data-testid="iv-failure"]').text()).toContain("doesn't match the official one")
    expect(w.get('[data-testid="iv-status"]').text()).toContain('You can keep using this version')
    expect(w.get('[data-testid="iv-install-0.2.50"]').attributes('disabled')).toBeUndefined()
  })

  it('shows the deb steps once a manual download is revealed', async () => {
    const { bridge } = makeBridge({ install: vi.fn(async () => ({ ok: true, revealedPath: '/home/u/Downloads/Navide-0.2.54-amd64.deb' })) }, 'linux-deb')
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="iv-manual-steps"]').text()).toContain('sudo apt install ./Navide-0.2.54-amd64.deb')
  })

  it('offers to reattach the original data after a separate-data version', async () => {
    const { bridge } = makeBridge({ getReattachState: vi.fn(async () => ({ available: true, promptDismissed: false, separatedVersion: '0.2.13' })) })
    const w = await mountSection(bridge)
    expect(w.get('[data-testid="iv-reattach"]').text()).toContain('0.2.13')
    await w.get('[data-testid="iv-reattach-ok"]').trigger('click')
    await flushPromises()
    expect(bridge.reattachData).toHaveBeenCalled()
    expect(w.find('[data-testid="iv-reattach"]').exists()).toBe(false)
    expect(w.find('[data-testid="iv-reattach-done"]').exists()).toBe(true)
  })

  it('says the last switch did not finish, that nothing changed, and why', async () => {
    const { bridge } = makeBridge({
      getReattachState: vi.fn(async () => ({ available: false, promptDismissed: false, lastSwitchFailure: { version: '0.2.13', failure: 'separate-data-failed' as const, at: '2026-12-08T01:00:00Z' } })),
    })
    const w = await mountSection(bridge)
    const text = w.get('[data-testid="iv-last-failure"]').text()
    expect(text).toContain("The switch to 0.2.13 didn't finish")
    expect(text).toContain("Couldn't prepare separate data")
  })

  it('keeps its offer after "Later" elsewhere and drops it once reattached elsewhere', async () => {
    let push: (s: DataReattachState) => void = () => {}
    const { bridge } = makeBridge({
      getReattachState: vi.fn(async () => ({ available: true, promptDismissed: true, separatedVersion: '0.2.13' })),
      onReattachStateChanged: (cb) => {
        push = cb
        return () => {}
      },
    })
    const w = await mountSection(bridge)
    expect(w.find('[data-testid="iv-reattach"]').exists()).toBe(true)
    push({ available: false, promptDismissed: true })
    await flushPromises()
    expect(w.find('[data-testid="iv-reattach"]').exists()).toBe(false)
  })

  it('says what to do first when an update is waiting or a project blocks the backup', async () => {
    const { bridge, emit } = makeBridge({ install: vi.fn(async () => ({ ok: false, failure: 'update-pending' as const })) })
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="iv-failure"]').text()).toContain('turn off Install updates when you quit')
    emit({ version: '0.2.54', phase: 'failed', failure: 'project-database-busy', blockedWorkspace: '/Users/u/code/shop-app' })
    await flushPromises()
    expect(w.get('[data-testid="iv-failure"]').text()).toContain('the project shop-app')
    expect(w.get('[data-testid="iv-status"]').text()).toContain('You can keep using this version')
  })

  it('warns when backups sit in a cloud-synced folder', async () => {
    const { bridge } = makeBridge()
    const base = await bridge.list()
    const w = await mountSection({ ...bridge, list: vi.fn(async () => ({ ...base, backupInSyncedFolder: true })) })
    expect(w.get('[data-testid="iv-synced"]').text()).toContain('synced to the cloud')
    const plain = await mountSection(bridge)
    expect(plain.find('[data-testid="iv-synced"]').exists()).toBe(false)
  })

  it('shows the list as unavailable when there is no versions bridge', async () => {
    i18n.global.locale.value = 'en-US'
    const w = mount(InstallVersionSection, { global: { plugins: [i18n] } })
    await flushPromises()
    expect(w.find('[data-testid="iv-list-error"]').exists()).toBe(true)
  })

  it('retries a list that could not be loaded', async () => {
    const list = vi.fn(async (): Promise<CatalogListResult> => ({ ok: false, currentVersion: '0.2.55', platform: 'mac-arm64', error: 'network' }))
    const w = await mountSection(makeBridge({ list }).bridge)
    expect(w.find('[data-testid="iv-list-error"]').exists()).toBe(true)
    await w.get('[data-testid="iv-retry"]').trigger('click')
    expect(list).toHaveBeenLastCalledWith({ refresh: true })
  })
})
