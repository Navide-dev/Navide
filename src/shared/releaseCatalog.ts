/**
 * The release catalog: every published App version, how safe it is to switch
 * to from current data, and where each platform's installer lives.
 *
 * The catalog is generated at release time and published next to the
 * installers, so an App reads the boundaries known *today* rather than the
 * ones it shipped with. That is why the parser here is lenient about what it
 * does not recognise (new impact codes, new platforms) and strict about what
 * it must trust (checksums, versions, and URLs pinned to the two official
 * download locations).
 */

/** Bump only on a breaking change; additive fields keep the same version. */
export const RELEASE_CATALOG_SCHEMA_VERSION = 1

export const RELEASE_CATALOG_FILE = 'release-catalog.json'
/** Primary source: the download site's copy of the newest release's catalog. */
export const RELEASE_CATALOG_URL = `https://dl.navide.dev/releases/latest/${RELEASE_CATALOG_FILE}`
/** Fallback: the same file attached to the newest GitHub release. */
export const RELEASE_CATALOG_GITHUB_URL = `https://github.com/Navide-dev/Navide/releases/latest/download/${RELEASE_CATALOG_FILE}`

/**
 * green: use current data as-is. yellow: use current data, show the impacts.
 * red: warn, require an explicit acknowledgement, run on separate data.
 */
export type CatalogGrade = 'green' | 'yellow' | 'red'
export const CATALOG_GRADES: readonly CatalogGrade[] = ['green', 'yellow', 'red']

/**
 * What switching to a version means for the user. Codes, not text: the UI
 * owns the wording and its translations. A code this App does not know is
 * dropped by the parser, so a newer catalog never breaks an older App.
 */
export type ImpactCode =
  /** Claude accounts may show as signed out or point at the wrong account. */
  | 'relogin-claude'
  /** Schedules that already ended may run again. */
  | 'finished-schedules-may-rerun'
  /** Codex, Gemini and other non-Claude CLI accounts need a new sign-in. */
  | 'relogin-other-clis'
  /** Group chat connections must be disconnected before switching. */
  | 'unbind-group-channels'
  /** Conversations of some MiniMax Code panes on an API key are deleted for good. */
  | 'minimax-chats-deleted'
  /** Claude panes on a subscription may move to the key used for new panes, billed by usage. */
  | 'claude-panes-to-api-key'
  /** Runs on a separate data folder; current data is kept untouched. */
  | 'separate-data'
  /** Cannot be installed in one click; the installer is downloaded instead. */
  | 'manual-install'
export const IMPACT_CODES: readonly ImpactCode[] = [
  'relogin-claude',
  'finished-schedules-may-rerun',
  'relogin-other-clis',
  'unbind-group-channels',
  'minimax-chats-deleted',
  'claude-panes-to-api-key',
  'separate-data',
  'manual-install',
]

export type CatalogPlatform = 'mac-arm64' | 'win-x64' | 'win-arm64' | 'linux-appimage' | 'linux-deb'
export const CATALOG_PLATFORMS: readonly CatalogPlatform[] = [
  'mac-arm64',
  'win-x64',
  'win-arm64',
  'linux-appimage',
  'linux-deb',
]

/** auto: download, verify and install in one click. manual: download, verify, reveal. */
export type CatalogInstallMode = 'auto' | 'manual'

export interface CatalogAsset {
  /** Bare file name, e.g. Navide-0.2.54-arm64.zip. */
  fileName: string
  /** Download-site URL (primary). */
  url: string
  /** GitHub release asset URL (fallback). */
  githubUrl: string
  /** Base64 sha512, as electron-builder writes it in latest*.yml. */
  sha512: string
  /** Bytes. */
  size: number
  install: CatalogInstallMode
}

export interface CatalogRelease {
  /** Without the leading "v", e.g. 0.2.54. */
  version: string
  /** ISO 8601 publish time from the GitHub release. */
  publishedAt: string
  prerelease: boolean
  grade: CatalogGrade
  impacts: ImpactCode[]
  /** A platform without an entry has no installer for this version. */
  assets: Partial<Record<CatalogPlatform, CatalogAsset>>
}

export interface ReleaseCatalog {
  schemaVersion: number
  /** ISO 8601 time the catalog was generated. */
  generatedAt: string
  /** Newest first. */
  releases: CatalogRelease[]
}

// ---------------------------------------------------------------------------
// Parsing and validation
// ---------------------------------------------------------------------------

export type CatalogParseError = 'invalid-json' | 'invalid-shape' | 'unsupported-schema'

export type CatalogParseResult =
  | { ok: true; catalog: ReleaseCatalog; warnings: string[] }
  | { ok: false; error: CatalogParseError; detail: string }

