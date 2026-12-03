import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it, vi } from 'vitest'
import {
  buildAppContainerArgs,
  createAppContainerWatchdogDeps,
  parseAppContainerStats,
  probeWindowsSandbox,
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

  it('counts only a probe that exits 0 as available', () => {
    const run = vi.fn()
    run.mockReturnValueOnce({ status: 0 }).mockReturnValueOnce({ status: 1 }).mockReturnValueOnce({ status: null, error: new Error('x') })
    expect(probeWindowsSandbox('h.exe', 'C:\\p', run as never)).toBe(true)
    expect(probeWindowsSandbox('h.exe', 'C:\\p', run as never)).toBe(false)
    expect(probeWindowsSandbox('h.exe', 'C:\\p', run as never)).toBe(false)
    expect(run).toHaveBeenCalledWith('h.exe', ['probe', '--dir', 'C:\\p'], expect.objectContaining({ windowsHide: true }))
  })

  it('turns job stats into a tree rooted at the helper', () => {
    const samples = parseAppContainerStats(
      '{"processes":[{"pid":11,"rss":1000,"cpuMs":5},{"pid":12,"rss":2000,"cpuMs":7},{"pid":"x"}]}',
      10,
    )
    const tree = processTree(samples, 10)
    expect(tree.map((sample) => sample.pid)).toEqual([10, 11, 12])
    expect(tree.reduce((sum, sample) => sum + sample.rssBytes, 0)).toBe(3000)
    expect(tree.reduce((sum, sample) => sum + sample.cpuMs, 0)).toBe(12)
    expect(parseAppContainerStats('not json', 10)).toEqual([])
    expect(parseAppContainerStats('{}', 10)).toEqual([])
  })

  it('asks the helper for its own job and reads nothing on failure', async () => {
    const exec = vi.fn((_file: string, _args: string[], _options: unknown, callback: (e: Error | null, out: string) => void) => {
      callback(null, '{"processes":[{"pid":21,"rss":1,"cpuMs":1}]}')
    })
    const deps = createAppContainerWatchdogDeps('h.exe', 'navide.plugin.a', 20, exec as never)
    expect((await deps.listProcesses()).map((sample) => sample.pid)).toEqual([20, 21])
    expect(exec).toHaveBeenCalledWith('h.exe', ['stats', '--name', 'navide.plugin.a', '--pid', '20'], expect.anything(), expect.any(Function))
    exec.mockImplementationOnce((_f, _a, _o, callback) => callback(new Error('gone'), ''))
    expect(await deps.listProcesses()).toEqual([])
  })
})
