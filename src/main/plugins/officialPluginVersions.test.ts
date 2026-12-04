import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { isEngineCompatible } from './pluginEngineCompat'
import {
  OFFICIAL_PLUGIN_VERSIONS,
  REGISTRY_SOURCED_OFFICIAL_PLUGINS,
  gitPluginUsesPrivateBridge,
  officialPluginVersion,
  supersedingBundledVersions,
} from './officialPluginVersions'

const sourceDirs: Record<string, string> = {
}

const readJson = (path: string) => JSON.parse(readFileSync(join(process.cwd(), path), 'utf8'))
const appVersion = readJson('package.json').version as string

describe('OFFICIAL_PLUGIN_VERSIONS', () => {
  it('lists exactly the bundled first-party plugins', () => {
    expect(Object.keys(OFFICIAL_PLUGIN_VERSIONS).sort())
      .toEqual([...Object.keys(sourceDirs), ...REGISTRY_SOURCED_OFFICIAL_PLUGINS].sort())
  })

  it('takes every official plugin from the Registry, not from a directory here', () => {
    expect(REGISTRY_SOURCED_OFFICIAL_PLUGINS).toEqual(['navide.git', 'navide.mini-ide', 'navide.browser', 'navide.plans'])
    for (const id of REGISTRY_SOURCED_OFFICIAL_PLUGINS) expect(Object.keys(sourceDirs)).not.toContain(id)
  })

  it.each(Object.entries(sourceDirs))('%s equals its source manifest and package.json', (id, dir) => {
    const manifest = readJson(`${dir}/manifest.json`)
    expect(manifest.id).toBe(id)
    expect(manifest.version).toBe(OFFICIAL_PLUGIN_VERSIONS[id])
    expect(readJson(`${dir}/package.json`).version).toBe(OFFICIAL_PLUGIN_VERSIONS[id])
  })

  it.each(Object.keys(OFFICIAL_PLUGIN_VERSIONS))('%s is not stamped with the App version', (id) => {
    // Every Registry release so far was 0.2.x and stamped with the App
    // version; a decoupled version must sort above all of them, or the update
    // check and the bundled-vs-installed comparison would never pick it.
    expect(OFFICIAL_PLUGIN_VERSIONS[id]).toMatch(/^[1-9]\d*\.\d+\.\d+$/)
  })

  it.each(Object.entries(sourceDirs))('%s declares an engines floor this App satisfies', (_id, dir) => {
    const manifest = readJson(`${dir}/manifest.json`)
    expect(isEngineCompatible(manifest.engines?.navide, appVersion)).toBe(true)
  })

  it('matches official-plugins.lock.json, which fixes the bytes the installer bundles', () => {
    const lock = readJson('official-plugins.lock.json')
    expect(Object.keys(lock.plugins).sort()).toEqual([...REGISTRY_SOURCED_OFFICIAL_PLUGINS].sort())
    for (const id of REGISTRY_SOURCED_OFFICIAL_PLUGINS) {
      expect(lock.plugins[id].version).toBe(OFFICIAL_PLUGIN_VERSIONS[id])
      const digests = Object.values(lock.plugins[id].artifacts)
      expect(digests.length).toBeGreaterThan(0)
      for (const digest of digests) expect(digest).toMatch(/^[0-9a-f]{64}$/)
    }
  })

  it('refuses an id the App does not bundle', () => {
    expect(() => officialPluginVersion('navide.unknown')).toThrow(/not an App-bundled plugin/)
  })
})

describe('supersedingBundledVersions', () => {
  const none = { optedOut: () => false, plansRecoveryForced: false }

  it('lets every bundled copy take part by default', () => {
    expect(supersedingBundledVersions(none)).toEqual(OFFICIAL_PLUGIN_VERSIONS)
  })

  it('leaves an opted-out id to its installed copy', () => {
    expect(supersedingBundledVersions({ ...none, optedOut: (id) => id === 'navide.mini-ide' }))
      .not.toHaveProperty('navide.mini-ide')
  })

  it('leaves Plans to its installed copy under forced legacy Plans recovery', () => {
    const versions = supersedingBundledVersions({ ...none, plansRecoveryForced: true })
    expect(versions).not.toHaveProperty('navide.plans')
    expect(versions).toHaveProperty('navide.git')
  })
})

describe('gitPluginUsesPrivateBridge', () => {
  it('keeps the private bridge below 1.1.0 and for an unparsable version', () => {
    expect(gitPluginUsesPrivateBridge('1.0.11')).toBe(true)
    expect(gitPluginUsesPrivateBridge('0.9.0')).toBe(true)
    expect(gitPluginUsesPrivateBridge('garbage')).toBe(true)
    expect(gitPluginUsesPrivateBridge(undefined)).toBe(true)
    expect(gitPluginUsesPrivateBridge('1.1.0')).toBe(false)
    expect(gitPluginUsesPrivateBridge('1.1.0-beta.1')).toBe(false)
    expect(gitPluginUsesPrivateBridge('2.0.0')).toBe(false)
  })
})
