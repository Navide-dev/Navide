import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import {
  catalogGithubUrl,
  catalogSiteUrl,
  RELEASE_CATALOG_URL,
  type CatalogGrade,
  type VersionInstallProgress,
} from '../../shared/releaseCatalog'
import { backupRootFor } from './backup'
import type { FetchStream } from './download'
import { catalogPlatformForShape, createVersionSwitchService, linuxInstallShape, type VersionSwitchDeps } from './service'
import { readSwitchRecord, switchRecordPathFor, writeSwitchRecord } from './switch-record'
import type { ScriptJob } from './switch-script'

// Everything under a fresh temp dir: the service is pointed at fake data only.
let root: string

const PAYLOAD = Buffer.from('installer-'.repeat(1000))
const SHA = createHash('sha512').update(PAYLOAD).digest('base64')

function put(path: string, content: string | Buffer = 'x'): void {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, content)
}

function release(version: string, grade: CatalogGrade, install: 'auto' | 'manual' = 'auto') {
  const fileName = `Navide-${version}-win-x64.exe`
  return {
    version,
    publishedAt: '2026-11-01T00:00:00Z',
    prerelease: false,
    grade,
    impacts: grade === 'red' ? ['separate-data'] : [],
    assets: {
      'win-x64': {
        fileName,
        url: catalogSiteUrl(version, fileName),
        githubUrl: catalogGithubUrl(version, fileName),
        sha512: SHA,
        size: PAYLOAD.length,
        install,
      },
    },
  }
}

const CATALOG = JSON.stringify({
  schemaVersion: 1,
  generatedAt: '2026-12-08T00:00:00Z',
  releases: [release('0.2.56', 'green'), release('0.2.54', 'green'), release('0.2.50', 'yellow'), release('0.2.13', 'red'), release('0.1.49', 'red', 'manual')],
})

const stream: FetchStream = async () => ({
  status: 200,
  contentLength: PAYLOAD.length,
  body: (async function* () {
    yield PAYLOAD
  })(),
})

interface Harness {
  deps: VersionSwitchDeps
  progress: VersionInstallProgress[]
  jobs: ScriptJob[]
  calls: string[]
}

function harness(overrides: Partial<VersionSwitchDeps> = {}): Harness {
  const dataDir = join(root, 'appdata', 'Agent-Team')
  const workspace = join(root, 'projects', 'alpha')
  const db = new DatabaseSync((put(join(dataDir, 'navide.db'), ''), join(dataDir, 'navide.db')))
  db.exec('CREATE TABLE t (x)')
  db.close()
  put(join(dataDir, 'updater-settings.json'), JSON.stringify({ autoDownload: true }))
  put(join(workspace, '.agent-team', 'navide.db'), '')
  put(join(root, 'home', '.navide', 'cli-profiles', 'claude', 'a', 'oauth-account.json'), '{}')
  const progress: VersionInstallProgress[] = []
  const jobs: ScriptJob[] = []
  const calls: string[] = []
  const deps: VersionSwitchDeps = {
    currentVersion: '0.2.55',
    platform: 'win-x64',
    env: {},
    dataDir,
    userDataDir: dataDir,
    cliProfilesDir: join(root, 'home', '.navide', 'cli-profiles'),
    extraLoginFiles: [],
    updaterSettingsFile: join(dataDir, 'updater-settings.json'),
    downloadDir: join(root, 'private-downloads'),
    manualDownloadDir: join(root, 'Downloads', 'Navide'),
    catalogCachePath: join(root, 'catalog-cache.json'),
    listWorkspaces: async () => [workspace],
    fetchText: async (url) => (url === RELEASE_CATALOG_URL ? { status: 200, body: CATALOG } : { status: 404, body: '' }),
    fetchStream: vi.fn(stream),
    freeBytes: () => 1024 ** 4,
    installShape: { type: 'nsis' },
    appPid: 4242,
    relaunchArgv: ['C:\\Navide\\Navide.exe'],
    launchScript: (job) => {
      calls.push('launch')
      jobs.push(job)
    },
    quitApp: () => calls.push('quit'),
    updateStagedForQuit: () => false,
    holdQuitInstall: () => {
      calls.push('hold')
      return true
    },
    releaseQuitInstall: () => calls.push('release'),
    inSyncedFolder: () => false,
    revealFile: (path) => calls.push(`reveal:${path}`),
    openFolder: async () => '',
    emitProgress: (p) => progress.push(p),
    emitReattachState: (state) => calls.push(`state:${state.available}:${state.promptDismissed}`),
    now: () => new Date('2026-12-08T03:00:00Z'),
    newJobId: () => 'job-1',
    ...overrides,
  }
  return { deps, progress, jobs, calls }
}

