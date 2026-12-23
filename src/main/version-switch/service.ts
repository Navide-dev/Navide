import { copyFileSync, mkdirSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import {
  compareCatalogVersions,
  type CatalogInstallShape,
  type CatalogListResult,
  type CatalogPlatform,
  type ManualInstallReason,
  type DataReattachResult,
  type DataReattachState,
  type ReleaseCatalog,
  type VersionInstallFailure,
  type VersionInstallProgress,
  type VersionInstallRequest,
  type VersionInstallResult,
} from '../../shared/releaseCatalog'
import { holdAutoDownload, restoreAutoDownloadIfReturned } from './auto-download-hold'
import { backupRootFor, createVersionSwitchBackup, pruneVersionSwitchBackups } from './backup'
import { loadReleaseCatalog, type FetchText } from './catalog-source'
import { downloadVerifiedInstaller, type FetchStream } from './download'
import { reconcileSwitchOutcome } from './reconcile'
import { planReattach, planSeparation } from './separate-data'
import { readSwitchRecord, switchRecordPathFor, updateSwitchRecord } from './switch-record'
import type { InstallStep, ScriptJob } from './switch-script'

/**
 * "Install another version", end to end: list, back up, download and verify,
 * then hand the rest to the post-quit script and quit. Electron-free; the IPC
 * layer (ipc.ts) supplies the platform pieces.
 */

/** How the running App was installed, which decides how another version can replace it. */
export type InstallShape =
  | { type: 'mac-bundle'; bundlePath: string; teamId: string }
  | { type: 'nsis' }
  | { type: 'appimage'; target: string }
  /** dev runs, .deb installs: installers are only downloaded and shown. */
  | { type: 'none'; reason: ManualInstallReason }

export interface VersionSwitchDeps {
  currentVersion: string
  platform: CatalogPlatform | null
  env: Record<string, string | undefined>
  dataDir: string
  userDataDir: string
  cliProfilesDir: string
  /** Small login files outside the profiles dir, e.g. ~/.claude.json. */
  extraLoginFiles: string[]
  /** userData/updater-settings.json */
  updaterSettingsFile: string
  /** Private (0700) folder for installers until they run; emptied at every start. */
  downloadDir: string
  /** Where an installer the user runs by hand is copied once verified, e.g. ~/Downloads/Navide. */
  manualDownloadDir: string
  catalogCachePath: string
  listWorkspaces: () => Promise<string[]>
  /** True when the file's content is only in the cloud; checked without reading it. */
  isCloudOnly?: (path: string) => boolean
  fetchText: FetchText
  fetchStream: FetchStream
  freeBytes?: (path: string) => number
  installShape: InstallShape
  appPid: number
  relaunchArgv: string[]
  /** Writes the script for this job and starts it detached. */
  launchScript: (job: ScriptJob) => void
  quitApp: () => void
  /** A regular update is staged to install on quit; it would race the switch. */
  updateStagedForQuit: () => boolean
  /** Stop arming quit-time installs for the switch; false when one is already armed. */
  holdQuitInstall: () => boolean
  /** The switch did not start after all. */
  releaseQuitInstall: () => void
  /** True when the data dir or the backups sit in a synced folder. */
  inSyncedFolder: (path: string) => boolean
  revealFile: (path: string) => void
  openFolder: (path: string) => Promise<string>
  emitProgress: (progress: VersionInstallProgress) => void
  emitReattachState: (state: DataReattachState) => void
  now: () => Date
  newJobId: () => string
}

export interface VersionSwitchService {
  startup: () => void
  list: (options?: { refresh?: boolean }) => Promise<CatalogListResult>
  install: (request: VersionInstallRequest) => Promise<VersionInstallResult>
  cancelInstall: () => { ok: boolean }
  openBackupFolder: () => Promise<{ ok: boolean; error?: string }>
  getReattachState: () => DataReattachState
  dismissReattachPrompt: () => void
  /** Resolves once the reattach is scheduled; `afterReply` then broadcasts and quits. */
  reattachData: () => { result: DataReattachResult; afterReply: () => void }
}

const WAIT_FOR_EXIT_SECONDS = 120
/** The first version that settles a switch at start (reconcile). */
const FIRST_SWITCH_AWARE_VERSION = '0.2.55'

function stampOf(date: Date): string {
  return date.toISOString().replace(/[-:]/g, '').replace(/\.\d+Z$/, 'Z')
}

export function createVersionSwitchService(deps: VersionSwitchDeps): VersionSwitchService {
  const recordPath = switchRecordPathFor(deps.dataDir)
  const outcomePath = recordPath.replace(/\.json$/, '-outcome.json')
  const backupRoot = backupRootFor(deps.dataDir)
  let catalog: ReleaseCatalog | null = null
  let busy = false
  let controller: AbortController | null = null
  let promptDismissed = false

  const reattachState = (): DataReattachState => {
    const record = readSwitchRecord(recordPath)
    const separated = record.separated
    const state: DataReattachState = {
      available: Boolean(separated && separated.version !== deps.currentVersion),
      promptDismissed,
    }
    if (record.pendingJob?.kind === 'reattach') state.reattachPending = true
    if (separated) {
      state.separatedVersion = separated.version
      state.separatedAt = separated.at
    }
    if (record.lastSwitchFailure) state.lastSwitchFailure = record.lastSwitchFailure
    return state
  }

  const list = async (options: { refresh?: boolean } = {}): Promise<CatalogListResult> => {
    const base = {
      currentVersion: deps.currentVersion,
      platform: deps.platform,
      backupInSyncedFolder: deps.inSyncedFolder(deps.dataDir) || deps.inSyncedFolder(backupRoot),
      installShape: listShapeOf(deps.installShape),
    }
    if (catalog && !options.refresh) return { ok: true, catalog, source: 'site', ...base }
    const loaded = await loadReleaseCatalog({
      env: deps.env,
      fetchText: deps.fetchText,
      cachePath: deps.catalogCachePath,
    })
    if (loaded.catalog) catalog = loaded.catalog
    return { ...loaded, ...base }
  }

  const install = async (request: VersionInstallRequest): Promise<VersionInstallResult> => {
    const version = request.version
    // Projects left out of the backup because their data is only in the cloud.
    let cloudOnly: string[] = []
    const progress = (p: Omit<VersionInstallProgress, 'version'>): void =>
      deps.emitProgress({ version, ...(cloudOnly.length > 0 ? { skippedProjects: cloudOnly } : {}), ...p })
    const failed = (failure: VersionInstallFailure, message?: string, extra: Partial<VersionInstallResult> = {}): VersionInstallResult => {
      progress({ phase: 'failed', failure, message, blockedWorkspace: extra.blockedWorkspace })
      return { ok: false, failure, message, ...extra }
    }

    // A reattach scheduled for the coming quit counts as a switch in progress.
    if (busy || readSwitchRecord(recordPath).pendingJob) return { ok: false, failure: 'busy' }
    busy = true
    controller = new AbortController()
    const signal = controller.signal
    // Downloads stop on the signal by themselves; the steps around them check it here.
    const cancelled = (): VersionInstallResult => {
      progress({ phase: 'cancelled' })
      return { ok: false, message: 'cancelled' }
    }
    try {
      if (!catalog) await list()
      const release = catalog?.releases.find((r) => r.version === version)
      if (!release || version === deps.currentVersion) return failed('unknown-version')
      const asset = deps.platform ? release.assets[deps.platform] : undefined
      if (!asset) return failed('no-installer-for-platform')
      if (release.grade === 'red' && request.acknowledgedRisk !== true) return failed('not-acknowledged')
      const manual = asset.install === 'manual' || deps.installShape.type === 'none'
      if (!manual && deps.updateStagedForQuit()) return failed('update-pending')

      // Manual installs too: the version installed by hand opens the current
      // data as it is, so the backup is the way back.
      {
        progress({ phase: 'backing-up' })
        const workspaces = await deps.listWorkspaces()
        // Reading a cloud-only database would download it, and it may not be reachable.
        cloudOnly = workspaces.filter((w) => deps.isCloudOnly?.(join(w, '.agent-team', 'navide.db')) === true)
        const skipped = workspaces.filter((w) => cloudOnly.includes(w) || request.skipProjects?.includes(w))
        const backup = await createVersionSwitchBackup({
          sources: {
            dataDir: deps.dataDir,
            userDataDir: deps.userDataDir,
            workspaceDirs: workspaces.filter((w) => !skipped.includes(w)),
            loginRoots: [deps.cliProfilesDir, ...deps.extraLoginFiles],
          },
          backupRoot,
          fromVersion: deps.currentVersion,
          toVersion: version,
          now: deps.now(),
          extraBytes: asset.size,
          skippedProjects: skipped,
          freeBytes: deps.freeBytes,
        })
        if (!backup.ok) {
          if (backup.code === 'insufficient-space') return failed('insufficient-space')
          if (backup.workspace) return failed('project-database-busy', backup.message, { blockedWorkspace: backup.workspace })
          return failed('backup-failed', backup.message)
        }
      }
      if (signal.aborted) return cancelled()

      progress({ phase: 'downloading', percent: 0, transferredBytes: 0, totalBytes: asset.size })
      const download = await downloadVerifiedInstaller({
        version,
        asset,
        destDir: deps.downloadDir,
        fetchStream: deps.fetchStream,
        freeBytes: deps.freeBytes,
        signal,
        onProgress: (p) =>
          progress({
            phase: 'downloading',
            percent: Math.floor((p.transferredBytes / p.totalBytes) * 100),
            transferredBytes: p.transferredBytes,
            totalBytes: p.totalBytes,
          }),
      })
      if (!download.ok) {
        if (download.cancelled) return cancelled()
        return failed(download.failure, download.message)
      }
      progress({ phase: 'verifying', percent: 100 })
      if (signal.aborted) {
        rmSync(download.path, { force: true })
        return cancelled()
      }

      if (manual) {
        mkdirSync(deps.manualDownloadDir, { recursive: true })
        const shown = join(deps.manualDownloadDir, asset.fileName)
        try {
          copyFileSync(download.path, shown)
        } catch (error) {
          return failed('download-failed', error instanceof Error ? error.message : String(error))
        } finally {
          rmSync(download.path, { force: true })
        }
        deps.revealFile(shown)
        progress({ phase: 'revealed' })
        return { ok: true, revealedPath: shown, ...(cloudOnly.length > 0 ? { skippedProjects: cloudOnly } : {}) }
      }

      // Versions before 0.2.55 have no switch bookkeeping to race, so their
      // own installer starts them (NSIS --force-run). Newer ones are started
      // by the script once the outcome is written.
      const selfStarting = deps.installShape.type === 'nsis' && compareCatalogVersions(version, FIRST_SWITCH_AWARE_VERSION) < 0
      const step = installStepFor(deps.installShape, download.path, { forceRun: selfStarting })
      if (!step) return failed('install-failed', 'this install cannot replace itself')

      const now = deps.now()
      const moves =
        release.grade === 'red'
          ? planSeparation(
              {
                dataDir: deps.dataDir,
                userDataDir: deps.userDataDir,
                cliProfilesDir: deps.cliProfilesDir,
                workspaceDirs: await deps.listWorkspaces(),
              },
              stampOf(now),
            )
          : []
      if (moves.length > 0) progress({ phase: 'separating-data' })
      if (signal.aborted) {
        rmSync(download.path, { force: true })
        return cancelled()
      }

      // Checked again here: an update may have finished downloading meanwhile.
      // From now on none is armed to install on quit until the App restarts.
      if (!deps.holdQuitInstall()) return failed('update-pending')

      const jobId = deps.newJobId()
      updateSwitchRecord(recordPath, (record) => ({
        ...record,
        pendingJob: { id: jobId, kind: 'install', version, moves, at: now.toISOString() },
      }))

      progress({ phase: 'installing' })
      try {
        deps.launchScript({
          jobId,
          kind: 'install',
          appPid: deps.appPid,
          version,
          moves,
          outcomePath,
          waitSeconds: WAIT_FOR_EXIT_SECONDS,
          install: step,
          verify: { file: download.path, sha512Hex: Buffer.from(asset.sha512, 'base64').toString('hex') },
          heldSettingsFile: moves.length > 0 ? deps.updaterSettingsFile : null,
          // The installed version sits where the current one did.
          launchAfter: selfStarting ? null : deps.relaunchArgv,
          relaunch: deps.relaunchArgv,
        })
      } catch (error) {
        updateSwitchRecord(recordPath, (record) => {
          const next = { ...record }
          delete next.pendingJob
          return next
        })
        deps.releaseQuitInstall()
        return failed('install-failed', error instanceof Error ? error.message : String(error))
      }
      // After the script is running, so a launch failure leaves nothing to undo.
      holdAutoDownload({ settingsFile: deps.updaterSettingsFile, recordPath, targetVersion: version, now })
      progress({ phase: 'restarting' })
      deps.quitApp()
      return cloudOnly.length > 0 ? { ok: true, skippedProjects: cloudOnly } : { ok: true }
    } finally {
      busy = false
      controller = null
    }
  }

  return {
    startup() {
      reconcileSwitchOutcome({ recordPath, outcomePath })
      restoreAutoDownloadIfReturned({
        settingsFile: deps.updaterSettingsFile,
        recordPath,
        currentVersion: deps.currentVersion,
      })
      pruneVersionSwitchBackups(backupRoot, deps.now())
      rmSync(deps.downloadDir, { recursive: true, force: true })
    },
    list,
    install,
    cancelInstall() {
      if (!controller) return { ok: false }
      controller.abort()
      return { ok: true }
    },
    async openBackupFolder() {
      const error = await deps.openFolder(backupRoot)
      return error ? { ok: false, error } : { ok: true }
    },
    getReattachState: reattachState,
    dismissReattachPrompt() {
      promptDismissed = true
      deps.emitReattachState(reattachState())
    },
    reattachData() {
      const record = readSwitchRecord(recordPath)
      // One at a time: a second press, here or in another window, while a
      // reattach (or an install) is already set up starts nothing.
      if (busy || record.pendingJob) {
        return { result: { ok: false, error: 'busy' }, afterReply: () => {} }
      }
      const separated = record.separated
      if (!separated || separated.version === deps.currentVersion) {
        return { result: { ok: false, error: 'nothing to reattach' }, afterReply: () => {} }
      }
      const now = deps.now()
      const plan = planReattach(separated.moves, { version: separated.version, stamp: stampOf(now) })
      const jobId = deps.newJobId()
      try {
        updateSwitchRecord(recordPath, (r) => ({
          ...r,
          pendingJob: { id: jobId, kind: 'reattach', version: separated.version, moves: plan.moves, at: now.toISOString() },
        }))
        deps.launchScript({
          jobId,
          kind: 'reattach',
          appPid: deps.appPid,
          version: separated.version,
          moves: plan.moves,
          outcomePath,
          waitSeconds: WAIT_FOR_EXIT_SECONDS,
          install: null,
          verify: null,
          heldSettingsFile: null,
          launchAfter: null,
          relaunch: deps.relaunchArgv,
        })
      } catch (error) {
        updateSwitchRecord(recordPath, (r) => {
          const next = { ...r }
          delete next.pendingJob
          next.lastSwitchFailure = {
            version: separated.version,
            kind: 'reattach',
            dataAside: true,
            failure: 'separate-data-failed',
            at: now.toISOString(),
          }
          return next
        })
        const message = error instanceof Error ? error.message : String(error)
        return { result: { ok: false, error: message }, afterReply: () => deps.emitReattachState(reattachState()) }
      }
      return {
        result: { ok: true, keptSeparatePath: plan.keptSeparatePath },
        afterReply: () => {
          deps.emitReattachState(reattachState())
          deps.quitApp()
        },
      }
    },
  }
}

/** What the settings page is told about this machine's install. */
export function listShapeOf(shape: InstallShape): CatalogInstallShape {
  return shape.type === 'none' ? { mode: 'manual', reason: shape.reason } : { mode: 'auto' }
}

/**
 * Linux: the AppImage replaces itself; a .deb install (its files owned by
 * dpkg) and any other build get their installer downloaded and shown.
 */
export function linuxInstallShape(options: { appImage: string | undefined; debOwned: boolean }): InstallShape {
  if (options.appImage) return { type: 'appimage', target: options.appImage }
  return { type: 'none', reason: options.debOwned ? 'deb' : 'not-appimage' }
}

/** A .deb install takes the .deb, not the AppImage the platform would pick. */
export function catalogPlatformForShape(platform: CatalogPlatform | null, shape: InstallShape): CatalogPlatform | null {
  if (platform === 'linux-appimage' && shape.type === 'none' && shape.reason === 'deb') return 'linux-deb'
  return platform
}

export function installStepFor(shape: InstallShape, file: string, options: { forceRun?: boolean } = {}): InstallStep | null {
  switch (shape.type) {
    case 'mac-bundle':
      return { type: 'mac-zip', zip: file, bundlePath: shape.bundlePath, teamId: shape.teamId }
    case 'nsis':
      return { type: 'command', argv: options.forceRun ? [file, '--updated', '/S', '--force-run'] : [file, '--updated', '/S'] }
    case 'appimage':
      return { type: 'appimage', file, target: shape.target }
    case 'none':
      return null
  }
}

