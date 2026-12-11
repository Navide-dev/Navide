import { describe, expect, it } from 'vitest'
import { heldWorkspaceRestoreMode, type RestoreScope, type ResumeBehavior } from '../resumeBehavior'

// A workspace a window holds but is not showing used to get placeholders only:
// its cold restore ran when the user first switched to it. After an update
// restart that left the panes live before it down until someone looked
// (2026-12-11: 15 live panes across 9 held workspaces stayed placeholders).
describe('heldWorkspaceRestoreMode', () => {
  const scopes: RestoreScope[] = ['single', 'page', 'tab', 'all', 'auto']
  const behaviors: ResumeBehavior[] = ['always', 'never', 'ask']

  it('brings a held workspace back after an update restart, whatever the settings', () => {
    for (const scope of scopes) {
      for (const behavior of behaviors) {
        expect(heldWorkspaceRestoreMode({ updateRestart: true, scope, behavior })).toBe('restore')
      }
    }
  })

  it('brings back the panes live at the last close under auto + always', () => {
    expect(heldWorkspaceRestoreMode({ updateRestart: false, scope: 'auto', behavior: 'always' })).toBe('restore')
  })

  it('leaves a held workspace for the switch under any other setting', () => {
    for (const scope of scopes) {
      for (const behavior of behaviors) {
        if (scope === 'auto' && behavior === 'always') continue
        expect(heldWorkspaceRestoreMode({ updateRestart: false, scope, behavior })).toBe('on-switch')
      }
    }
  })
})
