import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { spawn, spawnSync, type ChildProcess } from 'node:child_process'
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { planSeparation, type SeparationTargets } from './separate-data'
import { buildPs1Script, buildShScript, parseScriptOutcome, psQuote, shQuote, type ScriptJob } from './switch-script'

// The post-quit script is run for real against temp dirs: /bin/sh on macOS
// and Linux, Windows PowerShell on Windows. Nothing outside the temp dir.
const WINDOWS = process.platform === 'win32'
let root: string
const children: ChildProcess[] = []

function put(path: string, content = 'x'): void {
  mkdirSync(dirname(path), { recursive: true })
  writeFileSync(path, content)
}

function targets(): SeparationTargets {
  // Quotes, spaces, $ and backticks: the script must treat paths as data.
  const dataDir = join(root, "app data 使用者", "Agent-Team it's \u2019 $HOME `x`")
  const cliProfilesDir = join(root, 'home', '.navide', 'cli-profiles')
  const workspace = join(root, 'projects', 'alpha')
  put(join(dataDir, 'navide.db'), 'main-db')
  put(join(cliProfilesDir, 'claude', 'acc1', 'oauth-account.json'), '{}')
  put(join(workspace, '.agent-team', 'navide.db'), 'project-db')
  return { dataDir, userDataDir: dataDir, cliProfilesDir, workspaceDirs: [workspace] }
}

/** A process standing in for the App; its PID is kept so only it is ever killed. */
function fakeApp(seconds: number): number {
  const child = WINDOWS
    ? spawn('powershell.exe', ['-NoProfile', '-Command', `Start-Sleep -Seconds ${seconds}`], { stdio: 'ignore' })
    : spawn('/bin/sh', ['-c', `sleep ${seconds}`], { stdio: 'ignore' })
  children.push(child)
  return child.pid as number
}

function touchCommand(path: string): string[] {
  return WINDOWS
    ? ['powershell.exe', '-NoProfile', '-Command', `New-Item -ItemType File -Force -Path '${path}' | Out-Null`]
    : ['/bin/sh', '-c', `touch '${path}'`]
}

function failCommand(code: number): string[] {
  return WINDOWS ? ['cmd.exe', '/c', `exit ${code}`] : ['/bin/sh', '-c', `exit ${code}`]
}

function job(overrides: Partial<ScriptJob>): ScriptJob {
  return {
    jobId: 'job-1',
    kind: 'install',
    appPid: fakeApp(0),
    version: '0.2.13',
    moves: [],
    outcomePath: join(root, 'outcome.json'),
    waitSeconds: 10,
    install: { type: 'command', argv: touchCommand(join(root, 'installed')) },
    verify: null,
    heldSettingsFile: null,
    launchAfter: touchCommand(join(root, 'launched')),
    relaunch: touchCommand(join(root, 'relaunched')),
    ...overrides,
  }
}

/**
 * Runs the script without blocking the event loop, so Node keeps reaping the
 * fake App: a blocked loop leaves it a zombie that still answers `kill -0`.
 */
