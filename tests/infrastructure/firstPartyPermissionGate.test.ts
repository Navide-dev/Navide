import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { checkPermissionGate, permissionChanges } from '../../scripts/first-party-permission-gate.mjs'

// A new version of an App-bundled first-party plugin that asks for more than
// the bundled copy is held as needs-approval by every App that bundles it, so
// publishing one needs --allow-permission-change.
const ID = 'navide.mini-ide'
const lock = { plugins: { [ID]: { version: '1.0.11' } } }

const manifest = (version: string, system: string[], engines = { navide: '>=0.2.40' }) => ({
  id: ID,
  version,
  engines,
  permissions: { system, network: { hosts: ['example.com'] } },
})

function fakeRegistry(published: Record<string, ReturnType<typeof manifest>>, yanked: string[] = []) {
  const asked: string[] = []
  return {
    asked,
    registry: {
      versions: async () => Object.keys(published).map((version) => ({ version, yanked: yanked.includes(version) })),
      manifest: async (_id: string, version: string) => {
        asked.push(version)
        return published[version]
      },
    },
  }
}

describe('first-party permission gate', () => {
  it('refuses a bundled plugin whose system permissions grow, and prints the difference', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs', 'ui']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.1.0', ['fs', 'ui', 'agents'])],
      lock,
      registry,
      allowChange: false,
    })
    expect(result.ok).toBe(false)
    expect(result.report).toContain('permissions.system: added "agents"')
    expect(result.report).toContain('needs-approval')
    expect(result.report).toContain('--allow-permission-change')
  })

  it('passes a version whose permissions and engines are unchanged', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs', 'ui']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.0.12', ['ui', 'fs'])],
      lock,
      registry,
      allowChange: false,
    })
    expect(result.ok).toBe(true)
    expect(result.report).not.toContain('WARNING')
    expect(result.report).toContain('match 1.0.11')
  })

  it('lets a change through with --allow-permission-change and prints a warning with the impact', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs', 'ui']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.1.0', ['fs', 'ui', 'agents'])],
      lock,
      registry,
      allowChange: true,
    })
    expect(result.ok).toBe(true)
    expect(result.report).toContain('WARNING: publishing anyway (--allow-permission-change)')
    expect(result.report).toContain('permissions.system: added "agents"')
    expect(result.report).toContain('needs-approval')
  })

  it('compares against the previous Registry version too, not only the bundled one', async () => {
    const { registry, asked } = fakeRegistry({
      '1.0.11': manifest('1.0.11', ['fs']),
      '1.1.0': manifest('1.1.0', ['fs', 'agents']),
      '1.1.1': manifest('1.1.1', ['fs', 'agents', 'secrets']),
    }, ['1.1.1'])
    const result = await checkPermissionGate({
      manifests: [manifest('1.1.2', ['fs', 'agents'])],
      lock,
      registry,
      allowChange: false,
    })
    // 1.1.1 is yanked, so the previous Registry version is 1.1.0.
    expect(asked.sort()).toEqual(['1.0.11', '1.1.0'])
    expect(result.ok).toBe(false)
    expect(result.report).toContain('differ from 1.0.11 (bundled with the App)')
    expect(result.report).toContain('match 1.1.0 (previous version on the Registry)')
  })

  it('gates an engines change', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.0.12', ['fs'], { navide: '>=0.2.53' })],
      lock,
      registry,
      allowChange: false,
    })
    expect(result.ok).toBe(false)
    expect(result.report).toContain('engines.navide: ">=0.2.40" -> ">=0.2.53"')
  })

  it('leaves a plugin the App does not bundle alone', async () => {
    const { registry, asked } = fakeRegistry({})
    const result = await checkPermissionGate({
      manifests: [{ ...manifest('2.0.0', ['agents']), id: 'navide.devmap' }],
      lock,
      registry,
      allowChange: false,
    })
    expect(result.ok).toBe(true)
    expect(asked).toEqual([])
  })

  it('reports removed and changed nested permissions', () => {
    expect(permissionChanges(
      { permissions: { system: ['fs', 'web'], network: { hosts: ['a.test'] } } },
      { permissions: { system: ['fs'], network: { hosts: ['a.test', 'b.test'] } } },
    )).toEqual([
      { path: 'permissions.network.hosts', change: 'added "b.test"' },
      { path: 'permissions.system', change: 'removed "web"' },
    ])
  })

  it('runs in the publish script before anything is signed', () => {
    const script = readFileSync(join(__dirname, '../../scripts/publish-first-party-plugins.sh'), 'utf8')
    const packagePath = script.slice(script.indexOf('if [ -n "$PACKAGE" ]; then'))
    expect(packagePath.indexOf('permission_gate "$PACKAGE"')).toBeGreaterThan(-1)
    expect(packagePath.indexOf('permission_gate "$PACKAGE"')).toBeLessThan(packagePath.indexOf('publish_vsix'))
    const runPath = script.slice(script.indexOf('if [ -n "$RUN_ID" ]; then'))
    expect(runPath.indexOf('permission_gate "${RUN_PACKAGES[@]}"')).toBeGreaterThan(-1)
    expect(runPath.indexOf('permission_gate "${RUN_PACKAGES[@]}"')).toBeLessThan(runPath.indexOf('publish_vsix'))
  })
})
