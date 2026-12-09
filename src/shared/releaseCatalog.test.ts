import { describe, expect, expectTypeOf, it } from 'vitest'
import type {
  CatalogListResult,
  DataReattachState,
  VersionInstallFailure,
  VersionInstallProgress,
  VersionInstallResult,
  VersionsBridge,
} from './releaseCatalog'
import {
  RELEASE_CATALOG_IPC,
  RELEASE_CATALOG_SCHEMA_VERSION,
  catalogPlatformFor,
  compareCatalogVersions,
  parseReleaseCatalog,
} from './releaseCatalog'

// Built at runtime so no checksum-looking literal sits in the fixture.
const SHA = 'A'.repeat(86) + '=='

function asset(fileName: string, install = 'auto') {
  const version = /^Navide-(\d+\.\d+\.\d+)-/.exec(fileName)?.[1] ?? '0.2.54'
  return {
    fileName,
    url: `https://dl.navide.dev/releases/v${version}/${fileName}`,
    githubUrl: `https://github.com/Navide-dev/Navide/releases/download/v${version}/${fileName}`,
    sha512: SHA,
    size: 1234,
    install,
  }
}

function release(version: string, extra: Record<string, unknown> = {}) {
  return {
    version,
    publishedAt: '2026-12-06T16:54:00Z',
    prerelease: false,
    grade: 'green',
    impacts: [],
    assets: { 'mac-arm64': asset(`Navide-${version}-arm64.zip`) },
    ...extra,
  }
}

function catalog(releases: unknown[]) {
  return { schemaVersion: 1, generatedAt: '2026-12-08T02:00:00Z', releases }
}

describe('parseReleaseCatalog', () => {
  it('accepts a valid catalog and sorts newest first', () => {
    const result = parseReleaseCatalog(
      JSON.stringify(catalog([release('0.2.9'), release('0.2.54'), release('0.2.10')])),
    )
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.catalog.releases.map((r) => r.version)).toEqual(['0.2.54', '0.2.10', '0.2.9'])
    expect(result.warnings).toEqual([])
  })

  it('rejects bad JSON, bad shape and a newer schema', () => {
    expect(parseReleaseCatalog('{')).toMatchObject({ ok: false, error: 'invalid-json' })
    expect(parseReleaseCatalog([])).toMatchObject({ ok: false, error: 'invalid-shape' })
    expect(parseReleaseCatalog({ ...catalog([]), releases: {} })).toMatchObject({
      ok: false,
      error: 'invalid-shape',
    })
    expect(
      parseReleaseCatalog({ ...catalog([]), schemaVersion: RELEASE_CATALOG_SCHEMA_VERSION + 1 }),
    ).toMatchObject({ ok: false, error: 'unsupported-schema' })
  })

  it('drops a malformed release or asset without hiding the rest', () => {
    const badSha = { ...asset('Navide-0.2.54-win-x64.exe'), sha512: 'abc' }
    const result = parseReleaseCatalog(
      catalog([
        release('0.2.54', { assets: { 'mac-arm64': asset('Navide-0.2.54-arm64.zip'), 'win-x64': badSha } }),
        release('not-a-version'),
        release('0.2.53'),
        release('0.2.53'),
      ]),
    )
    expect(result.ok).toBe(true)
    if (!result.ok) return
    expect(result.catalog.releases.map((r) => r.version)).toEqual(['0.2.54', '0.2.53'])
    expect(Object.keys(result.catalog.releases[0].assets)).toEqual(['mac-arm64'])
    expect(result.warnings).toHaveLength(3)
  })

  it('refuses asset URLs outside the two official download locations', () => {
    const good = asset('Navide-0.2.54-arm64.zip')
    const bads = [
      { ...good, url: good.url.replace('https:', 'http:') },
      { ...good, url: good.url.replace('dl.navide.dev', 'dl.navide.dev.evil.example') },
      { ...good, url: good.url.replace('v0.2.54', 'v0.2.53') },
      { ...good, githubUrl: 'https://github.com/someone/Navide/releases/download/v0.2.54/Navide-0.2.54-arm64.zip' },
      { ...good, githubUrl: good.githubUrl.replace('Navide-0.2.54-arm64.zip', '..%2Fevil%2FNavide-0.2.54-arm64.zip') },
    ]
    for (const bad of bads) {
      const result = parseReleaseCatalog(catalog([release('0.2.54', { assets: { 'mac-arm64': bad } })]))
      expect(result.ok && result.catalog.releases[0].assets).toEqual({})
    }
  })

  it('keeps an older App working with a newer catalog', () => {
    const result = parseReleaseCatalog(
      catalog([
        release('0.2.60', {
          grade: 'purple',
          impacts: ['relogin-claude', 'something-new', 'relogin-claude'],
          assets: { 'mac-arm64': asset('Navide-0.2.60-arm64.zip'), 'freebsd-x64': asset('x.tar') },
        }),
      ]),
    )
    expect(result.ok).toBe(true)
    if (!result.ok) return
    const [only] = result.catalog.releases
    expect(only.grade).toBe('red')
    expect(only.impacts).toEqual(['relogin-claude'])
    expect(Object.keys(only.assets)).toEqual(['mac-arm64'])
  })
})

