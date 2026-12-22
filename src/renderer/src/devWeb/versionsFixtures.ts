// Dev-only sample data for Settings → Updates → Install another version in the
// web mode (navide-dev-web): there is no main process to read the release
// catalog, back up or switch versions, so the section would show nothing to
// look at or screenshot. Imported only by devWebShim.ts, which the dev server
// injects when NAVIDE_DEV_WEB=1; no build contains it
// (scripts/check-no-dev-web.mjs). Every version, date and path is made up and
// every URL is under example.invalid.
//
// Pick a scenario with ?navide_dev_web_versions=<name> on the dev web URL:
//   list                  the list: green, yellow, red, manual and missing rows
//   progress              a download at 40%
//   failed-update-pending an install refused because an update is waiting
//   failed-db-busy        an install refused because a project database is busy
//   skipped-cloud         an install under way that left out a cloud-only project
//   last-failure          the last switch did not finish
//   reattach              back from a separate-data version: offer to reattach
// Without the parameter, versions stays unsupported like any other desktop call.

import type {
  CatalogAsset,
  CatalogGrade,
  CatalogListResult,
  CatalogRelease,
  DataReattachState,
  ImpactCode,
  VersionInstallProgress,
  VersionsBridge,
} from '../../../shared/releaseCatalog'

export const VERSIONS_SCENARIOS = [
  'list',
  'progress',
  'failed-update-pending',
  'failed-db-busy',
  'skipped-cloud',
  'last-failure',
  'reattach',
] as const
export type VersionsScenario = (typeof VERSIONS_SCENARIOS)[number]

const CURRENT = '0.2.55'

function asset(fileName: string, install: CatalogAsset['install'] = 'auto'): CatalogAsset {
  return {
    fileName,
    url: `https://downloads.example.invalid/${fileName}`,
    githubUrl: `https://github.example.invalid/${fileName}`,
    sha512: 'sample',
    size: 150_000_000,
    install,
  }
}

function release(
  version: string,
  publishedAt: string,
  grade: CatalogGrade,
  impacts: ImpactCode[] = [],
  shape: 'auto' | 'manual' | 'none' = 'auto',
): CatalogRelease {
  const assets: CatalogRelease['assets'] = {}
  if (shape === 'auto') assets['mac-arm64'] = asset(`Navide-${version}-arm64.zip`)
  if (shape === 'manual') assets['mac-arm64'] = asset(`Navide-${version}-arm64.dmg`, 'manual')
  assets['linux-appimage'] = asset(`Navide-${version}.AppImage`)
  return { version, publishedAt, prerelease: false, grade, impacts, assets }
}

const RELEASES: CatalogRelease[] = [
  release('0.2.55', '2026-12-10T08:00:00Z', 'yellow', ['relogin-other-clis', 'unbind-group-channels']),
  release('0.2.54', '2026-12-07T00:54:00Z', 'yellow', ['relogin-other-clis', 'unbind-group-channels']),
  release('0.2.53', '2026-12-04T12:35:00Z', 'yellow', ['finished-schedules-may-rerun', 'relogin-other-clis', 'unbind-group-channels']),
  release('0.2.50', '2026-11-28T09:43:00Z', 'yellow', ['relogin-claude', 'finished-schedules-may-rerun', 'relogin-other-clis', 'unbind-group-channels']),
  release('0.2.40', '2026-11-12T01:28:00Z', 'red', ['separate-data', 'relogin-claude']),
  release('0.2.31', '2026-10-24T10:00:00Z', 'red', ['separate-data'], 'none'),
  release('0.2.13', '2026-09-30T10:00:00Z', 'red', ['separate-data']),
  release('0.1.49', '2026-08-15T10:00:00Z', 'red', ['separate-data', 'manual-install'], 'manual'),
  release('0.1.40', '2026-08-01T10:00:00Z', 'red', ['separate-data', 'manual-install'], 'manual'),
  release('0.1.30', '2026-07-15T10:00:00Z', 'red', ['separate-data', 'manual-install'], 'manual'),
  release('0.1.20', '2026-07-01T10:00:00Z', 'red', ['separate-data', 'manual-install'], 'manual'),
  release('0.1.10', '2026-06-15T10:00:00Z', 'red', ['separate-data', 'manual-install'], 'manual'),
]

const LISTING: CatalogListResult = {
  ok: true,
  catalog: { schemaVersion: 1, generatedAt: '2026-12-10T09:00:00Z', releases: RELEASES },
  source: 'site',
  currentVersion: CURRENT,
  platform: 'mac-arm64',
  installShape: { mode: 'auto' },
}

/** What onInstallProgress reports shortly after the page subscribes. */
const PROGRESS: Partial<Record<VersionsScenario, VersionInstallProgress>> = {
  progress: { version: '0.2.54', phase: 'downloading', percent: 40 },
  'failed-update-pending': { version: '0.2.54', phase: 'failed', failure: 'update-pending' },
  'failed-db-busy': {
    version: '0.2.54',
    phase: 'failed',
    failure: 'project-database-busy',
    blockedWorkspace: '/Users/demo/code/shop-app',
  },
  'skipped-cloud': { version: '0.2.54', phase: 'installing', skippedProjects: ['/Users/demo/Drive/ssh-tool'] },
}

function reattachState(scenario: VersionsScenario): DataReattachState {
  if (scenario === 'reattach') return { available: true, promptDismissed: false, separatedVersion: '0.2.13' }
  if (scenario === 'last-failure') {
    return {
      available: false,
      promptDismissed: false,
      lastSwitchFailure: { version: '0.2.40', failure: 'checksum-mismatch', at: '2026-12-10T08:30:00Z', kind: 'switch', dataAside: false },
    }
  }
  return { available: false, promptDismissed: false }
}

export function versionsScenarioOf(search: string): VersionsScenario | null {
  const name = new URLSearchParams(search).get('navide_dev_web_versions')
  return (VERSIONS_SCENARIOS as readonly string[]).includes(name ?? '') ? (name as VersionsScenario) : null
}

/** A versions bridge that answers from the sample data; installs never start. */
export function createVersionsFixture(scenario: VersionsScenario): VersionsBridge {
  let state = reattachState(scenario)
  const reattachListeners = new Set<(s: DataReattachState) => void>()
  return {
    list: async () => structuredClone(LISTING),
    // Stays pending, as an install in progress would.
    install: () => new Promise(() => {}),
    cancelInstall: async () => ({ ok: true }),
    onInstallProgress: (cb) => {
      const progress = PROGRESS[scenario]
      const timer = progress ? setTimeout(() => cb(structuredClone(progress)), 300) : undefined
      return () => clearTimeout(timer)
    },
    openBackupFolder: async () => ({ ok: true }),
    getReattachState: async () => structuredClone(state),
    reattachData: async () => ({ ok: true }),
    dismissReattachPrompt: async () => {
      state = { ...state, promptDismissed: true }
      reattachListeners.forEach((cb) => cb(structuredClone(state)))
    },
    onReattachStateChanged: (cb) => {
      reattachListeners.add(cb)
      return () => reattachListeners.delete(cb)
    },
  }
}
