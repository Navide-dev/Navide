import { describe, it, expect, vi, beforeEach } from 'vitest'
import { EventEmitter } from 'node:events'

// R3-M2: the host token used to ride in the backend's spawn environment, which
// on macOS any same-uid process reads with `ps -E` even after the backend pops
// it. It now goes over stdin, second line after the confirm key. This drives
// startBackend for real (spawn faked) on both spawn paths -- packaged and dev;
// the crash auto-restart respawn calls the same startBackend -- and checks the
// env each one hands the child.

const electron = vi.hoisted(() => ({ isPackaged: false }))
vi.mock('electron', () => ({
  app: {
    get isPackaged() {
      return electron.isPackaged
    },
    getPath: (name: string) => `/fake/${name}`,
    getAppPath: () => '/fake/app',
    getVersion: () => '0.0.0-test',
  },
}))

// Windows only, on the packaged path: never start a real --prewarm here.
vi.mock('./backend-prewarm', () => ({ prewarmBackendOnce: vi.fn(() => false) }))

const killProcessTree = vi.hoisted(() => vi.fn())
vi.mock('./process-tree', () => ({ killProcessTree }))

const spawned = vi.hoisted(() => [] as Array<{ env: Record<string, string | undefined>; stdin: string[] }>)
vi.mock('node:child_process', async (importOriginal) => {
  const real = await importOriginal<typeof import('node:child_process')>()
  return {
    ...real,
    // The login-shell PATH probe: answer "no shell" so the fallback runs.
    execFile: (_file: string, _args: string[], _opts: unknown, cb: (err: Error) => void) => cb(new Error('no shell')),
    spawn: (_cmd: string, _args: string[], opts: { env: Record<string, string | undefined> }) => {
      const stdin: string[] = []
      spawned.push({ env: { ...opts.env }, stdin })
      const proc = Object.assign(new EventEmitter(), {
        pid: 4242,
        exitCode: null,
        kill: () => true,
        stdin: Object.assign(new EventEmitter(), { write: (s: string) => stdin.push(s), end: () => {} }),
        stdout: new EventEmitter(),
        stderr: new EventEmitter(),
      })
      return proc
    },
  }
})

import { startBackend } from './backend'

const CATALOG = { path: '/fake/catalog.json', sha256: 'a'.repeat(64) }

describe('backend spawn environment (R3-M2)', () => {
  beforeEach(() => {
    spawned.length = 0
    // Only Electron defines it; the packaged path joins the exe path under it.
    ;(process as { resourcesPath?: string }).resourcesPath = '/fake/resources'
  })

  for (const isPackaged of [true, false]) {
    it(`never carries the host token in the env (${isPackaged ? 'packaged' : 'dev'})`, async () => {
      electron.isPackaged = isPackaged
      process.env.NAVIDE_BACKEND_HOST_TOKEN = 'inherited-from-a-stale-launcher'
      try {
        // A zero health timeout fails the start right after the spawn, which is
        // all this needs to see.
        await expect(startBackend(0, CATALOG)).rejects.toThrow(/did not become healthy/)
      } finally {
        delete process.env.NAVIDE_BACKEND_HOST_TOKEN
      }
      expect(spawned).toHaveLength(1)
      const { env, stdin } = spawned[0]
      expect(Object.keys(env).filter((k) => k.toUpperCase().includes('HOST_TOKEN'))).toEqual([])
      // Both credentials went over stdin instead, on one line: confirm key,
      // then host token.
      const [handover] = stdin.join('').split('\n')
      const [confirm, host] = handover.split(' ')
      expect(confirm).toMatch(/^[0-9a-f]{64}$/)
      expect(host).toMatch(/^[A-Za-z0-9_-]{43}$/)
      for (const value of Object.values(env)) expect(value).not.toContain(host)
    })
  }
})

// The packaged backend's temp directory lives under the data dir (see
// backend-tmpdir.ts); a dev backend keeps the OS default.
describe('backend spawn environment: temp directory', () => {
  beforeEach(() => {
    spawned.length = 0
    ;(process as { resourcesPath?: string }).resourcesPath = '/fake/resources'
  })

  for (const isPackaged of [true, false]) {
    it(`${isPackaged ? 'points the packaged backend at <data dir>/backend-tmp' : 'leaves a dev backend on the OS temp dir'}`, async () => {
      const { mkdtempSync, existsSync, rmSync } = await import('node:fs')
      const { tmpdir } = await import('node:os')
      const { join } = await import('node:path')
      const dataDir = mkdtempSync(join(tmpdir(), 'navide-spawn-env-'))
      electron.isPackaged = isPackaged
      const before = process.env.AGENT_TEAM_DATA_DIR
      process.env.AGENT_TEAM_DATA_DIR = dataDir
      try {
        await expect(startBackend(0, CATALOG)).rejects.toThrow(/did not become healthy/)
        expect(spawned).toHaveLength(1)
        const { env } = spawned[0]
        if (isPackaged) {
          const expected = join(dataDir, 'backend-tmp')
          expect(env.TMPDIR).toBe(expected)
          expect(env.TMP).toBe(expected)
          expect(env.TEMP).toBe(expected)
          expect(existsSync(expected)).toBe(true)
          // Panes the backend opens get the user's own temp dir back from this.
          const original: Record<string, string> = {}
          for (const key of ['TMPDIR', 'TMP', 'TEMP']) {
            if (process.env[key] !== undefined) original[key] = process.env[key] as string
          }
          expect(JSON.parse(env.AGENT_TEAM_ORIG_TEMP_ENV as string)).toEqual(original)
        } else {
          expect(env.TMPDIR).toBe(process.env.TMPDIR)
          expect(existsSync(join(dataDir, 'backend-tmp'))).toBe(false)
          expect(env.AGENT_TEAM_ORIG_TEMP_ENV).toBeUndefined()
        }
      } finally {
        if (before === undefined) delete process.env.AGENT_TEAM_DATA_DIR
        else process.env.AGENT_TEAM_DATA_DIR = before
        rmSync(dataDir, { recursive: true, force: true })
      }
    })
  }
})
