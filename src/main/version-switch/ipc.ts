import { spawn, spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { existsSync, mkdirSync } from 'node:fs'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { Readable } from 'node:stream'
import type { ReadableStream as WebReadableStream } from 'node:stream/web'
import { app, BrowserWindow, ipcMain, shell } from 'electron'
import {
  catalogPlatformFor,
  isCatalogVersion,
  RELEASE_CATALOG_IPC,
  type DataReattachState,
  type VersionInstallProgress,
  type VersionInstallRequest,
} from '../../shared/releaseCatalog'
import { backendDataDir } from '../backend'
import { warnMain } from '../main-log'
import type { FetchText } from './catalog-source'
import type { FetchStream } from './download'
import { macBundle, ownedByDpkg } from './install-probe'
import { startScript, writeAndLaunchScript } from './launch'
import {
  catalogPlatformForShape,
  createVersionSwitchService,
  linuxInstallShape,
  type InstallShape,
  type VersionSwitchService,
} from './service'
import { isCloudOnlyFile } from './cloud-only'
import { isInSyncedFolder } from './synced-folder'
import { listKnownWorkspaces } from './workspaces'
import { isLinux, isMac, isWindows, platformId } from '../../shared/osplat'

/**
 * Wires the version switch into Electron: window.agentTeam.versions in the
 * preload calls these handlers; progress and reattach state go to every
 * window.
 */

function broadcast(channel: string, payload: unknown): void {
  for (const win of BrowserWindow.getAllWindows()) {
    if (!win.isDestroyed()) win.webContents.send(channel, payload)
  }
}

const fetchText: FetchText = async (url) => {
  const response = await fetch(url, { redirect: 'follow', signal: AbortSignal.timeout(20_000) })
  return { status: response.status, body: response.status === 200 ? await response.text() : '' }
}

const fetchStream: FetchStream = async (url, signal) => {
  const response = await fetch(url, { redirect: 'follow', signal })
  const length = Number(response.headers.get('content-length'))
  return {
    status: response.status,
    contentLength: Number.isFinite(length) && length > 0 ? length : null,
    body: response.body
      ? Readable.fromWeb(response.body as unknown as WebReadableStream<Uint8Array>)
      : (async function* () {})(),
  }
}

export function detectInstallShape(): InstallShape {
  if (!app.isPackaged) return { type: 'none', reason: 'not-packaged' }
  if (isMac()) {
    const bundle = macBundle(process.execPath)
    return bundle ? { type: 'mac-bundle', ...bundle } : { type: 'none', reason: 'unsigned' }
  }
  if (isWindows()) return { type: 'nsis' }
  if (isLinux()) {
    const appImage = process.env.APPIMAGE
    return linuxInstallShape({ appImage, debOwned: !appImage && ownedByDpkg(process.execPath) })
  }
  return { type: 'none', reason: 'not-packaged' }
}

function relaunchArgv(shape: InstallShape): string[] {
  if (shape.type === 'mac-bundle') return ['/usr/bin/open', '-n', shape.bundlePath]
  if (shape.type === 'appimage') return [shape.target]
  return [process.execPath]
}

export function registerVersionSwitchIpc(options: {
  /** Quits for the install or reattach; the host waives its quit confirmation. */
  quitForSwitch: () => void
  /** A regular update is staged to install on quit. */
  updateStagedForQuit: () => boolean
  /** Arm no quit-time install from now on; false when one already is. */
  holdQuitInstall: () => boolean
  releaseQuitInstall: () => void
}): VersionSwitchService {
  const dataDir = backendDataDir(process.env)
  const userDataDir = app.getPath('userData')
  const home = homedir()
  const shape = detectInstallShape()

  const service = createVersionSwitchService({
    currentVersion: app.getVersion(),
    platform: catalogPlatformForShape(catalogPlatformFor(platformId(), process.arch), shape),
    env: process.env,
    dataDir,
    userDataDir,
    cliProfilesDir: join(home, '.navide', 'cli-profiles'),
    extraLoginFiles: [join(home, '.claude.json'), join(home, '.claude', 'settings.json')],
    updaterSettingsFile: join(userDataDir, 'updater-settings.json'),
    // Beside the data dir, not in it: a red switch moves the data dir aside
    // before the installer runs.
    downloadDir: join(dirname(dataDir), `${basename(dataDir)}-version-downloads`),
    manualDownloadDir: join(app.getPath('downloads'), 'Navide'),
    catalogCachePath: join(userDataDir, 'release-catalog-cache.json'),
    listWorkspaces: async () => listKnownWorkspaces(dataDir),
    isCloudOnly: (path) => isCloudOnlyFile(path),
    fetchText,
    fetchStream,
    installShape: shape,
    appPid: process.pid,
    relaunchArgv: relaunchArgv(shape),
    launchScript: (job) => {
      writeAndLaunchScript(job, {
        platform: platformId(),
        tmpRoot: tmpdir(),
        spawnScript: (launch) => startScript(launch, { spawn, spawnSync }),
      })
    },
    quitApp: options.quitForSwitch,
    updateStagedForQuit: options.updateStagedForQuit,
    holdQuitInstall: options.holdQuitInstall,
    releaseQuitInstall: options.releaseQuitInstall,
    inSyncedFolder: (path) => isInSyncedFolder(path, { platform: platformId(), home, env: process.env, exists: existsSync }),
    revealFile: (path) => shell.showItemInFolder(path),
    openFolder: async (path) => {
      mkdirSync(path, { recursive: true, mode: 0o700 })
      return shell.openPath(path)
    },
    emitProgress: (progress: VersionInstallProgress) => broadcast(RELEASE_CATALOG_IPC.installProgress, progress),
    emitReattachState: (state: DataReattachState) => broadcast(RELEASE_CATALOG_IPC.reattachStateChanged, state),
    now: () => new Date(),
    newJobId: () => randomUUID(),
  })

  try {
    service.startup()
  } catch (error) {
    warnMain(`[version-switch] startup bookkeeping failed: ${error instanceof Error ? error.message : String(error)}`)
  }

  ipcMain.handle(RELEASE_CATALOG_IPC.list, (_event, opts?: { refresh?: boolean }) => service.list(opts ?? {}))
  ipcMain.handle(RELEASE_CATALOG_IPC.install, (_event, request: VersionInstallRequest) => {
    if (!request || !isCatalogVersion(request.version)) return { ok: false, failure: 'unknown-version' }
    const skipProjects = Array.isArray(request.skipProjects) ? request.skipProjects.filter((p): p is string => typeof p === 'string') : []
    return service.install({
      version: request.version,
      acknowledgedRisk: request.acknowledgedRisk === true,
      ...(skipProjects.length > 0 ? { skipProjects } : {}),
    })
  })
  ipcMain.handle(RELEASE_CATALOG_IPC.cancelInstall, () => service.cancelInstall())
  ipcMain.handle(RELEASE_CATALOG_IPC.openBackupFolder, () => service.openBackupFolder())
  ipcMain.handle(RELEASE_CATALOG_IPC.getReattachState, () => service.getReattachState())
  ipcMain.handle(RELEASE_CATALOG_IPC.dismissReattachPrompt, () => {
    service.dismissReattachPrompt()
  })
  ipcMain.handle(RELEASE_CATALOG_IPC.reattachData, () => {
    const { result, afterReply } = service.reattachData()
    // Reply first; the broadcast (which closes the prompt in every window) and
    // the quit follow once the reply has gone out.
    setTimeout(afterReply, 100)
    return result
  })
  return service
}
