// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { describeUiAction } from '../../composables/uiActionCatalog'
import { WORKSPACE_SCOPED_ACTIONS } from '../../composables/useUiActionBus'

// The window halves of workspace_reorder_tabs, window_detach_group,
// cli_minimize_pane, cli_collapse_pane and cli_mute_pane, plus the read
// ui.tab.list they address tabs through. App.vue cannot be mounted by this
// suite, so the wiring is asserted against the source: each action reaches the
// SAME function the window's own button, menu or drag calls, and only when the
// state actually has to change.
const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')

function fn(name: string): string {
  const start = appSource.indexOf(`function ${name}(`)
  expect(start, `function ${name} should exist`).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n}\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

function action(id: string): string {
  const start = appSource.indexOf(`registerCommand('${id}'`)
  expect(start, `${id} should be registered`).toBeGreaterThan(-1)
  const end = appSource.indexOf('\n})\n', start)
  expect(end).toBeGreaterThan(start)
  return appSource.slice(start, end)
}

describe('ui.tab.list', () => {
  it('lists the strip the user sees, in its order, with the ids the other tab actions take', () => {
    const body = action('ui.tab.list')
    expect(body).toContain('stageTabShapes.value.map(')
    expect(body).toContain('id: t.key')
    expect(body).toContain('name: t.label')
    expect(body).toContain('reorderable: reorderable.has(t.key)')
    expect(body).toContain("detachable: t.key !== 'manual' && !isDetachedWindow")
  })

  it('counts only real run groups as reorderable — not the manual or an orphan tab', () => {
    const helper = fn('reorderableTabIds')
    expect(helper).toContain('runGroups.value.map((g) => g.id)')
    expect(helper).toContain('stageTabShapes.value.filter((t) => groupIds.has(t.key))')
  })

  it('is a read: no dedicated tool, not workspace-scoped', () => {
    expect(describeUiAction('ui.tab.list').dedicatedTool).toBeUndefined()
    expect(WORKSPACE_SCOPED_ACTIONS.has('ui.tab.list')).toBe(false)
  })
})

describe('ui.tab.reorder — the action behind workspace_reorder_tabs', () => {
  it('moves tabs through the tab drag, reorderRunGroupTab, which persists the order', () => {
    const body = action('ui.tab.reorder')
    expect(body).toContain('reorderRunGroupTab(ids[i], current[i])')
    expect(body).not.toContain('runGroups.value =')
    const drag = fn('reorderRunGroupTab')
    expect(drag).toContain('_saveRunGroups()')
    expect(drag).toContain('void persistTabOrder()')
  })

  it('accepts only a full permutation of the reorderable tabs', () => {
    const body = action('ui.tab.reorder')
    expect(body).toContain('ids.length !== before.length')
    expect(body).toContain('new Set(ids).size !== ids.length')
    expect(body).toContain('ids.some((id) => !before.includes(id))')
    expect(body).toContain('order must list each reorderable tab exactly once')
  })

  it('refuses where the drag would not persist, and answers before/after', () => {
    const body = action('ui.tab.reorder')
    expect(body).toContain('if (isDetachedWindow) throw')
    expect(body).toContain('if (!runGroupsReady.value) throw')
    expect(body).toContain('return { before, after: reorderableTabIds() }')
  })

  it('is gated and acts on the workspace on screen only', () => {
    expect(describeUiAction('ui.tab.reorder').dedicatedTool).toBe('workspace_reorder_tabs')
    expect(WORKSPACE_SCOPED_ACTIONS.has('ui.tab.reorder')).toBe(true)
  })
})

describe('ui.tab.detach — the action behind window_detach_group', () => {
  it("calls the tab menu's own onDetachGroup and reports what main answered", () => {
    const body = action('ui.tab.detach')
    expect(body).toContain('await onDetachGroup(groupId, 120, 120)')
    expect(body).not.toContain('detachGroup?.(')
    expect(body).toContain("if (result?.ok !== true) throw")
    expect(fn('onDetachGroup')).toContain('return window.agentTeam?.detachGroup?.(')
  })

  it("refuses what the tab menu does not offer: the manual tab, a detached window, a tab not on the strip", () => {
    const body = action('ui.tab.detach')
    expect(body).toContain("groupId === 'manual'")
    expect(body).toContain('if (isDetachedWindow) throw')
    expect(body).toContain('stageTabShapes.value.some((t) => t.key === groupId)')
  })

  it('is gated and acts on the workspace on screen only', () => {
    expect(describeUiAction('ui.tab.detach').dedicatedTool).toBe('window_detach_group')
    expect(WORKSPACE_SCOPED_ACTIONS.has('ui.tab.detach')).toBe(true)
  })
})

describe('ui.pane.minimize / ui.pane.collapse / ui.pane.mute', () => {
  it.each([
    ['ui.pane.minimize', 'minimized', 'cli_minimize_pane'],
    ['ui.pane.collapse', 'collapsed', 'cli_collapse_pane'],
    ['ui.pane.mute', 'muted', 'cli_mute_pane'],
  ])('%s takes a pane id and a boolean, refuses an unknown pane, answers before/after', (id, key, tool) => {
    const body = action(id)
    expect(body).toContain(`missingPaneIdMessage('${id}', args)`)
    expect(body).toContain(`typeof a.${key} !== 'boolean'`)
    expect(body).toContain(`unknownPaneIdError('${id}', a.paneId)`)
    expect(body).toContain(`if (before !== a.${key})`)
    expect(body).toContain('return { paneId: a.paneId, before, after:')
    expect(describeUiAction(id).dedicatedTool).toBe(tool)
  })

  it("minimize uses the pane's own minimize and restore buttons", () => {
    const body = action('ui.pane.minimize')
    expect(body).toContain('minimizePane(a.paneId)')
    expect(body).toContain('restorePane(a.paneId)')
  })

  it('collapse uses the sidebar caret, and only folds a pane that has children', () => {
    const body = action('ui.pane.collapse')
    expect(body).toContain('togglePaneCollapsed(a.paneId)')
    expect(body).toContain('?.hasChildren')
    expect(body).toContain('that pane has no child panes to fold')
  })

  it("mute uses the pane's own mute toggle, which also persists it", () => {
    const body = action('ui.pane.mute')
    expect(body).toContain('togglePaneMuted(a.paneId)')
    expect(body).not.toContain('setPaneMuted(')
    expect(fn('togglePaneMuted')).toContain('persistPaneMuted(id, next)')
  })
})