const VERSION_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/
// 64 bytes base64-encoded: 86 significant characters plus "==".
const SHA512_B64_RE = /^[A-Za-z0-9+/]{86}==$/
const FILE_NAME_RE = /^[A-Za-z0-9._-]+$/

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function isIsoTime(value: unknown): value is string {
  return typeof value === 'string' && value.length >= 10 && !Number.isNaN(Date.parse(value))
}

/** The only download-site URL an installer of this version may have. */
export function catalogSiteUrl(version: string, fileName: string): string {
  return `https://dl.navide.dev/releases/v${version}/${fileName}`
}

/** The only GitHub URL an installer of this version may have. */
export function catalogGithubUrl(version: string, fileName: string): string {
  return `https://github.com/Navide-dev/Navide/releases/download/v${version}/${fileName}`
}

export function isCatalogVersion(value: unknown): value is string {
  return typeof value === 'string' && VERSION_RE.test(value)
}

/**
 * Semver precedence for catalog versions: numeric core, then a release sorts
 * above any of its pre-releases. Returns <0, 0 or >0 like a sort comparator.
 */
export function compareCatalogVersions(a: string, b: string): number {
  const [coreA, preA] = splitVersion(a)
  const [coreB, preB] = splitVersion(b)
  for (let i = 0; i < 3; i++) {
    const diff = (coreA[i] ?? 0) - (coreB[i] ?? 0)
    if (diff !== 0) return diff
  }
  if (preA === preB) return 0
  if (preA === null) return 1
  if (preB === null) return -1
  return preA < preB ? -1 : 1
}

function splitVersion(version: string): [number[], string | null] {
  const dash = version.indexOf('-')
  const core = dash === -1 ? version : version.slice(0, dash)
  const pre = dash === -1 ? null : version.slice(dash + 1)
  return [core.split('.').map((part) => Number.parseInt(part, 10)), pre]
}

function parseAsset(version: string, value: unknown): CatalogAsset | string {
  if (!isRecord(value)) return 'not an object'
  const { fileName, url, githubUrl, sha512, size, install } = value
  if (typeof fileName !== 'string' || !FILE_NAME_RE.test(fileName)) return 'bad fileName'
  // Pinned exactly, not just checked for https: a catalog row must not be
  // able to send the installer download to any other host or file.
  if (url !== catalogSiteUrl(version, fileName)) return 'bad url'
  if (githubUrl !== catalogGithubUrl(version, fileName)) return 'bad githubUrl'
  if (typeof sha512 !== 'string' || !SHA512_B64_RE.test(sha512)) return 'bad sha512'
  if (typeof size !== 'number' || !Number.isSafeInteger(size) || size <= 0) return 'bad size'
  if (install !== 'auto' && install !== 'manual') return 'bad install'
  return { fileName, url, githubUrl, sha512, size, install }
}

function parseRelease(value: unknown, warnings: string[]): CatalogRelease | string {
  if (!isRecord(value)) return 'not an object'
  const { version, publishedAt, prerelease, grade, impacts, assets } = value
  if (!isCatalogVersion(version)) return 'bad version'
  if (!isIsoTime(publishedAt)) return `${version}: bad publishedAt`
  if (typeof prerelease !== 'boolean') return `${version}: bad prerelease`
  if (!Array.isArray(impacts)) return `${version}: bad impacts`
  if (!isRecord(assets)) return `${version}: bad assets`

  // An unknown grade comes from a newer catalog; treat it as the most cautious
  // one rather than hiding the version.
  let parsedGrade: CatalogGrade
  if ((CATALOG_GRADES as readonly unknown[]).includes(grade)) {
    parsedGrade = grade as CatalogGrade
  } else {
    warnings.push(`${version}: unknown grade ${String(grade)}, treated as red`)
    parsedGrade = 'red'
  }

  const parsedImpacts: ImpactCode[] = []
  for (const code of impacts) {
    if ((IMPACT_CODES as readonly unknown[]).includes(code)) {
      if (!parsedImpacts.includes(code as ImpactCode)) parsedImpacts.push(code as ImpactCode)
    } else {
      warnings.push(`${version}: unknown impact ${String(code)} dropped`)
    }
  }

  const parsedAssets: Partial<Record<CatalogPlatform, CatalogAsset>> = {}
  for (const [platform, raw] of Object.entries(assets)) {
    if (!(CATALOG_PLATFORMS as readonly string[]).includes(platform)) {
      warnings.push(`${version}: unknown platform ${platform} dropped`)
      continue
    }
    const asset = parseAsset(version, raw)
    if (typeof asset === 'string') {
      // A platform with a bad entry is offered as "not available" rather than
      // risking a download we cannot verify.
      warnings.push(`${version} ${platform}: ${asset}, dropped`)
      continue
    }
    parsedAssets[platform as CatalogPlatform] = asset
  }

  return {
    version,
    publishedAt,
    prerelease,
    grade: parsedGrade,
    impacts: parsedImpacts,
    assets: parsedAssets,
  }
}

