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
  VersionInstallResult,
  VersionsBridge,
} from '../../../../../shared/releaseCatalog'

function asset(fileName: string, install: CatalogAsset['install'] = 'auto'): CatalogAsset {
  return { fileName, url: `https://example.invalid/${fileName}`, githubUrl: `https://example.invalid/gh/${fileName}`, sha512: `${'A'.repeat(86)}==`, size: 1, install }
}

function release(version: string, grade: CatalogRelease['grade'], impacts: CatalogRelease['impacts'], assets: CatalogRelease['assets']): CatalogRelease {
  return { version, publishedAt: '2026-12-01T00:00:00Z', prerelease: false, grade, impacts, assets }
}

// Old macOS versions installed by hand ship as .dmg; one-click ones as .zip.
const mac = (v: string, install: CatalogAsset['install'] = 'auto') => ({
  'mac-arm64': asset(`Navide-${v}${install === 'manual' ? '.dmg' : '.zip'}`, install),
})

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
    // Nothing to press for a version this machine has no installer for: the text says so.
    expect(w.find('[data-testid="iv-install-0.2.1"]').exists()).toBe(false)
    expect(w.get('[data-testid="iv-row-0.2.1"]').text()).toContain('Not available on this platform')
  })

  it('confirms a green version with the backup, the restart, the interrupted panes and no automatic updates', async () => {
    const { bridge } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    const items = w.findAll('[data-testid="iv-dialog"] li')
    expect(items.map((li) => li.text())).toEqual([
      'Your current data is fully backed up first and stays in use.',
      'Navide restarts after the install.',
      'Every running pane is interrupted.',
      "You'll be told when a new version is out, but it won't install by itself.",
    ])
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
    const yellow = w.get('[data-testid="iv-dialog"]').text()
    expect(yellow).toContain('Navide restarts after the install.')
    expect(yellow).toContain('Every running pane is interrupted.')
    expect(yellow).toContain("won't install by itself")
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(bridge.install).toHaveBeenCalledWith({ version: '0.2.50' })
  })

  it('lists the 0.2.58 boundary impacts: non-Claude sign-ins and group chat connections', async () => {
    const { bridge } = makeBridge()
    const rows = (await bridge.list()).catalog!.releases
    rows.splice(1, 0, release('0.2.53', 'yellow', ['finished-schedules-may-rerun', 'relogin-other-clis', 'unbind-group-channels'], mac('0.2.53')))
    const w = await mountSection(bridge)
    expect(w.get('[data-testid="iv-row-0.2.53"]').text()).toContain('Ended schedules may run again')
    await w.get('[data-testid="iv-install-0.2.53"]').trigger('click')
    expect(w.findAll('[data-testid="iv-dialog-impact"]').map((li) => li.text())).toEqual([
      "Ended schedules may run again. Turn off the ones you don't need first.",
      'This version needs you to sign in again to Codex, Gemini and other non-Claude accounts.',
      'Before switching, disconnect your group chats in Channels. This version cannot use those connections.',
    ])
  })

  it('says what is lost going back to 0.2.59, and nothing of it for a version without those impacts', async () => {
    const { bridge } = makeBridge()
    const rows = (await bridge.list()).catalog!.releases
    rows.splice(1, 0, release('0.2.59', 'yellow', ['minimax-chats-deleted', 'claude-panes-to-api-key'], mac('0.2.59')))
    const w = await mountSection(bridge)
    const lost = [
      'For some MiniMax Code panes opened with an API key, the conversation is deleted and cannot be recovered, so save what you need first.',
      'If a Claude API key is set to “Use for new panes”, Claude panes on your subscription account may switch to the key, billed by usage, and stay on it after you update again; to avoid this, choose “Stop using for new panes” before you go back.',
    ]
    await w.get('[data-testid="iv-install-0.2.59"]').trigger('click')
    expect(w.findAll('[data-testid="iv-dialog-impact"]').map((li) => li.text())).toEqual(lost)
    await w.get('[data-testid="iv-dialog-cancel"]').trigger('click')
    await w.get('[data-testid="iv-install-0.2.50"]').trigger('click')
    for (const line of lost) expect(w.get('[data-testid="iv-dialog"]').text()).not.toContain(line)
  })

  it('holds a red version until "I understand" is ticked, then sends acknowledgedRisk', async () => {
    const { bridge } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.13"]').trigger('click')
    expect(w.get('[data-testid="iv-dialog-relogin"]').text()).toContain('sign in to Claude')
    // What stays safe leads, in bold: the data is kept, and comes back in one click.
    const items = w.findAll('[data-testid="iv-dialog"] li')
    expect(items.slice(0, 2).map((li) => li.attributes('data-testid'))).toEqual(['iv-dialog-kept', 'iv-dialog-reattach'])
    expect(items.slice(0, 2).every((li) => li.classes('iv-dialog-key'))).toBe(true)
    expect(items.slice(2).some((li) => li.classes('iv-dialog-key'))).toBe(false)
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
    expect(w.get('[data-testid="iv-reattach-restart"]').text()).toContain('Navide restarts to reattach your data')
    await w.get('[data-testid="iv-reattach-ok"]').trigger('click')
    await w.get('[data-testid="iv-reattach-ok"]').trigger('click')
    await flushPromises()
    // Navide quits for it: one reattach, buttons off, and no "done" before the data has moved.
    expect(bridge.reattachData).toHaveBeenCalledTimes(1)
    expect(w.get('[data-testid="iv-reattach-ok"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-testid="iv-reattach-later"]').attributes('disabled')).toBeDefined()
    expect(w.text()).not.toContain('is back')
  })

  it('only turns its buttons off when another window got there first', async () => {
    const { bridge } = makeBridge({
      getReattachState: vi.fn(async () => ({ available: true, promptDismissed: false, separatedVersion: '0.2.13' })),
      reattachData: vi.fn(async () => ({ ok: false, error: 'busy' })),
    })
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-reattach-ok"]').trigger('click')
    await flushPromises()
    expect(w.text()).not.toContain("Couldn't reattach")
    expect(w.get('[data-testid="iv-reattach-ok"]').attributes('disabled')).toBeDefined()
  })

  it('turns its reattach buttons off when another window started one', async () => {
    let push: (s: DataReattachState) => void = () => {}
    const { bridge } = makeBridge({
      getReattachState: vi.fn(async () => ({ available: true, promptDismissed: false, separatedVersion: '0.2.13' })),
      onReattachStateChanged: (cb) => {
        push = cb
        return () => {}
      },
    })
    const w = await mountSection(bridge)
    push({ available: true, promptDismissed: false, separatedVersion: '0.2.13', reattachPending: true })
    await flushPromises()
    expect(w.get('[data-testid="iv-reattach-ok"]').attributes('disabled')).toBeDefined()
  })

  it('keeps "cancelled" when main stops, and says so only once it has', async () => {
    let finish: (r: VersionInstallResult) => void = () => {}
    const { bridge, emit } = makeBridge({
      install: vi.fn(() => new Promise<VersionInstallResult>((resolve) => { finish = resolve })),
    })
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    emit({ version: '0.2.54', phase: 'verifying' })
    await flushPromises()
    await w.get('[data-testid="iv-cancel"]').trigger('click')
    await flushPromises()
    expect(bridge.cancelInstall).toHaveBeenCalled()
    expect(w.get('[data-testid="iv-status"]').text()).toContain('Cancelling')
    expect(w.get('[data-testid="iv-cancel"]').attributes('disabled')).toBeDefined()
    emit({ version: '0.2.54', phase: 'cancelled' })
    finish({ ok: false, message: 'cancelled' })
    await flushPromises()
    expect(w.find('[data-testid="iv-failure"]').exists()).toBe(false)
    expect(w.get('[data-testid="iv-status"]').text()).toContain('Cancelled. Nothing was changed.')
  })

  it('says "sign in again" once for a red one-click version that needs it', async () => {
    const { bridge } = makeBridge()
    const base = await bridge.list()
    const releases = base.catalog!.releases.map((r) => (r.version === '0.2.13' ? { ...r, impacts: [...r.impacts, 'relogin-claude' as const] } : r))
    const w = await mountSection({ ...bridge, list: vi.fn(async () => ({ ...base, catalog: { ...base.catalog!, releases } })) })
    await w.get('[data-testid="iv-install-0.2.13"]').trigger('click')
    expect(w.findAll('[data-testid="iv-dialog"] li').filter((li) => /sign in/i.test(li.text()))).toHaveLength(1)
    expect(w.findAll('[data-testid="iv-dialog-impact"]')).toHaveLength(0)
  })

  it('puts each sentence of the last failure on its own line', async () => {
    const { bridge } = makeBridge({
      getReattachState: vi.fn(async () => ({
        available: false,
        promptDismissed: false,
        lastSwitchFailure: { version: '0.2.13', failure: 'checksum-mismatch' as const, at: '2026-12-08T01:00:00Z', kind: 'switch' as const, dataAside: false },
      })),
    })
    const w = await mountSection(bridge)
    expect(w.findAll('[data-testid="iv-last-failure"] p')).toHaveLength(2)
  })

  it('tells a manual red version the truth: backup first, then it opens the current data', async () => {
    const { bridge } = makeBridge()
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.1.49"]').trigger('click')
    const dialog = w.get('[data-testid="iv-dialog"]')
    expect(dialog.find('[data-testid="iv-dialog-manual"]').exists()).toBe(true)
    expect(dialog.text()).toContain('backed up first')
    expect(dialog.text()).toContain('uses your current data directly')
    expect(dialog.get('[data-testid="iv-dialog-manual-red"]').text()).toContain('restore it from the backup')
    expect(dialog.text()).not.toContain('separately')
    expect(dialog.text()).not.toContain('Navide restarts')
    // A secondary button like the others, not a text link.
    expect(dialog.get('[data-testid="iv-dialog-open-backups"]').classes()).toEqual(expect.arrayContaining(['nv-btn', 'nv-btn--sm']))
    expect(dialog.get('[data-testid="iv-dialog-open-backups"]').classes()).not.toContain('nv-btn--ghost')
    await dialog.get('[data-testid="iv-dialog-open-backups"]').trigger('click')
    expect(bridge.openBackupFolder).toHaveBeenCalled()
    expect(w.get('[data-testid="iv-dialog-ok"]').attributes('disabled')).toBeDefined()
  })

  it('shows the .dmg steps for an old macOS version', async () => {
    const { bridge } = makeBridge({ install: vi.fn(async () => ({ ok: true, revealedPath: '/Users/u/Downloads/Navide/Navide-0.1.49.dmg' })) })
    const w = await mountSection(bridge)
    await w.get('[data-testid="iv-install-0.1.49"]').trigger('click')
    await w.get('[data-testid="iv-ack"]').setValue(true)
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="iv-manual-steps"]').text()).toContain('Open the .dmg and drag Navide into Applications')
  })

  it('follows the machine: every version downloads when this install cannot replace itself', async () => {
    const { bridge } = makeBridge()
    const base = await bridge.list()
    const w = await mountSection({ ...bridge, list: vi.fn(async () => ({ ...base, installShape: { mode: 'manual' as const, reason: 'unsigned' as const } })) })
    expect(w.get('[data-testid="iv-install-0.2.54"]').text()).toBe('Download')
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    expect(w.find('[data-testid="iv-dialog-manual"]').exists()).toBe(true)
  })

  it.each([
    [{ kind: 'switch' as const, dataAside: false }, "didn't finish. Your original version and data were not changed."],
    [{ kind: 'switch' as const, dataAside: true }, 'still set aside; use Reattach Original Data'],
    [{ kind: 'reattach' as const, dataAside: true }, "Reattaching your original data didn't finish"],
  ])('explains the last failure by what failed (%o)', async (fields, expected) => {
    const { bridge } = makeBridge({
      getReattachState: vi.fn(async () => ({
        available: false,
        promptDismissed: false,
        lastSwitchFailure: { version: '0.2.13', failure: 'separate-data-failed' as const, at: '2026-12-08T01:00:00Z', ...fields },
      })),
    })
    const w = await mountSection(bridge)
    const text = w.get('[data-testid="iv-last-failure"]').text()
    expect(text).toContain(expected)
    if (fields.dataAside) expect(text).not.toContain('were not changed')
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

  it('lets the user switch without the project that blocks the backup', async () => {
    const install = vi.fn(async (): Promise<VersionInstallResult> => ({ ok: false, failure: 'project-database-busy', blockedWorkspace: '/Users/u/Drive/ssh-tool' }))
    const { bridge } = makeBridge({ install })
    const w = await mountSection(bridge)
    expect(w.find('[data-testid="iv-skip-project"]').exists()).toBe(false)
    await w.get('[data-testid="iv-install-0.2.54"]').trigger('click')
    await w.get('[data-testid="iv-dialog-ok"]').trigger('click')
    await flushPromises()
    expect(w.get('[data-testid="iv-failure"]').text()).toContain('the project ssh-tool')
    install.mockResolvedValueOnce({ ok: true })
    await w.get('[data-testid="iv-skip-project"]').trigger('click')
    await flushPromises()
    expect(install).toHaveBeenLastCalledWith({ version: '0.2.54', skipProjects: ['/Users/u/Drive/ssh-tool'] })
  })

  it('offers the skip for a failure reported by another window, but not for a red version not confirmed here', async () => {
    const { bridge, emit } = makeBridge()
    const w = await mountSection(bridge)
    emit({ version: '0.2.54', phase: 'failed', failure: 'project-database-busy', blockedWorkspace: '/Users/u/code/shop-app' })
    await flushPromises()
    await w.get('[data-testid="iv-skip-project"]').trigger('click')
    await flushPromises()
    expect(bridge.install).toHaveBeenLastCalledWith({ version: '0.2.54', skipProjects: ['/Users/u/code/shop-app'] })
    emit({ version: '0.2.13', phase: 'failed', failure: 'project-database-busy', blockedWorkspace: '/Users/u/code/shop-app' })
    await flushPromises()
    expect(w.find('[data-testid="iv-skip-project"]').exists()).toBe(false)
  })

  it('says which projects were left out of the backup because their data is only in the cloud', async () => {
    const { bridge, emit } = makeBridge()
    const w = await mountSection(bridge)
    expect(w.find('[data-testid="iv-skipped-cloud"]').exists()).toBe(false)
    emit({ version: '0.2.54', phase: 'installing', skippedProjects: ['/Users/u/Drive/ssh-tool', '/Users/u/Drive/notes'] })
    await flushPromises()
    expect(w.get('[data-testid="iv-skipped-cloud"]').text()).toBe(
      "This project's data is in the cloud and not downloaded to this computer, so it wasn't backed up this time: ssh-tool, notes",
    )
    // A switch that then failed backed nothing up for the new version: no note.
    emit({ version: '0.2.54', phase: 'failed', failure: 'download-failed', skippedProjects: ['/Users/u/Drive/ssh-tool'] })
    await flushPromises()
    expect(w.find('[data-testid="iv-skipped-cloud"]').exists()).toBe(false)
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