function autoDownload(h: Harness): boolean {
  return JSON.parse(readFileSync(h.deps.updaterSettingsFile, 'utf-8')).autoDownload
}

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-service-'))
})

afterEach(() => {
  rmSync(root, { recursive: true, force: true })
})

describe('install', () => {
  it('backs up, downloads, verifies, hands over to the script and quits', async () => {
    const h = harness()
    const service = createVersionSwitchService(h.deps)
    await expect(service.install({ version: '0.2.50' })).resolves.toEqual({ ok: true })

    expect(readdirSync(backupRootFor(h.deps.dataDir))).toHaveLength(1)
    expect(h.jobs).toHaveLength(1)
    expect(h.jobs[0]).toMatchObject({
      kind: 'install',
      appPid: 4242,
      version: '0.2.50',
      moves: [],
      // Before 0.2.55 nothing settles the switch at start, so the installer
      // starts the version it installed.
      install: { type: 'command', argv: [join(root, 'private-downloads', 'Navide-0.2.50-win-x64.exe'), '--updated', '/S', '--force-run'] },
      verify: {
        file: join(root, 'private-downloads', 'Navide-0.2.50-win-x64.exe'),
        sha512Hex: createHash('sha512').update(PAYLOAD).digest('hex'),
      },
      heldSettingsFile: null,
      launchAfter: null,
    })
    if (process.platform !== 'win32') expect(statSync(join(root, 'private-downloads')).mode & 0o777).toBe(0o700)
    expect(readSwitchRecord(switchRecordPathFor(h.deps.dataDir)).pendingJob?.id).toBe('job-1')
    expect(autoDownload(h)).toBe(false)
    expect(h.calls).toEqual(['hold', 'launch', 'quit'])
    const phases = h.progress.map((p) => p.phase).filter((p, i, all) => p !== all[i - 1])
    expect(phases).toEqual(['backing-up', 'downloading', 'verifying', 'installing', 'restarting'])
  })

  it('starts 0.2.55 and later from the script, after the outcome is written', async () => {
    const h = harness()
    await expect(createVersionSwitchService(h.deps).install({ version: '0.2.56' })).resolves.toEqual({ ok: true })
    expect(h.jobs[0].install).toEqual({
      type: 'command',
      argv: [join(root, 'private-downloads', 'Navide-0.2.56-win-x64.exe'), '--updated', '/S'],
    })
    expect(h.jobs[0].launchAfter).toEqual(['C:\\Navide\\Navide.exe'])
  })

  it('refuses a red version unless the risk was acknowledged, before touching anything', async () => {
    const h = harness()
    const service = createVersionSwitchService(h.deps)
    await expect(service.install({ version: '0.2.13' })).resolves.toMatchObject({ ok: false, failure: 'not-acknowledged' })
    await expect(service.install({ version: '0.2.13', acknowledgedRisk: 'yes' as unknown as boolean })).resolves.toMatchObject({
      failure: 'not-acknowledged',
    })
    expect(h.deps.fetchStream).not.toHaveBeenCalled()
    expect(existsSync(backupRootFor(h.deps.dataDir))).toBe(false)
  })

  it('plans separate data for an acknowledged red version', async () => {
    const h = harness()
    const service = createVersionSwitchService(h.deps)
    await expect(service.install({ version: '0.2.13', acknowledgedRisk: true })).resolves.toEqual({ ok: true })
    expect(h.jobs[0].moves.map((m) => m.from)).toEqual([
      h.deps.dataDir,
      h.deps.cliProfilesDir,
      join(root, 'projects', 'alpha', '.agent-team', 'navide.db'),
    ])
    expect(h.progress.map((p) => p.phase)).toContain('separating-data')
    // The older version starts on fresh settings; the script writes "notify only" there.
    expect(h.jobs[0].heldSettingsFile).toBe(h.deps.updaterSettingsFile)
    // The script moves the data; nothing has moved yet.
    expect(existsSync(h.deps.dataDir)).toBe(true)
  })

  it('backs up, then downloads and shows a manual installer without quitting', async () => {
    const h = harness()
    const service = createVersionSwitchService(h.deps)
    const result = await service.install({ version: '0.1.49', acknowledgedRisk: true })
    expect(result).toEqual({ ok: true, revealedPath: join(root, 'Downloads', 'Navide', 'Navide-0.1.49-win-x64.exe') })
    expect(readFileSync(result.revealedPath as string).equals(PAYLOAD)).toBe(true)
    expect(existsSync(join(root, 'private-downloads', 'Navide-0.1.49-win-x64.exe'))).toBe(false)
    expect(h.calls).toEqual([`reveal:${result.revealedPath}`])
    // The old version will open the current data as it is: a full backup comes first.
    expect(h.progress.map((p) => p.phase).slice(0, 2)).toEqual(['backing-up', 'downloading'])
    expect(readdirSync(backupRootFor(h.deps.dataDir)).length).toBe(1)
    expect(autoDownload(h)).toBe(true)
  })

  it('backs up before showing the installer when this machine installs by hand', async () => {
    const h = harness({ installShape: { type: 'none', reason: 'deb' } })
    const result = await createVersionSwitchService(h.deps).install({ version: '0.2.50' })
    expect(result.revealedPath).toBeDefined()
    expect(readdirSync(backupRootFor(h.deps.dataDir)).length).toBe(1)
    expect(h.jobs).toEqual([])
  })

  it('names the project whose database blocks the backup', async () => {
    const h = harness()
    const workspace = join(root, 'projects', 'alpha')
    const db = new DatabaseSync(join(workspace, '.agent-team', 'navide.db'))
    db.exec('CREATE TABLE t (x)')
    db.close()
    put(join(workspace, '.agent-team', 'navide.db-journal'), Buffer.alloc(4096, 1))
    const service = createVersionSwitchService(h.deps)
    const result = await service.install({ version: '0.2.50' })
    expect(result).toMatchObject({ failure: 'project-database-busy', blockedWorkspace: workspace })
    expect(h.progress.at(-1)).toMatchObject({ phase: 'failed', failure: 'project-database-busy', blockedWorkspace: workspace })
    expect(h.deps.fetchStream).not.toHaveBeenCalled()
  })

  it('switches without the blocked project once the user skips it, and the backup says so', async () => {
    const h = harness()
    const workspace = join(root, 'projects', 'alpha')
    const db = new DatabaseSync(join(workspace, '.agent-team', 'navide.db'))
    db.exec('CREATE TABLE t (x)')
    db.close()
    put(join(workspace, '.agent-team', 'navide.db-journal'), Buffer.alloc(4096, 1))
    const service = createVersionSwitchService(h.deps)
    await expect(service.install({ version: '0.2.50' })).resolves.toMatchObject({ failure: 'project-database-busy' })
    await expect(service.install({ version: '0.2.50', skipProjects: [workspace] })).resolves.toEqual({ ok: true })

    const [backup] = readdirSync(backupRootFor(h.deps.dataDir))
    const dir = join(backupRootFor(h.deps.dataDir), backup)
    const manifest = JSON.parse(readFileSync(join(dir, 'manifest.json'), 'utf-8'))
    expect(manifest.projects).toEqual([])
    expect(manifest.skippedProjects).toEqual([workspace])
    expect(existsSync(join(dir, 'data', 'navide.db'))).toBe(true)
    expect(h.calls).toEqual(['hold', 'launch', 'quit'])
  })

  it('leaves out a project whose database is only in the cloud, without a prompt, and backs up the rest', async () => {
    const alpha = join(root, 'projects', 'alpha')
    const beta = join(root, 'projects', 'beta')
    put(join(beta, '.agent-team', 'navide.db'), '')
    // Would stop the backup if it were read.
    put(join(beta, '.agent-team', 'navide.db-journal'), Buffer.alloc(4096, 1))
    const checked: string[] = []
    const h = harness({
      listWorkspaces: async () => [alpha, beta],
      isCloudOnly: (path) => {
        checked.push(path)
        return path.startsWith(beta)
      },
    })
    const service = createVersionSwitchService(h.deps)
    await expect(service.install({ version: '0.2.50' })).resolves.toEqual({ ok: true, skippedProjects: [beta] })

    expect(checked).toEqual([join(alpha, '.agent-team', 'navide.db'), join(beta, '.agent-team', 'navide.db')])
    const [backup] = readdirSync(backupRootFor(h.deps.dataDir))
    const dir = join(backupRootFor(h.deps.dataDir), backup)
    const manifest = JSON.parse(readFileSync(join(dir, 'manifest.json'), 'utf-8'))
    expect(manifest.projects).toEqual([{ index: 0, workspace: alpha }])
    expect(manifest.skippedProjects).toEqual([beta])
    expect(existsSync(join(dir, 'projects', '0', 'navide.db'))).toBe(true)
    expect(h.progress.filter((p) => p.phase === 'installing')[0]).toMatchObject({ skippedProjects: [beta] })
    expect(h.calls).toEqual(['hold', 'launch', 'quit'])
  })

  it('still backs up a project whose database is an ordinary file', async () => {
    const alpha = join(root, 'projects', 'alpha')
    const h = harness({ isCloudOnly: () => false })
    await expect(createVersionSwitchService(h.deps).install({ version: '0.2.50' })).resolves.toEqual({ ok: true })
    const [backup] = readdirSync(backupRootFor(h.deps.dataDir))
    const manifest = JSON.parse(readFileSync(join(backupRootFor(h.deps.dataDir), backup, 'manifest.json'), 'utf-8'))
    expect(manifest.projects).toEqual([{ index: 0, workspace: alpha }])
    expect(manifest.skippedProjects).toBeUndefined()
  })

  it('skips only projects in the recent list', async () => {
    const h = harness()
    const workspace = join(root, 'projects', 'alpha')
    const db = new DatabaseSync(join(workspace, '.agent-team', 'navide.db'))
    db.exec('CREATE TABLE t (x)')
    db.close()
    put(join(workspace, '.agent-team', 'navide.db-journal'), Buffer.alloc(4096, 1))
    const service = createVersionSwitchService(h.deps)
    const result = await service.install({ version: '0.2.50', skipProjects: [join(root, 'projects', 'other')] })
    expect(result).toMatchObject({ failure: 'project-database-busy', blockedWorkspace: workspace })
    expect(h.jobs).toEqual([])
  })

  it.each([
    ['an unknown version', '9.9.9', 'unknown-version'],
    ['the running version', '0.2.55', 'unknown-version'],
  ])('refuses %s', async (_label, version, failure) => {
    const h = harness()
    await expect(createVersionSwitchService(h.deps).install({ version })).resolves.toMatchObject({ failure })
  })

  it('refuses a version with no installer for this platform', async () => {
    const h = harness({ platform: 'linux-appimage' })
    await expect(createVersionSwitchService(h.deps).install({ version: '0.2.50' })).resolves.toMatchObject({
      failure: 'no-installer-for-platform',
    })
  })

  it('runs one install at a time', async () => {
    const h = harness()
    const service = createVersionSwitchService(h.deps)
    const first = service.install({ version: '0.2.50' })
    await expect(service.install({ version: '0.2.54' })).resolves.toMatchObject({ failure: 'busy' })
    await first
  })

  it('waits while a regular update is staged to install on quit', async () => {
    const h = harness({ updateStagedForQuit: () => true })
    const result = await createVersionSwitchService(h.deps).install({ version: '0.2.50' })
    expect(result).toMatchObject({ ok: false, failure: 'update-pending' })
    expect(h.deps.fetchStream).not.toHaveBeenCalled()
    expect(existsSync(backupRootFor(h.deps.dataDir))).toBe(false)
  })

  it('checks again right before handing over, and holds quit-time installs from then on', async () => {
    const h = harness({ holdQuitInstall: () => false })
    const result = await createVersionSwitchService(h.deps).install({ version: '0.2.50' })
    expect(result).toMatchObject({ ok: false, failure: 'update-pending' })
    expect(h.jobs).toEqual([])
    expect(readSwitchRecord(switchRecordPathFor(h.deps.dataDir)).pendingJob).toBeUndefined()
    expect(autoDownload(h)).toBe(true)
    expect(h.calls).not.toContain('quit')
  })

  it.each([
    ['backing up', 'backing-up'],
    ['verifying', 'verifying'],
  ])('stops when cancelled while %s, before anything is handed over', async (_label, phase) => {
    let service: ReturnType<typeof createVersionSwitchService> | null = null
    const progress: VersionInstallProgress[] = []
    const h = harness({
      emitProgress: (p) => {
        progress.push(p)
        if (p.phase === phase) service?.cancelInstall()
      },
    })
    service = createVersionSwitchService(h.deps)
    const result = await service.install({ version: '0.2.50' })
    expect(result).toEqual({ ok: false, message: 'cancelled' })
    expect(progress.at(-1)).toMatchObject({ phase: 'cancelled' })
    expect(h.jobs).toEqual([])
    expect(h.calls).toEqual([])
    expect(readSwitchRecord(switchRecordPathFor(h.deps.dataDir)).pendingJob).toBeUndefined()
    if (phase === 'backing-up') expect(h.deps.fetchStream).not.toHaveBeenCalled()
  })

  it('does not start while a reattach is about to run', async () => {
    const h = harness()
    writeSwitchRecord(switchRecordPathFor(h.deps.dataDir), {
      schemaVersion: 1,
      pendingJob: { id: 'r', kind: 'reattach', version: '0.2.13', moves: [], at: '2026-12-08T03:00:00.000Z' },
    })
    const result = await createVersionSwitchService(h.deps).install({ version: '0.2.50' })
    expect(result).toMatchObject({ ok: false, failure: 'busy' })
    expect(h.deps.fetchStream).not.toHaveBeenCalled()
  })

  it('changes nothing when the script cannot be started', async () => {
    const h = harness({
      launchScript: () => {
        throw new Error('spawn EACCES')
      },
    })
    const result = await createVersionSwitchService(h.deps).install({ version: '0.2.50' })
    expect(result).toMatchObject({ ok: false, failure: 'install-failed' })
    expect(readSwitchRecord(switchRecordPathFor(h.deps.dataDir)).pendingJob).toBeUndefined()
    expect(autoDownload(h)).toBe(true)
    expect(h.calls).toEqual(['hold', 'release'])
  })
})

