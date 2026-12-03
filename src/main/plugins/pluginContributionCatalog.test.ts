import { describe, expect, it } from 'vitest'
import { buildPluginContributionCatalog, type PluginContributionCatalogEntry } from './pluginContributionCatalog'
import type { PluginLaunchDescriptor } from './frontendPluginManager'

const descriptor = (id: string, views: PluginLaunchDescriptor['views']): PluginLaunchDescriptor => ({
  id,
  packageVersion: '1.0.0',
  requires: [],
  devUrl: '',
  entryFile: `/plugins/${id}/index.html`,
  views,
})

describe('plugin contribution catalog', () => {
  it('sorts packages by id and preserves manifest order within each package', () => {
    const entries = buildPluginContributionCatalog([
      descriptor('zeta.plugin', [
        { id: 'second', contributionKey: 'zeta.plugin.second', kind: 'custom', location: 'left', title: 'Second', entryFile: '/zeta/second.html' },
      ]),
      descriptor('acme.plugin', [
        { id: 'main', contributionKey: 'acme.plugin.main', kind: 'custom', location: 'main', title: 'Main', entryFile: '/acme/main.html' },
        { id: 'left', contributionKey: 'acme.plugin.left', kind: 'custom', location: 'left', title: 'Left', entryFile: '/acme/left.html' },
      ]),
    ])

    expect(entries.map(({ contributionKey }) => contributionKey)).toEqual([
      'acme.plugin.main',
      'acme.plugin.left',
      'zeta.plugin.second',
    ])
  })

  it('does not expose a runtime instance id', () => {
    const [entry] = buildPluginContributionCatalog([
      descriptor('acme.plugin', [
        { id: 'left', contributionKey: 'acme.plugin.left', kind: 'custom', location: 'left', title: 'Left', entryFile: '/acme/left.html' },
      ]),
    ])
    expect(entry).toEqual<PluginContributionCatalogEntry>({
      pluginId: 'acme.plugin',
      packageVersion: '1.0.0',
      contributionKey: 'acme.plugin.left',
      title: 'Left',
      iconFile: null,
      kind: 'custom',
      location: 'left',
      sidebar: { pinned: false, order: null },
      manifestOrder: 0,
    })
    expect('instanceId' in entry).toBe(false)
  })

  it('keeps the Host-verified icon identity internal to the catalog', () => {
    const [entry] = buildPluginContributionCatalog([
      descriptor('acme.plugin', [
        {
          id: 'left',
          contributionKey: 'acme.plugin.left',
          kind: 'custom',
          location: 'left',
          title: 'Left',
          iconFile: '/plugins/acme.plugin/assets/icon.png',
          entryFile: '/plugins/acme.plugin/left.html',
        },
      ]),
    ])

    expect(entry.iconFile).toBe('/plugins/acme.plugin/assets/icon.png')
  })

  it('preserves every approved placement for generic Host composition', () => {
    const locations = ['top', 'bottom', 'right', 'left', 'main', 'window'] as const
    const entries = buildPluginContributionCatalog([
      descriptor('acme.placements', locations.map((location) => ({
        id: location,
        contributionKey: `acme.placements.${location}`,
        kind: 'custom',
        location,
        title: location,
        entryFile: `/plugins/acme.placements/${location}.html`,
      }))),
    ])

    expect(entries.map((entry) => entry.location)).toEqual(locations)
    expect(entries.every((entry) => entry.pluginId === 'acme.placements')).toBe(true)
  })

  it('preserves strict composition metadata for Host routing', () => {
    const [entry] = buildPluginContributionCatalog([
      descriptor('acme.composed', [{
        id: 'left', contributionKey: 'acme.composed.left', kind: 'custom', location: 'left',
        title: 'Left', entryFile: '/acme/left.html', detailView: 'detail',
        targetSchema: 'schemas/item.json',
        receives: { protocolVersion: 1, locations: ['left', 'detail'], editorTargets: { protocolVersion: 1 } },
      }]),
    ])
    expect(entry).toMatchObject({
      detailView: 'detail',
      targetSchema: 'schemas/item.json',
      receives: { protocolVersion: 1, locations: ['left', 'detail'], editorTargets: { protocolVersion: 1 } },
    })
  })

  it('carries declared sidebar and launcher fields and resolves the legacy table for first-party ids only', () => {
    const views: PluginLaunchDescriptor['views'] = [
      { id: 'left', contributionKey: 'navide.git.left', kind: 'custom', location: 'left', title: 'Git', entryFile: '/g/left.html' },
      { id: 'window', contributionKey: 'navide.git.window', kind: 'custom', location: 'window', title: 'Git', entryFile: '/g/window.html' },
    ]
    const declared = buildPluginContributionCatalog([
      descriptor('acme.tabs', [
        { id: 'left', contributionKey: 'acme.tabs.left', kind: 'custom', location: 'left', title: 'Tabs', entryFile: '/a/left.html', sidebar: { pinned: true, order: 7 } },
        { id: 'window', contributionKey: 'acme.tabs.window', kind: 'custom', location: 'window', title: 'Tabs', entryFile: '/a/window.html', launcher: { titlebar: false } },
      ]),
    ], () => true)
    expect(declared.map((entry) => [entry.sidebar, entry.launcher])).toEqual([
      [{ pinned: true, order: 7 }, undefined],
      [undefined, { titlebar: false }],
    ])

    const firstParty = buildPluginContributionCatalog([descriptor('navide.git', views)], (id) => id === 'navide.git')
    expect(firstParty[0].sidebar).toEqual({ pinned: true, order: 40, layoutView: 'git' })

    const impersonated = buildPluginContributionCatalog([descriptor('navide.git', views)])
    expect(impersonated[0].sidebar).toEqual({ pinned: false, order: null })
    expect(impersonated[0].sidebar?.layoutView).toBeUndefined()
  })

  it('keeps an official package in its layout slot once it declares its own tab', () => {
    const [entry] = buildPluginContributionCatalog([
      descriptor('navide.git', [
        { id: 'left', contributionKey: 'navide.git.left', kind: 'custom', location: 'left', title: 'Git', entryFile: '/g/left.html', sidebar: { pinned: true, order: 3 } },
      ]),
    ], () => true)
    expect(entry.sidebar).toEqual({ pinned: true, order: 3, layoutView: 'git' })
  })
})