function run(j: ScriptJob): Promise<number> {
  const dir = join(root, 'navide-version-switch-test')
  mkdirSync(dir, { recursive: true })
  let child: ChildProcess
  if (WINDOWS) {
    const file = join(dir, 'switch.ps1')
    writeFileSync(file, `\uFEFF${buildPs1Script(j)}`)
    child = spawn('powershell.exe', ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', file], { stdio: 'ignore' })
  } else {
    const file = join(dir, 'switch.sh')
    writeFileSync(file, buildShScript(j))
    child = spawn('/bin/sh', [file], { stdio: 'ignore' })
  }
  return new Promise((resolve) => child.on('close', (code) => resolve(code ?? -1)))
}

async function eventually(path: string): Promise<boolean> {
  for (let i = 0; i < 50; i++) {
    if (existsSync(path)) return true
    await new Promise((r) => setTimeout(r, 100))
  }
  return false
}

function outcome(): ReturnType<typeof parseScriptOutcome> {
  return parseScriptOutcome(readFileSync(join(root, 'outcome.json'), 'utf-8'))
}

beforeEach(() => {
  root = mkdtempSync(join(tmpdir(), 'version-switch-script-'))
})

afterEach(async () => {
  for (const child of children.splice(0)) if (child.exitCode === null) child.kill()
  // A started App (a detached touch here) may still be writing.
  for (let attempt = 0; ; attempt++) {
    try {
      rmSync(root, { recursive: true, force: true })
      return
    } catch (error) {
      if (attempt >= 20) throw error
      await new Promise((r) => setTimeout(r, 100))
    }
  }
})

describe('quoting', () => {
  it('doubles every quote PowerShell reads as a single quote', () => {
    expect(psQuote("a'b\u2018c\u2019d\u201Ae\u201Bf")).toBe("'a''b\u2018\u2018c\u2019\u2019d\u201A\u201Ae\u201B\u201Bf'")
  })

  it('closes and reopens the sh quote around a single quote', () => {
    expect(shQuote("it's")).toBe(`'it'\\''s'`)
  })

  it('refuses a team id that is not one', () => {
    expect(() =>
      buildShScript(job({ install: { type: 'mac-zip', zip: '/z', bundlePath: '/b', teamId: 'X" or true' } })),
    ).toThrow(/team id/)
  })
})

describe('post-quit switch script', { timeout: 30_000 }, () => {
  it('waits for the App, moves the data aside, then installs', async () => {
    const t = targets()
    const moves = planSeparation(t, 'S1')
    expect(await run(job({ appPid: fakeApp(1), moves }))).toBe(0)
    expect(existsSync(t.dataDir)).toBe(false)
    expect(readFileSync(join(`${t.dataDir}-kept-S1`, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(existsSync(join(root, 'installed'))).toBe(true)
    expect(outcome()).toMatchObject({ jobId: 'job-1', status: 'ok' })
    expect(await eventually(join(root, 'launched'))).toBe(true)
    expect(existsSync(join(root, 'relaunched'))).toBe(false)
  })

  it('installs a green or yellow version without moving anything', async () => {
    const t = targets()
    expect(await run(job({}))).toBe(0)
    expect(existsSync(join(t.dataDir, 'navide.db'))).toBe(true)
    expect(existsSync(join(root, 'installed'))).toBe(true)
  })

  it('does not install when a rename fails, puts every earlier move back and starts the current App', async () => {
    const t = targets()
    const moves = planSeparation(t, 'S1')
    // The third rename fails after two succeeded (its target folder is gone).
    moves[2] = { ...moves[2], to: join(root, 'missing-dir', 'navide.db') }
    expect(await run(job({ moves }))).toBe(1)
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(existsSync(join(t.cliProfilesDir, 'claude', 'acc1', 'oauth-account.json'))).toBe(true)
    expect(existsSync(`${t.dataDir}-kept-S1`)).toBe(false)
    expect(existsSync(join(root, 'installed'))).toBe(false)
    expect(outcome()).toMatchObject({ status: 'failed', failure: 'separate-data-failed', stage: 'move' })
    expect(await eventually(join(root, 'relaunched'))).toBe(true)
  })

  it('never moves onto something that already exists', async () => {
    const t = targets()
    put(join(`${t.dataDir}-kept-S1`, 'other'), 'keep')
    expect(await run(job({ moves: planSeparation(t, 'S1') }))).toBe(1)
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(readFileSync(join(`${t.dataDir}-kept-S1`, 'other'), 'utf-8')).toBe('keep')
    expect(existsSync(join(root, 'installed'))).toBe(false)
  })

  it('does nothing when the App does not exit in time', async () => {
    const t = targets()
    expect(await run(job({ appPid: fakeApp(30), waitSeconds: 1, moves: planSeparation(t, 'S1') }))).toBe(1)
    expect(existsSync(join(t.dataDir, 'navide.db'))).toBe(true)
    expect(existsSync(join(root, 'installed'))).toBe(false)
    expect(outcome()).toMatchObject({ status: 'failed', failure: 'separate-data-failed', stage: 'wait' })
    expect(existsSync(join(root, 'relaunched'))).toBe(false)
  })

  it('puts the data back when the installer fails', async () => {
    const t = targets()
    const moves = planSeparation(t, 'S1')
    expect(await run(job({ moves, install: { type: 'command', argv: failCommand(3) } }))).toBe(1)
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(readFileSync(join(t.workspaceDirs[0], '.agent-team', 'navide.db'), 'utf-8')).toBe('project-db')
    expect(outcome()).toMatchObject({ status: 'failed', failure: 'install-failed', stage: 'install' })
    expect(await eventually(join(root, 'relaunched'))).toBe(true)
  })

  it('reattaches: moves back and starts the current App', async () => {
    const t = targets()
    const moves = planSeparation(t, 'S1')
    await run(job({ moves }))
    const back = moves.map((m) => ({ from: m.to, to: m.from }))
    expect(await run(job({ kind: 'reattach', moves: back, install: null }))).toBe(0)
    expect(readFileSync(join(t.dataDir, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(outcome()).toMatchObject({ status: 'ok' })
    expect(await eventually(join(root, 'relaunched'))).toBe(true)
  })

  it('writes "notify only" into the fresh settings of a red version before installing', async () => {
    const t = targets()
    const held = join(t.dataDir, 'updater-settings.json')
    expect(await run(job({ moves: planSeparation(t, 'S1'), heldSettingsFile: held }))).toBe(0)
    expect(JSON.parse(readFileSync(held, 'utf-8'))).toEqual({ autoDownload: false })
    // The original settings went aside untouched with the rest of the data.
    expect(existsSync(join(`${t.dataDir}-kept-S1`, 'navide.db'))).toBe(true)
  })

  it('writes the outcome before it starts the installed version', async () => {
    const seen = join(root, 'seen.json')
    // Renamed once it is whole: a copy is there before its content is.
    const partial = `${seen}.part`
    const copy = WINDOWS
      ? ['powershell.exe', '-NoProfile', '-Command', `Copy-Item -LiteralPath '${join(root, 'outcome.json')}' -Destination '${partial}'; Move-Item -LiteralPath '${partial}' -Destination '${seen}'`]
      : ['/bin/sh', '-c', `cp '${join(root, 'outcome.json')}' '${partial}' && mv '${partial}' '${seen}'`]
    expect(await run(job({ launchAfter: copy }))).toBe(0)
    expect(await eventually(seen)).toBe(true)
    expect(parseScriptOutcome(readFileSync(seen, 'utf-8'))).toMatchObject({ status: 'ok' })
  })

  it('checks the installer against its sha512 before touching anything', async () => {
    const t = targets()
    const installer = join(root, 'installer.bin')
    writeFileSync(installer, 'payload')
    const moves = planSeparation(t, 'S1')
    expect(await run(job({ moves, verify: { file: installer, sha512Hex: '0'.repeat(128) } }))).toBe(1)
    expect(existsSync(join(t.dataDir, 'navide.db'))).toBe(true)
    expect(existsSync(join(root, 'installed'))).toBe(false)
    expect(outcome()).toMatchObject({ status: 'failed', failure: 'checksum-mismatch', stage: 'verify' })
    expect(await eventually(join(root, 'relaunched'))).toBe(true)

    const good = createHash('sha512').update('payload').digest('hex')
    // With the outcome, so a failure says which stage stopped it.
    const code = await run(job({ moves, verify: { file: installer, sha512Hex: good } }))
    expect({ code, outcome: outcome() }).toMatchObject({ code: 0, outcome: { status: 'ok' } })
  })

  it('says so, and never nests folders, when putting the data back fails', async () => {
    const t = targets()
    const moves = planSeparation(t, 'S1')
    // The failing installer leaves a folder where the data dir has to go back.
    const recreate = WINDOWS
      ? ['powershell.exe', '-NoProfile', '-Command', `New-Item -ItemType Directory -Force -Path ${psQuote(join(t.dataDir, 'x'))} | Out-Null; exit 3`]
      : ['/bin/sh', '-c', `mkdir -p ${shQuote(join(t.dataDir, 'x'))}; exit 3`]
    expect(await run(job({ moves, install: { type: 'command', argv: recreate } }))).toBe(1)
    expect(outcome()).toMatchObject({ status: 'failed', failure: 'install-failed', undo: 'failed' })
    expect(readFileSync(join(`${t.dataDir}-kept-S1`, 'navide.db'), 'utf-8')).toBe('main-db')
    expect(existsSync(join(t.dataDir, `Agent-Team it's ’ $HOME \`x\`-kept-S1`))).toBe(false)
    // The moves that could go back did.
    expect(existsSync(join(t.cliProfilesDir, 'claude', 'acc1', 'oauth-account.json'))).toBe(true)
  })

  it('records, instead of hiding, an installed version that could not be started', () => {
    const script = buildPs1Script(job({ launchAfter: ['C:\\Program Files\\Navide\\Navide.exe'] }))
    // The file is checked, then the install folder searched for Navide*.exe.
    expect(script).toContain("Test-Path -LiteralPath $launch -PathType Leaf")
    expect(script).toContain("-Filter 'Navide*.exe'")
    expect(script).toContain("$script:LaunchState = 'failed'; Write-Outcome 'ok' '' ''")
    expect(parseScriptOutcome('{"jobId":"j","status":"ok","launch":"failed","at":"t"}')).toMatchObject({ launch: 'failed' })
  })

  it.runIf(WINDOWS)('writes launch: failed when the installed version is nowhere to be found', async () => {
    expect(await run(job({ launchAfter: [join(root, 'gone', 'Navide.exe')] }))).toBe(0)
    expect(outcome()).toMatchObject({ status: 'ok', launch: 'failed' })
  })

  it('removes its own temp folder when it is done', async () => {
    expect(await run(job({}))).toBe(0)
    expect(existsSync(join(root, 'navide-version-switch-test'))).toBe(false)
  })

  it.runIf(process.platform === 'darwin')('refuses an unsigned macOS app and leaves the installed one alone', async () => {
    const bundle = join(root, 'Applications', 'Navide.app')
    put(join(bundle, 'Contents', 'Info.plist'), 'current')
    const staging = join(root, 'staging', 'Navide.app')
    put(join(staging, 'Contents', 'Info.plist'), 'other')
    const zip = join(root, 'Navide.zip')
    expect(spawnSync('ditto', ['-c', '-k', '--keepParent', staging, zip]).status).toBe(0)
    expect(await run(job({ install: { type: 'mac-zip', zip, bundlePath: bundle, teamId: 'ABCDE12345' } }))).toBe(1)
    expect(readFileSync(join(bundle, 'Contents', 'Info.plist'), 'utf-8')).toBe('current')
    expect(outcome()).toMatchObject({ failure: 'install-failed' })
  })
})