describe('reattach', () => {
  function separated(h: Harness): void {
    writeSwitchRecord(switchRecordPathFor(h.deps.dataDir), {
      schemaVersion: 1,
      separated: {
        version: '0.2.13',
        at: '2026-12-07T03:00:00.000Z',
        moves: [{ from: h.deps.dataDir, to: `${h.deps.dataDir}-kept-S1` }],
      },
    })
    put(join(`${h.deps.dataDir}-kept-S1`, 'navide.db'), 'original')
  }

  it('offers to reattach once a newer version runs, and remembers "Later" for this launch', () => {
    const h = harness()
    separated(h)
    const service = createVersionSwitchService(h.deps)
    expect(service.getReattachState()).toEqual({
      available: true,
      promptDismissed: false,
      separatedVersion: '0.2.13',
      separatedAt: '2026-12-07T03:00:00.000Z',
    })
    service.dismissReattachPrompt()
    expect(service.getReattachState().promptDismissed).toBe(true)
    expect(h.calls).toEqual(['state:true:true'])
  })

  it('replies first, then broadcasts, then quits', () => {
    const h = harness()
    separated(h)
    const service = createVersionSwitchService(h.deps)
    const { result, afterReply } = service.reattachData()
    expect(result).toEqual({ ok: true, keptSeparatePath: `${h.deps.dataDir}-separate-0.2.13-20261208T030000Z` })
    expect(h.calls).toEqual(['launch'])
    expect(h.jobs[0]).toMatchObject({ kind: 'reattach', install: null })
    afterReply()
    expect(h.calls).toEqual(['launch', 'state:true:false', 'quit'])
  })

  it('starts one reattach only, from this window or any other, and says so in the state', () => {
    const h = harness()
    separated(h)
    const service = createVersionSwitchService(h.deps)
    expect(service.reattachData().result.ok).toBe(true)
    expect(service.getReattachState().reattachPending).toBe(true)
    const again = service.reattachData()
    expect(again.result).toMatchObject({ ok: false })
    again.afterReply()
    expect(h.jobs).toHaveLength(1)
    expect(h.calls).toEqual(['launch'])
  })

  it('records a reattach that could not start as a reattach, with the data still aside', () => {
    const h = harness({
      launchScript: () => {
        throw new Error('spawn EACCES')
      },
    })
    separated(h)
    createVersionSwitchService(h.deps).reattachData()
    expect(readSwitchRecord(switchRecordPathFor(h.deps.dataDir)).lastSwitchFailure).toMatchObject({ kind: 'reattach', dataAside: true })
  })

  it('has nothing to reattach without separated data', () => {
    const h = harness()
    expect(createVersionSwitchService(h.deps).reattachData().result.ok).toBe(false)
  })
})

