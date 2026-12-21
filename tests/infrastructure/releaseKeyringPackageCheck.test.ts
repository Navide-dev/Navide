import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { parse } from 'yaml'
import { findAsars, KEYRING_BINDINGS } from '../../scripts/check-packaged-keyring.mjs'

type Step = { name?: string; run?: string }
type Job = { steps?: Step[] }

// The credential vault keeps secrets through @napi-rs/keyring, a native
// module: every packaged platform must prove it ships and loads.
const workflow = parse(readFileSync('.github/workflows/release.yml', 'utf8')) as { jobs: Record<string, Job> }
const BUILDS = ['--mac --arm64', '--linux --x64', '--linux --arm64', '--win --x64', '--win --arm64']
const builds = (run: string | undefined, target: string): boolean =>
  run !== undefined && new RegExp(`electron-builder(?:/cli\\.js)? ${target} `).test(run)

describe('release workflow: packaged credential store binding', () => {
  it.each(BUILDS)('checks the keyring binding after electron-builder %s', (build) => {
    const jobs = Object.values(workflow.jobs).filter(job => job.steps?.some(step => builds(step.run, build)))
    expect(jobs).toHaveLength(1)
    const steps = jobs[0].steps!
    const built = steps.findIndex(step => builds(step.run, build))
    const checked = steps.findIndex(step => step.run?.trim() === 'node scripts/check-packaged-keyring.mjs')
    expect(checked).toBeGreaterThan(built)
  })

  it('knows the binding of every platform the release packages', () => {
    expect(KEYRING_BINDINGS).toMatchObject({
      'darwin-arm64': 'keyring-darwin-arm64',
      'win32-x64': 'keyring-win32-x64-msvc',
      'win32-arm64': 'keyring-win32-arm64-msvc',
      'linux-x64': 'keyring-linux-x64-gnu',
      'linux-arm64': 'keyring-linux-arm64-gnu',
    })
  })
})

describe('findAsars', () => {
  let dir: string
  afterEach(() => { if (dir) rmSync(dir, { recursive: true, force: true }) })

  it('finds the app.asar of a macOS bundle and of an unpacked Windows or Linux build', () => {
    dir = mkdtempSync(join(tmpdir(), 'keyring-check-'))
    const mac = join(dir, 'mac-arm64', 'Navide.app', 'Contents', 'Resources')
    const win = join(dir, 'win-unpacked', 'resources')
    mkdirSync(join(mac, 'app.asar.unpacked'), { recursive: true })
    mkdirSync(win, { recursive: true })
    writeFileSync(join(mac, 'app.asar'), '')
    writeFileSync(join(win, 'app.asar'), '')
    expect(findAsars(dir).sort()).toEqual([join(mac, 'app.asar'), join(win, 'app.asar')].sort())
    expect(findAsars(join(dir, 'missing'))).toEqual([])
  })
})