/**
 * Validate a catalog. A malformed top level fails the whole catalog; a
 * malformed release or asset is dropped with a warning so one bad row cannot
 * hide every other version. Releases come back sorted newest first.
 */
export function parseReleaseCatalog(input: unknown): CatalogParseResult {
  let value = input
  if (typeof input === 'string') {
    try {
      value = JSON.parse(input)
    } catch (error) {
      return { ok: false, error: 'invalid-json', detail: (error as Error).message }
    }
  }
  if (!isRecord(value)) return { ok: false, error: 'invalid-shape', detail: 'catalog is not an object' }
  const { schemaVersion, generatedAt, releases } = value
  if (typeof schemaVersion !== 'number' || !Number.isSafeInteger(schemaVersion) || schemaVersion < 1) {
    return { ok: false, error: 'invalid-shape', detail: 'bad schemaVersion' }
  }
  if (schemaVersion > RELEASE_CATALOG_SCHEMA_VERSION) {
    return { ok: false, error: 'unsupported-schema', detail: `schemaVersion ${schemaVersion}` }
  }
  if (!isIsoTime(generatedAt)) return { ok: false, error: 'invalid-shape', detail: 'bad generatedAt' }
  if (!Array.isArray(releases)) return { ok: false, error: 'invalid-shape', detail: 'releases is not an array' }

  const warnings: string[] = []
  const seen = new Set<string>()
  const parsed: CatalogRelease[] = []
  releases.forEach((raw, index) => {
    const release = parseRelease(raw, warnings)
    if (typeof release === 'string') {
      warnings.push(`release #${index}: ${release}, dropped`)
      return
    }
    if (seen.has(release.version)) {
      warnings.push(`${release.version}: duplicate, dropped`)
      return
    }
    seen.add(release.version)
    parsed.push(release)
  })
  parsed.sort((a, b) => compareCatalogVersions(b.version, a.version))

  return { ok: true, catalog: { schemaVersion, generatedAt, releases: parsed }, warnings }
}

/**
 * The catalog platform the running App installs from. Linux defaults to the
 * AppImage: it is the build that can replace itself in one click.
 */
export function catalogPlatformFor(platform: string, arch: string): CatalogPlatform | null {
  if (platform === 'darwin') return arch === 'arm64' ? 'mac-arm64' : null
  if (platform === 'win32') {
    if (arch === 'x64') return 'win-x64'
    if (arch === 'arm64') return 'win-arm64'
    return null
  }
  if (platform === 'linux') return arch === 'x64' ? 'linux-appimage' : null
  return null
}

// ---------------------------------------------------------------------------
// Preload bridge: window.agentTeam.versions
// ---------------------------------------------------------------------------

export const RELEASE_CATALOG_IPC = {
  list: 'versions:list',
  install: 'versions:install',
  cancelInstall: 'versions:cancel-install',
  installProgress: 'versions:install-progress',
  openBackupFolder: 'versions:open-backup-folder',
  getReattachState: 'versions:get-reattach-state',
  reattachData: 'versions:reattach-data',
  dismissReattachPrompt: 'versions:dismiss-reattach-prompt',
  /** main -> every window: DataReattachState after it changed. */
  reattachStateChanged: 'versions:reattach-state-changed',
} as const

export type CatalogSource = 'site' | 'github' | 'cache'

export type CatalogListError = 'network' | CatalogParseError

/**
 * Why this machine cannot replace itself in one click: a .deb install, a Linux
 * build not started from its AppImage, a dev run, or a macOS bundle without a
 * readable signature.
 */
export type ManualInstallReason = 'deb' | 'not-appimage' | 'not-packaged' | 'unsigned'

/** How every version installs on this machine; 'manual' overrides a row's own 'auto'. */
export type CatalogInstallShape = { mode: 'auto' } | { mode: 'manual'; reason: ManualInstallReason }

export interface CatalogListResult {
  ok: boolean
  catalog?: ReleaseCatalog
  /** Where the catalog came from; 'cache' means both sources failed. */
  source?: CatalogSource
  /** The running App's version. */
  currentVersion: string
  /** This machine's catalog platform; null when no installer can ever match. */
  platform: CatalogPlatform | null
  /**
   * The data folder or the backup location sits in a synced folder (iCloud,
   * OneDrive, Dropbox and the like). The UI warns; it does not block installs.
   */
  backupInSyncedFolder?: boolean
  installShape?: CatalogInstallShape
  error?: CatalogListError
  message?: string
}