describe('startup', () => {
  it('settles the last switch and gives the user their download setting back', () => {
    const h = harness()
    const recordPath = switchRecordPathFor(h.deps.dataDir)
    writeSwitchRecord(recordPath, {
      schemaVersion: 1,
      pendingJob: { id: 'job-1', kind: 'install', version: '0.2.50', moves: [], at: '2026-12-07T03:00:00.000Z' },
      autoDownloadHold: { original: true, targetVersion: '0.2.50', at: '2026-12-07T03:00:00.000Z' },
    })
    writeFileSync(h.deps.updaterSettingsFile, JSON.stringify({ autoDownload: false }))
    writeFileSync(
      recordPath.replace(/\.json$/, '-outcome.json'),
      '{"jobId":"job-1","status":"failed","failure":"install-failed","stage":"install","at":"2026-12-07T03:00:30Z"}',
    )
    put(join(h.deps.downloadDir, 'Navide-0.2.50-win-x64.exe'), PAYLOAD)
    createVersionSwitchService(h.deps).startup()
    // Installers from the last switch are not kept around.
    expect(existsSync(h.deps.downloadDir)).toBe(false)
    const record = readSwitchRecord(recordPath)
    expect(record.lastSwitchFailure).toEqual({ version: '0.2.50', kind: 'switch', dataAside: false, failure: 'install-failed', at: '2026-12-07T03:00:30Z' })
    expect(record.autoDownloadHold).toBeUndefined()
    expect(autoDownload(h)).toBe(true)
  })
})

