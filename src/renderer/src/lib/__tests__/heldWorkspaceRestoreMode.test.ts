import { describe, expect, it } from 'vitest'
import {
  heldWorkspaceRestoreMode,
  updateRestartPendingIds,
  type RestoreScope,
  type ResumeBehavior,
} from '../resumeBehavior'

// After an update restart a held workspace brings back only the panes live at
// the last close; idle-reclaimed placeholders stay placeholders. 114 of 175
// panes were reclaimed on 2026-12-11 — taking them all would start ~150 CLIs.
describe('updateRestartPendingIds', () => {
  const pending = ['live-1', 'reclaimed-1', 'live-2', 'reclaimed-2']
  const live = new Set(['live-1', 'live-2', 'not-pending'])

  it('keeps only the panes live at the last close for a held workspace', () => {
    expect(updateRestartPendingIds(pending, { liveOnly: true, liveAtLastLaunchIds: live }))
      .toEqual(['live-1', 'live-2'])
  })

  it('brings back nothing when no pane was live', () => {
    expect(updateRestartPendingIds(pending, { liveOnly: true, liveAtLastLaunchIds: new Set() })).toEqual([])
  })

  it('leaves the workspace on screen taking every placeholder', () => {
    expect(updateRestartPendingIds(pending, { liveOnly: false, liveAtLastLaunchIds: live })).toEqual(pending)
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
})
