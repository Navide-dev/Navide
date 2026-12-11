import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { appRules, checkPermissionGate, permissionChanges } from '../../scripts/first-party-permission-gate.mjs'
import { computeDisclosure, diffDisclosure } from '../../src/shared/pluginDisclosure'
import { bundledUpdateNeedsApproval } from '../../src/main/plugins/bundledOfficialRefresh'
import { isManifestV2, manifestHasViews, parseInstalledManifest } from '../../src/main/plugins/pluginManifest'

// A new version of an App-bundled first-party plugin that asks for more than
// the bundled copy is held as needs-approval by every App that bundles it, so
// publishing one needs --allow-permission-change. The gate asks the App's
// own needs-approval rule, so these tests hand it the real functions.
const ID = 'navide.mini-ide'
const lock = { plugins: { [ID]: { version: '1.0.11' } } }
const app = appRules({
  parseInstalledManifest,
  isManifestV2: isManifestV2 as never,
  computeDisclosure: computeDisclosure as never,
  manifestHasViews: manifestHasViews as never,
  diffDisclosure: diffDisclosure as never,
  bundledUpdateNeedsApproval: bundledUpdateNeedsApproval as never,
})
const fixture = JSON.parse(readFileSync(join(__dirname, '../fixtures/navide-mini-ide/manifest.json'), 'utf8'))

const manifest = (version: string, system: string[], engines = { navide: '>=0.2.40' }) => ({
  ...fixture,
  version,
  engines,
  permissions: { ...fixture.permissions, system },
})

// navide.plans has a backend, so it is still a package without its views
// (a package without a view has no `contributes` at all).
const plansFixture = JSON.parse(readFileSync(join(__dirname, '../fixtures/navide-plans/manifest.json'), 'utf8'))
const plans = (version: string, views: boolean) => {
  const { contributes, ...rest } = plansFixture
  return { ...rest, version, ...(views ? { contributes } : {}) }
}
const plansLock = { plugins: { 'navide.plans': { version: '1.2.0' } } }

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
      app,
      allowChange: false,
    })
    expect(result.ok).toBe(false)
    expect(result.report).toContain('permissions.system: added "agents"')
    expect(result.report).toContain('the App holds it as needs-approval: the new version discloses something different')
    expect(result.report).toContain('disclosure: added system agents')
    expect(result.report).toContain('--allow-permission-change')
  })

  it('refuses a version that drops its views, as the App holds that as needs-approval too', async () => {
    const { registry } = fakeRegistry({ '1.2.0': plans('1.2.0', true) } as never)
    const result = await checkPermissionGate({
      manifests: [plans('1.2.1', false)],
      lock: plansLock,
      registry,
      app,
      allowChange: false,
    })
    expect(result.ok).toBe(false)
    expect(result.report).toContain('the App holds it as needs-approval: the views change, or could not be compared')
    expect(result.report).toContain('views: has views -> no views')
  })

  it('refuses a version that adds views', async () => {
    const { registry } = fakeRegistry({ '1.2.0': plans('1.2.0', false) } as never)
    const result = await checkPermissionGate({
      manifests: [plans('1.2.1', true)],
      lock: plansLock,
      registry,
      app,
      allowChange: false,
    })
    expect(result.ok).toBe(false)
    expect(result.report).toContain('the App holds it as needs-approval: the views change, or could not be compared')
    expect(result.report).toContain('views: no views -> has views')
  })

  it('agrees with the App on a change the App alone gates: a wider shell mode', async () => {
    const before = { ...manifest('1.0.11', ['fs', 'ui']), permissions: { system: ['fs', 'ui'] } }
    const after = manifest('1.0.12', ['fs', 'ui'])
    const verdict = app.compare(before, after)
    expect(verdict.reason).toBe('the new version discloses something different')
    expect(verdict.lines).toContain('disclosure: added shell allowlist')
  })

  it('passes a version whose permissions and engines are unchanged', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs', 'ui']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.0.12', ['ui', 'fs'])],
      lock,
      registry,
      app,
      allowChange: false,
    })
    expect(result.ok).toBe(true)
    expect(result.report).not.toContain('WARNING')
    expect(result.report).toContain('permissions, engines and views match 1.0.11')
  })

  it('lets a change through with --allow-permission-change and prints a warning with the impact', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs', 'ui']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.1.0', ['fs', 'ui', 'agents'])],
      lock,
      registry,
      app,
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
      app,
      allowChange: false,
    })
    // 1.1.1 is yanked, so the previous Registry version is 1.1.0.
    expect(asked.sort()).toEqual(['1.0.11', '1.1.0'])
    expect(result.ok).toBe(false)
    expect(result.report).toContain('differs from 1.0.11 (bundled with the App)')
    expect(result.report).toContain('match 1.1.0 (previous version on the Registry)')
  })

  it('gates an engines change', async () => {
    const { registry } = fakeRegistry({ '1.0.11': manifest('1.0.11', ['fs']) })
    const result = await checkPermissionGate({
      manifests: [manifest('1.0.12', ['fs'], { navide: '>=0.2.53' })],
      lock,
      registry,
      app,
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
      app,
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