describe('list', () => {
  it('adds the running version, the platform and the synced-folder warning', async () => {
    const h = harness({ inSyncedFolder: () => true })
    const result = await createVersionSwitchService(h.deps).list()
    expect(result).toMatchObject({
      ok: true,
      source: 'site',
      currentVersion: '0.2.55',
      platform: 'win-x64',
      backupInSyncedFolder: true,
      installShape: { mode: 'auto' },
    })
    expect(result.catalog?.releases.map((r) => r.version)).toEqual(['0.2.56', '0.2.54', '0.2.50', '0.2.13', '0.1.49'])
  })
})

describe('install shape', () => {
  it('tells the page this machine installs by hand, and why', async () => {
    const h = harness({ installShape: { type: 'none', reason: 'deb' }, platform: 'linux-deb' })
    const result = await createVersionSwitchService(h.deps).list()
    expect(result).toMatchObject({ platform: 'linux-deb', installShape: { mode: 'manual', reason: 'deb' } })
  })

  it('tells a .deb install from a Linux build not started from its AppImage', () => {
    expect(linuxInstallShape({ appImage: '/home/u/Navide.AppImage', debOwned: true })).toEqual({ type: 'appimage', target: '/home/u/Navide.AppImage' })
    expect(linuxInstallShape({ appImage: undefined, debOwned: true })).toEqual({ type: 'none', reason: 'deb' })
    expect(linuxInstallShape({ appImage: undefined, debOwned: false })).toEqual({ type: 'none', reason: 'not-appimage' })
  })

  it('installs from the .deb on a .deb install', () => {
    expect(catalogPlatformForShape('linux-appimage', { type: 'none', reason: 'deb' })).toBe('linux-deb')
    expect(catalogPlatformForShape('linux-appimage', { type: 'none', reason: 'not-appimage' })).toBe('linux-appimage')
    expect(catalogPlatformForShape('win-x64', { type: 'nsis' })).toBe('win-x64')
  })
})
