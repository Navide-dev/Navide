import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import {
  buildAppContainerArgs,
  createAppContainerWatchdogDeps,
  parseAppContainerStats,
  probeWindowsSandbox,
  removeAppContainer,
  WINDOWS_SANDBOX_HELPER,
  windowsSandboxHelperPath,
} from './pluginBackendSandboxWindows'
import { processTree } from './pluginBackendResourceWatchdog'

const PATHS = {
  packageDir: 'C:\\Navide\\plugins\\acme\\1.0.0',
  dataDir: 'C:\\Navide\\data\\acme',
  entryFile: 'C:\\Navide\\plugins\\acme\\1.0.0\\backend\\acme.exe',
}

describe('Windows sandbox helper', () => {
  it('is found only where the Host ships it (resources/bin, or build/sandbox in a checkout)', () => {
    const root = mkdtempSync(join(tmpdir(), 'sandbox-helper-'))
    try {
      expect(windowsSandboxHelperPath(true, join(root, 'resources'), join(root, 'app'))).toBeNull()
      mkdirSync(join(root, 'resources', 'bin'), { recursive: true })
      writeFileSync(join(root, 'resources', 'bin', WINDOWS_SANDBOX_HELPER), '')
      expect(windowsSandboxHelperPath(true, join(root, 'resources'), join(root, 'app')))
        .toBe(join(root, 'resources', 'bin', WINDOWS_SANDBOX_HELPER))
      // A packaged Host never falls back to a checkout path, and vice versa.
      expect(windowsSandboxHelperPath(false, join(root, 'resources'), join(root, 'app'))).toBeNull()
    } finally {
      rmSync(root, { recursive: true, force: true })
    }
  })

  it('builds the run arguments, with capabilities only when named', () => {
    expect(buildAppContainerArgs(PATHS, 'navide.plugin.a')).toEqual([
      'run', '--name', 'navide.plugin.a', '--read', PATHS.packageDir, '--write', PATHS.dataDir, '--', PATHS.entryFile,
    ])
    expect(buildAppContainerArgs(PATHS, 'n', ['internetClient'])).toContain('--capability')
    expect(() => buildAppContainerArgs({ ...PATHS, entryFile: 'acme.exe' }, 'n')).toThrow()
  })

  it('counts only a probe that exits 0 as available, without blocking', async () => {
    const exec = vi.fn((_file: string, _args: string[], _options: unknown, callback: (e: Error | null) => void) => callback(null))
    expect(await probeWindowsSandbox('h.exe', 'C:\\p', exec as never)).toBe(true)
    exec.mockImplementationOnce((_f, _a, _o, callback) => callback(new Error('exit 1')))
    expect(await probeWindowsSandbox('h.exe', 'C:\\p', exec as never)).toBe(false)
    expect(exec).toHaveBeenCalledWith('h.exe', ['probe', '--dir', 'C:\\p'], expect.objectContaining({ windowsHide: true }), expect.any(Function))
  })

  it('removes a container with its paths, and resolves false when the helper fails', async () => {
    const exec = vi.fn((_file: string, _args: string[], _options: unknown, callback: (e: Error | null) => void) => callback(null))
    expect(await removeAppContainer('h.exe', 'navide.plugin.a', ['C:\\d', 'C:\\dev'], exec as never)).toBe(true)
    expect(exec).toHaveBeenCalledWith(
      'h.exe', ['remove', '--name', 'navide.plugin.a', '--path', 'C:\\d', '--path', 'C:\\dev'], expect.anything(), expect.any(Function),
    )
    exec.mockImplementationOnce((_f, _a, _o, callback) => callback(new Error('121')))
    expect(await removeAppContainer('h.exe', 'navide.plugin.a', [], exec as never)).toBe(false)
    expect(() => removeAppContainer('h.exe', 'n', ['relative'], exec as never)).toThrow()
  })

  it('turns job stats into a tree rooted at the helper', () => {
    const samples = parseAppContainerStats(
      '{"job":true,"assigned":2,"processes":[{"pid":11,"rss":1000,"cpuMs":5},{"pid":12,"rss":2000,"cpuMs":7},{"pid":"x"}]}',
      10,
    )
    const tree = processTree(samples, 10)
    expect(tree.map((sample) => sample.pid)).toEqual([10, 11, 12])
    expect(tree.reduce((sum, sample) => sum + sample.rssBytes, 0)).toBe(3000)
    expect(tree.reduce((sum, sample) => sum + sample.cpuMs, 0)).toBe(12)
  })

  it('reads a gone job as a gone backend, and anything unreadable as the root alone (fail closed)', () => {
    expect(parseAppContainerStats('{"job":false,"assigned":0,"processes":[]}', 10)).toEqual([])
    for (const output of ['', 'not json', '{}', 'null']) {
      expect(processTree(parseAppContainerStats(output, 10), 10).map((sample) => sample.pid)).toEqual([10])
    }
  })

  it('counts processes the helper could not list (more than its buffer), without making them killable', () => {
    const listed = Array.from({ length: 3 }, (_, index) => ({ pid: 100 + index, rss: 1, cpuMs: 0 }))
    const tree = processTree(parseAppContainerStats(JSON.stringify({ job: true, assigned: 5000, processes: listed }), 10), 10)
    expect(tree).toHaveLength(5001)
    expect(tree.filter((sample) => sample.pid < 0)).toHaveLength(4997)
  })

  it('asks the helper for its own job, keeps the root when it fails, and kills only the helper', async () => {
    const exec = vi.fn((_file: string, _args: string[], _options: unknown, callback: (e: Error | null, out: string) => void) => {
      callback(null, '{"job":true,"assigned":1,"processes":[{"pid":21,"rss":1,"cpuMs":1}]}')
    })
    const killRoot = vi.fn()
    const deps = createAppContainerWatchdogDeps('h.exe', 'navide.plugin.a', 20, exec as never, killRoot)
    expect((await deps.listProcesses()).map((sample) => sample.pid)).toEqual([20, 21])
    expect(exec).toHaveBeenCalledWith('h.exe', ['stats', '--name', 'navide.plugin.a', '--pid', '20'], expect.anything(), expect.any(Function))
    exec.mockImplementationOnce((_f, _a, _o, callback) => callback(new Error('timeout'), ''))
    expect((await deps.listProcesses()).map((sample) => sample.pid)).toEqual([20])
    for (const pid of [21, -1, 0, 20]) deps.kill(pid)
    expect(killRoot.mock.calls).toEqual([[20]])
  })
})
