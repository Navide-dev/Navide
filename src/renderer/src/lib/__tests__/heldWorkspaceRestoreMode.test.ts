import { describe, expect, it } from 'vitest'
import {
  heldWorkspaceRestoreMode,
  updateRestartPendingIds,
  type RestoreScope,
  type ResumeBehavior,
} from '../resumeBehavior'

// After an update restart every workspace — the one on screen and the held
// ones — brings back only the panes live at the last close; idle-reclaimed
// placeholders stay placeholders. 114 of 175 panes were reclaimed on 2026-12-11
// — taking them all would start ~150 CLIs; the workspace on screen resumed its
// put-away panes too on 2026-12-15 (VM: pending=4 resuming=4).
describe('updateRestartPendingIds', () => {
  const pending = ['live-1', 'reclaimed-1', 'live-2', 'reclaimed-2']
  const live = new Set(['live-1', 'live-2', 'not-pending'])

  it('keeps only the panes live at the last close', () => {
    expect(updateRestartPendingIds(pending, { liveAtLastLaunchIds: live }))
      .toEqual(['live-1', 'live-2'])
  })

  it('brings back nothing when no pane was live', () => {
    expect(updateRestartPendingIds(pending, { liveAtLastLaunchIds: new Set() })).toEqual([])
  })
})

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

  it('brings back only its interrupted panes under always, for a scope that picks from the screen', () => {
    for (const scope of ['single', 'page', 'tab', 'all'] as RestoreScope[]) {
      expect(heldWorkspaceRestoreMode({ updateRestart: false, scope, behavior: 'always', interrupted: true })).toBe('interrupted')
      expect(heldWorkspaceRestoreMode({ updateRestart: false, scope, behavior: 'always', interrupted: false })).toBe('on-switch')
    }
    // Auto already brings back every pane live at the last close.
    expect(heldWorkspaceRestoreMode({ updateRestart: false, scope: 'auto', behavior: 'always', interrupted: true })).toBe('restore')
  })

  it('asks no question early and resumes nothing the user said not to', () => {
    for (const scope of scopes) {
      for (const behavior of ['never', 'ask'] as ResumeBehavior[]) {
        expect(heldWorkspaceRestoreMode({ updateRestart: false, scope, behavior, interrupted: true })).toBe('on-switch')
      }
    }
  })
})