describe('compareCatalogVersions', () => {
  it('orders numerically and puts a release above its pre-releases', () => {
    expect(compareCatalogVersions('0.2.10', '0.2.9')).toBeGreaterThan(0)
    expect(compareCatalogVersions('0.1.40', '0.2.1')).toBeLessThan(0)
    expect(compareCatalogVersions('0.2.54', '0.2.54-beta.1')).toBeGreaterThan(0)
    expect(compareCatalogVersions('0.2.54', '0.2.54')).toBe(0)
  })
})

describe('catalogPlatformFor', () => {
  it('maps each supported build and nothing else', () => {
    expect(catalogPlatformFor('darwin', 'arm64')).toBe('mac-arm64')
    expect(catalogPlatformFor('darwin', 'x64')).toBeNull()
    expect(catalogPlatformFor('win32', 'x64')).toBe('win-x64')
    expect(catalogPlatformFor('win32', 'arm64')).toBe('win-arm64')
    expect(catalogPlatformFor('linux', 'x64')).toBe('linux-appimage')
    expect(catalogPlatformFor('linux', 'arm64')).toBeNull()
  })
})

describe('DataReattachState', () => {
  it('can carry the last failed switch for the settings page', () => {
    const state: DataReattachState = {
      available: true,
      promptDismissed: false,
      separatedVersion: '0.2.13',
      lastSwitchFailure: { version: '0.2.13', failure: 'separate-data-failed', at: '2026-12-08T02:00:00Z' },
    }
    expect(state.lastSwitchFailure?.failure).toBe('separate-data-failed')
    expectTypeOf<NonNullable<DataReattachState['lastSwitchFailure']>['failure']>().toEqualTypeOf<VersionInstallFailure>()
    expectTypeOf<'install-failed'>().toMatchTypeOf<VersionInstallFailure>()
  })
})

describe('reattach prompt dismissal', () => {
  it('has its own channels and a bridge call plus a change event', () => {
    expect(RELEASE_CATALOG_IPC.dismissReattachPrompt).toBe('versions:dismiss-reattach-prompt')
    expect(RELEASE_CATALOG_IPC.reattachStateChanged).toBe('versions:reattach-state-changed')
    const channels = Object.values(RELEASE_CATALOG_IPC)
    expect(new Set(channels).size).toBe(channels.length)
    expectTypeOf<VersionsBridge['dismissReattachPrompt']>().toEqualTypeOf<() => Promise<void>>()
    expectTypeOf<VersionsBridge['onReattachStateChanged']>().toEqualTypeOf<
      (cb: (state: DataReattachState) => void) => () => void
    >()
    expectTypeOf<DataReattachState['promptDismissed']>().toEqualTypeOf<boolean>()
  })
})

describe('install blockers and warnings', () => {
  it('names the project whose database blocks the backup', () => {
    const progress: VersionInstallProgress = {
      version: '0.2.50',
      phase: 'failed',
      failure: 'project-database-busy',
      blockedWorkspace: '/Users/me/project',
    }
    const result: VersionInstallResult = { ok: false, failure: 'project-database-busy', blockedWorkspace: '/Users/me/project' }
    expect(progress.blockedWorkspace).toBe(result.blockedWorkspace)
    expectTypeOf<'project-database-busy'>().toMatchTypeOf<VersionInstallFailure>()
    expectTypeOf<VersionInstallProgress['blockedWorkspace']>().toEqualTypeOf<string | undefined>()
    expectTypeOf<VersionInstallResult['blockedWorkspace']>().toEqualTypeOf<string | undefined>()
  })

  it('reports a synced backup location without failing the list', () => {
    const list: CatalogListResult = { ok: true, currentVersion: '0.2.55', platform: 'mac-arm64', backupInSyncedFolder: true }
    expect(list.ok).toBe(true)
    expectTypeOf<CatalogListResult['backupInSyncedFolder']>().toEqualTypeOf<boolean | undefined>()
  })
})

describe('pending update', () => {
  it('has its own failure for a downloaded update set to install on quit', () => {
    expectTypeOf<'update-pending'>().toMatchTypeOf<VersionInstallFailure>()
    const result: VersionInstallResult = { ok: false, failure: 'update-pending' }
    expect(result.failure).toBe('update-pending')
  })
})
