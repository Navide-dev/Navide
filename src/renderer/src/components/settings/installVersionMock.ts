import type {
  CatalogAsset,
  CatalogPlatform,
  CatalogRelease,
  DataReattachState,
  ImpactCode,
  VersionInstallProgress,
  VersionsBridge,
} from '../../../../shared/releaseCatalog'

/**
 * Stand-in for window.agentTeam.versions until the main-process side lands.
 * It serves a catalog shaped like the real one (grades and boundaries from the
 * 0.2.55 proposal) and walks an install through its phases on timers, so the
 * section can be built and looked at. Remove once the preload bridge exists.
 */

const FAKE_SHA512 = `${'A'.repeat(86)}==`

function asset(fileName: string, install: CatalogAsset['install'] = 'auto'): CatalogAsset {
  return {
    fileName,
    url: `https://example.invalid/releases/${fileName}`,
    githubUrl: `https://example.invalid/github/${fileName}`,
    sha512: FAKE_SHA512,
    size: 180_000_000,
    install,
  }
}

function assetsFor(version: string): Partial<Record<CatalogPlatform, CatalogAsset>> {
  const [, minor, patch] = version.split('.').map(Number)
  const macManual = minor === 1 && patch < 50
  const assets: Partial<Record<CatalogPlatform, CatalogAsset>> = {
    'mac-arm64': asset(`Navide-${version}-arm64.zip`, macManual ? 'manual' : 'auto'),
  }
  if (minor === 2 && patch >= 2) {
    assets['win-x64'] = asset(`Navide-${version}-win-x64.exe`)
    assets['linux-appimage'] = asset(`Navide-${version}-x86_64.AppImage`)
    assets['linux-deb'] = asset(`Navide-${version}-amd64.deb`, 'manual')
  }
  if (minor === 2 && patch >= 3) assets['win-arm64'] = asset(`Navide-${version}-win-arm64.exe`)
  return assets
}

function gradeFor(version: string): Pick<CatalogRelease, 'grade' | 'impacts'> {
  const [, minor, patch] = version.split('.').map(Number)
  if (minor === 2 && patch >= 54) return { grade: 'green', impacts: [] }
  if (minor === 2 && patch >= 14) {
    const impacts: ImpactCode[] = []
    if (patch <= 50) impacts.push('relogin-claude')
    impacts.push('finished-schedules-may-rerun')
    return { grade: 'yellow', impacts }
  }
  const impacts: ImpactCode[] = ['separate-data']
  if (minor === 1 && patch < 50) impacts.push('manual-install')
  return { grade: 'red', impacts }
}

function fakeReleases(): CatalogRelease[] {
  const versions: string[] = []
  for (let p = 54; p >= 0; p--) versions.push(`0.2.${p}`)
  for (let p = 99; p >= 40; p--) versions.push(`0.1.${p}`)
  const day = 86_400_000
  const newest = Date.parse('2026-12-06T08:00:00Z')
  return versions.slice(0, 109).map((version, index) => ({
    version,
    publishedAt: new Date(newest - index * 2 * day).toISOString(),
    prerelease: version.startsWith('0.1.4'),
    ...gradeFor(version),
    assets: assetsFor(version),
  }))
}

export function createMockVersionsBridge(): VersionsBridge {
  const listeners = new Set<(progress: VersionInstallProgress) => void>()
  let timers: ReturnType<typeof setTimeout>[] = []
  const emit = (progress: VersionInstallProgress): void => listeners.forEach((cb) => cb(progress))
  const reattach: DataReattachState = { available: false, promptDismissed: false }

  return {
    list: async () => ({
      ok: true,
      catalog: { schemaVersion: 1, generatedAt: new Date().toISOString(), releases: fakeReleases() },
      source: 'site',
      currentVersion: '0.2.55',
      platform: 'mac-arm64',
    }),
    install: async ({ version }) => {
      const release = fakeReleases().find((r) => r.version === version)
      const manual = release?.assets['mac-arm64']?.install === 'manual'
      const steps: VersionInstallProgress[] = [
        { version, phase: 'backing-up' },
        ...[0, 25, 50, 75, 100].map((percent) => ({ version, phase: 'downloading' as const, percent })),
        { version, phase: 'verifying' },
        manual ? { version, phase: 'revealed' } : { version, phase: 'installing' },
      ]
      timers = steps.map((step, index) => setTimeout(() => emit(step), (index + 1) * 600))
      return manual ? { ok: true, revealedPath: `~/Downloads/Navide-${version}-arm64.zip` } : { ok: true }
    },
    cancelInstall: async () => {
      timers.forEach(clearTimeout)
      timers = []
      return { ok: true }
    },
    onInstallProgress: (cb) => {
      listeners.add(cb)
      return () => listeners.delete(cb)
    },
    openBackupFolder: async () => ({ ok: true }),
    getReattachState: async () => reattach,
    reattachData: async () => ({ ok: true }),
    dismissReattachPrompt: async () => {},
    onReattachStateChanged: () => () => {},
  }
}