export interface VersionInstallRequest {
  version: string
  /**
   * The user ticked "I understand" in the red-grade dialog. Main refuses a
   * red version without it, so the gate does not live only in the UI.
   */
  acknowledgedRisk?: boolean
  /**
   * Projects whose database could not be backed up and that the user chose to
   * switch without. Main honours only projects in the recent list.
   */
  skipProjects?: string[]
}

export type VersionInstallPhase =
  | 'backing-up'
  | 'downloading'
  | 'verifying'
  | 'separating-data'
  | 'installing'
  /** Manual installs end here: the verified installer is shown in the file manager. */
  | 'revealed'
  | 'restarting'
  | 'failed'
  | 'cancelled'

export type VersionInstallFailure =
  | 'busy'
  /**
   * A regular update is downloaded and set to install on quit; switching now
   * would race it.
   */
  | 'update-pending'
  | 'unknown-version'
  | 'no-installer-for-platform'
  | 'not-acknowledged'
  | 'insufficient-space'
  | 'backup-failed'
  /**
   * A project database still has a journal left by a crash, so no consistent
   * read-only snapshot can be taken; blockedWorkspace names the project.
   */
  | 'project-database-busy'
  | 'download-failed'
  | 'checksum-mismatch'
  | 'separate-data-failed'
  | 'install-failed'

export interface VersionInstallProgress {
  version: string
  phase: VersionInstallPhase
  /** 0–100 within the current phase, when the phase can measure it. */
  percent?: number
  transferredBytes?: number
  totalBytes?: number
  /** Set when phase is 'failed'. */
  failure?: VersionInstallFailure
  /** With 'project-database-busy': the project's path. */
  blockedWorkspace?: string
  /** Projects left out of the backup because their data is only in the cloud. */
  skippedProjects?: string[]
  /** Diagnostic text for the failure; not shown verbatim to the user. */
  message?: string
}

export interface VersionInstallResult {
  ok: boolean
  /** Manual installs: where the verified installer was saved. */
  revealedPath?: string
  failure?: VersionInstallFailure
  /** With 'project-database-busy': the project's path. */
  blockedWorkspace?: string
  /** Projects left out of the backup because their data is only in the cloud. */
  skippedProjects?: string[]
  message?: string
}

export interface DataReattachState {
  /** The App is running on separate data and the original can be reattached. */
  available: boolean
  /**
   * "Later" was pressed in some window during this launch. Kept in memory by
   * main only, so the prompt comes back on the next launch.
   */
  promptDismissed: boolean
  /** The version that ran on separate data, e.g. 0.2.13. */
  separatedVersion?: string
  /** ISO 8601 time the original data was moved aside. */
  separatedAt?: string
  /**
   * The last switch to a version that failed after the App had started
   * changing things (moving data aside or installing), kept by main so the
   * settings page can show why on the next launch.
   */
  lastSwitchFailure?: SwitchFailureRecord
  /** A reattach is scheduled and the App is about to quit for it; no second one starts. */
  reattachPending?: boolean
}

export interface SwitchFailureRecord {
  version: string
  /** What failed: switching to `version`, or reattaching the original data. */
  kind?: 'switch' | 'reattach'
  /**
   * Some of the original data is still set aside (an undo did not finish, or
   * the reattach did not), so it is not "unchanged"; reattach brings it back.
   */
  dataAside?: boolean
  failure: VersionInstallFailure
  /** ISO 8601 time of the failure. */
  at: string
}

export interface DataReattachResult {
  ok: boolean
  /** Where the separate-data period's files were kept after reattaching. */
  keptSeparatePath?: string
  error?: string
}

export interface VersionsBridge {
  list: (options?: { refresh?: boolean }) => Promise<CatalogListResult>
  install: (request: VersionInstallRequest) => Promise<VersionInstallResult>
  cancelInstall: () => Promise<{ ok: boolean }>
  onInstallProgress: (cb: (progress: VersionInstallProgress) => void) => () => void
  openBackupFolder: () => Promise<{ ok: boolean; error?: string }>
  getReattachState: () => Promise<DataReattachState>
  reattachData: () => Promise<DataReattachResult>
  /** "Later": hides the prompt in every window for the rest of this launch. */
  dismissReattachPrompt: () => Promise<void>
  onReattachStateChanged: (cb: (state: DataReattachState) => void) => () => void
}
