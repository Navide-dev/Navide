import { describe, expect, it } from 'vitest'
import { pluginIdForLayoutView, resolveViewDeclarations } from './legacyViewDeclarations'

describe('legacy view declarations', () => {
  it('names the plugin that owns each fixed layout view', () => {
    expect(pluginIdForLayoutView('git')).toBe('navide.git')
    expect(pluginIdForLayoutView('plans')).toBe('navide.plans')
    expect(pluginIdForLayoutView('explorer')).toBeUndefined()
  })

  it('falls back to the default placement for a view that declares nothing', () => {
    expect(resolveViewDeclarations({ contributionKey: 'acme.x.left', location: 'left' }, false))
      .toEqual({ sidebar: { pinned: false, order: null } })
    expect(resolveViewDeclarations({ contributionKey: 'acme.x.window', location: 'window' }, false))
      .toEqual({ launcher: { titlebar: true } })
    expect(resolveViewDeclarations({ contributionKey: 'acme.x.main', location: 'main' }, false)).toEqual({})
  })

  it('applies the legacy table only to first-party packages', () => {
    expect(resolveViewDeclarations({ contributionKey: 'navide.plans.window', location: 'window' }, true))
      .toEqual({ launcher: { titlebar: false } })
    expect(resolveViewDeclarations({ contributionKey: 'navide.plans.window', location: 'window' }, false))
      .toEqual({ launcher: { titlebar: true } })
    expect(resolveViewDeclarations({ contributionKey: 'navide.git.left', location: 'left' }, false).sidebar?.layoutView)
      .toBeUndefined()
  })

  it('lets an official window view override the legacy launcher by declaring one', () => {
    expect(resolveViewDeclarations({ contributionKey: 'navide.plans.window', location: 'window', launcher: { titlebar: true } }, true))
      .toEqual({ launcher: { titlebar: true } })
  })
})
