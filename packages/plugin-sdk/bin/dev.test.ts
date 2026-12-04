import { existsSync, mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { spawnSync } from 'node:child_process'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { parseDevFolderDeepLink } from '../../../src/shared/deepLink'
import {
  BUILD_MARKER,
  devLinkFor,
  disclosureLines,
  loadedDeveloperFolder,
  navideDevLink,
  runBuild,
  statusEndpoint,
  waitForLoad,
} from './dev.mjs'

const roots: string[] = []
const cli = join(process.cwd(), 'packages/plugin-sdk/bin/navide-plugin.mjs')

function root(): string {
  const directory = realpathSync(mkdtempSync(join(tmpdir(), 'navide-plugin dev-')))
  roots.push(directory)
  return directory
}

function plugin(permissions: Record<string, unknown> = {}): string {
  const directory = join(root(), 'my plugin')
  mkdirSync(join(directory, 'frontend', 'main'), { recursive: true })
  writeFileSync(join(directory, 'frontend', 'main', 'index.html'), '<!doctype html>')
  writeFileSync(join(directory, 'artifact-files.json'), JSON.stringify({ files: ['frontend/main/index.html', 'manifest.json'] }))
  writeFileSync(join(directory, 'manifest.json'), JSON.stringify({
    schemaVersion: 2,
    apiVersion: '^1.0.0',
    id: 'acme.devloop',
    name: 'Dev loop',
    version: '0.1.0',
    publisher: 'acme',
    permissions,
    marketplace: { description: 'A dev fixture.', license: 'MIT' },
    contributes: { views: [{ id: 'main', kind: 'custom', location: 'main', title: 'Dev', entry: 'frontend/main/index.html' }] },
  }))
  return directory
}

function run(args: string[], env: NodeJS.ProcessEnv = {}) {
  const clean = { ...process.env, ...env }
  if (!('NAVIDE_MCP_URL' in env)) delete clean.NAVIDE_MCP_URL
  return spawnSync(process.execPath, [cli, ...args], { encoding: 'utf8', env: clean })
}

// Built at runtime: never a real credential.
const fakeToken = ['dev', 'test', 'token'].join('-')
const endpoint = `http://127.0.0.1:7777/plan-mcp?client=external&t=${fakeToken}`

afterEach(() => {
  for (const directory of roots.splice(0)) rmSync(directory, { recursive: true, force: true })
})

describe('navide-plugin dev link', () => {
  it('names the real absolute folder, percent-encoded, in a link the App accepts', () => {
    const directory = plugin()
    const link = navideDevLink(directory)
    expect(link).toBe(`navide://dev?path=${encodeURIComponent(directory)}`)
    expect(parseDevFolderDeepLink(link)).toEqual({ ok: true, target: { kind: 'dev-folder', path: directory } })
  })

  it('refuses a path whose encoded link Navide would not accept, saying the path is too long', () => {
    // Each non-ASCII character encodes to 9 link characters: 500 of them pass
    // the 1024-character path limit but not the 4096-character link limit.
    const path = `/Users/me/${'資'.repeat(500)}`
    expect(path.length).toBeLessThanOrEqual(1024)
    expect(() => devLinkFor(path)).toThrow(/too long for Navide to open: the link is 4\d{3} characters encoded \(at most 4096\)/)
    expect(() => devLinkFor(`/${'a'.repeat(1100)}`)).toThrow(/the path 1101 characters \(at most 1024\)/)
    const longest = `/${'a'.repeat(1023)}`
    expect(parseDevFolderDeepLink(devLinkFor(longest)).ok).toBe(true)
    expect(() => devLinkFor('//host/share')).toThrow(/network folder/)
  })

  it('refuses a file or a missing folder', () => {
    const directory = plugin()
    expect(() => navideDevLink(join(directory, 'manifest.json'))).toThrow(/is not a folder/)
    expect(() => navideDevLink(join(directory, 'missing'))).toThrow()
  })
})

describe('navide-plugin dev disclosure', () => {
  it('lists what the manifest declares and says nothing is granted', () => {
    const lines = disclosureLines({ id: 'acme.x', version: '1.0.0', permissions: { workspace: 'read' }, backend: { entry: 'backend/x' } })
    expect(lines).toContain('  permission workspace: "read"')
    expect(lines.some((line) => line.includes('backend: backend/x'))).toBe(true)
    expect(lines.join('\n')).toMatch(/grants nothing/)
    expect(disclosureLines({ id: 'acme.x', version: '1.0.0' })).toContain('  permissions: none')
  })
})

describe('navide-plugin dev --build', () => {
  it('writes the build marker only after the command succeeds', () => {
    const directory = plugin()
    runBuild(directory, 'node -e "process.exit(0)"')
    expect(existsSync(join(directory, BUILD_MARKER))).toBe(true)
    const failing = plugin()
    expect(() => runBuild(failing, 'node -e "process.exit(3)"')).toThrow(/failed \(exit 3\)/)
    expect(existsSync(join(failing, BUILD_MARKER))).toBe(false)
  })
})

describe('navide-plugin dev status channel', () => {
  it('is optional and accepts only the local external client URL', () => {
    expect(statusEndpoint({})).toBeNull()
    expect(statusEndpoint({ NAVIDE_MCP_URL: endpoint })).toBe(endpoint)
    expect(() => statusEndpoint({ NAVIDE_MCP_URL: `https://example.com/plan-mcp?client=external&t=${fakeToken}` })).toThrow(/loopback/)
    expect(() => statusEndpoint({ NAVIDE_MCP_URL: 'http://127.0.0.1:7777/plan-mcp' })).toThrow(/external client URL/)
    for (const host of ['localhost', '[::1]']) {
      const url = `http://${host}:7777/plan-mcp?client=external&t=${fakeToken}`
      expect(statusEndpoint({ NAVIDE_MCP_URL: url })).toBe(url)
    }
  })

  it('finds the developer folder entry, fenced strings included', async () => {
    const calls: unknown[] = []
    const fetchImpl = async (_url: string, init: { body: string }) => {
      calls.push(JSON.parse(init.body))
      return {
        ok: true,
        status: 200,
        json: async () => ({ jsonrpc: '2.0', id: 1, result: { structuredContent: { ok: true, items: [
          { id: 'acme.other', source: 'developer-unpacked' },
          { id: '<external>acme.devloop</external>', source: 'developer-unpacked', enabled: true },
        ] } } }),
      }
    }
    expect(await loadedDeveloperFolder(endpoint, 'acme.devloop', fetchImpl)).toMatchObject({ enabled: true })
    expect(calls[0]).toMatchObject({ method: 'tools/call', params: { name: 'plugins_list_installed' } })
  })

  it('waits until the folder loads, and gives up with a hint', async () => {
    const answers = [[], [{ id: 'acme.devloop', source: 'developer-unpacked' }]]
    const fetchImpl = async () => ({ ok: true, status: 200, json: async () => ({ result: { structuredContent: { ok: true, items: answers.shift() ?? [] } } }) })
    const log: string[] = []
    expect(await waitForLoad(endpoint, 'acme.devloop', { fetchImpl, log: (line: string) => log.push(line), sleep: async () => {} })).toBe(true)
    expect(log.at(-1)).toMatch(/is loaded from the folder/)

    let clock = 0
    const never = async () => ({ ok: true, status: 200, json: async () => ({ result: { structuredContent: { ok: true, items: [] } } }) })
    const later: string[] = []
    const loaded = await waitForLoad(endpoint, 'acme.devloop', {
      fetchImpl: never, log: (line: string) => later.push(line), waitMs: 2000, now: () => clock, sleep: async () => { clock += 1000 },
    })
    expect(loaded).toBe(false)
    expect(later.at(-1)).toMatch(/not loaded yet/)
  })

  it('reports an unusable endpoint instead of failing the command', async () => {
    const log: string[] = []
    const fetchImpl = async () => ({ ok: false, status: 401, json: async () => ({}) })
    expect(await waitForLoad(endpoint, 'acme.devloop', { fetchImpl, log: (line: string) => log.push(line) })).toBe(false)
    expect(log[0]).toMatch(/Status check unavailable: .*401/)
  })
})

describe('navide-plugin dev command', () => {
  it('validates, discloses, prints the link and skips the status check without a credential', () => {
    const directory = plugin({ system: ['fs'] })
    const result = run(['dev', directory, '--no-browser'])
    expect(result.status).toBe(0)
    expect(result.stdout).toContain('acme.devloop@0.1.0 declares:')
    expect(result.stdout).toContain(`navide://dev?path=${encodeURIComponent(directory)}`)
    expect(result.stdout).toMatch(/Status: skipped/)
  })

  it('stops on a folder that does not validate, before handing anything over', () => {
    const directory = plugin()
    writeFileSync(join(directory, 'manifest.json'), '{}')
    const result = run(['dev', directory, '--no-browser'])
    expect(result.status).toBe(1)
    expect(result.stdout).not.toContain('navide://dev')
  })

  it('keeps backend-only options to --no-app', () => {
    const directory = plugin()
    const result = run(['dev', directory, '--allow-writes', '--no-browser'])
    expect(result.status).toBe(1)
    expect(result.stderr).toMatch(/--allow-writes applies to `navide-plugin dev --no-app` only/)
    expect(run(['dev', directory, '--no-app', '--no-browser']).stderr).toMatch(/--no-browser does not apply to --no-app/)
  })

  it('refuses a status URL that is not the local external client URL', () => {
    const directory = plugin()
    const result = run(['dev', directory, '--no-browser'], { NAVIDE_MCP_URL: 'https://example.com/plan-mcp' })
    expect(result.status).toBe(1)
    expect(result.stderr).toMatch(/NAVIDE_MCP_URL must be a loopback/)
  })
})
