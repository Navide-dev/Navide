import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// App.vue is too large to mount, so — as App.paneMute.test.ts does — these pin
// the wiring of the per-pane favorite heart by reading the source. The heart
// is one flag shown in three places (pane header, sidebar row, pane card), it
// rides along wherever the mute does (persisted record, restore, rebuild), and
// the favorites tab survives every place that resets an unknown active tab.

const root = process.cwd()
const appSource = readFileSync(resolve(root, 'src/renderer/src/App.vue'), 'utf8')
const controlPaneSource = readFileSync(resolve(root, 'src/renderer/src/components/ControlPane.vue'), 'utf8')
const terminalPaneSource = readFileSync(resolve(root, 'src/renderer/src/components/TerminalPane.vue'), 'utf8')
const heartSource = readFileSync(resolve(root, 'src/renderer/src/components/PaneFavoriteHeart.vue'), 'utf8')

function fn(name: string): string {
  const at = appSource.indexOf(`function ${name}(`)
  if (at < 0) throw new Error(`${name} not found`)
  return appSource.slice(at, appSource.indexOf('\n}', at) + 2)
}

function count(needle: string): number {
  return appSource.split(needle).length - 1
}

describe('per-pane favorite wiring in App.vue', () => {
  it('toggling persists to the pane record in its own workspace', () => {
    expect(fn('persistPaneFavorite')).toContain("backend.send('project.set_pane_favorite'")
    expect(fn('persistPaneFavorite')).toContain('workspace_path: pane.workspacePath')
    expect(fn('togglePaneFavorite')).toContain('persistPaneFavorite(id, next)')
    expect(fn('projectPaneFromActive')).toContain('is_favorite: isPaneFavorite(pane.id)')
  })

  it('all three hearts toggle the same flag', () => {
    expect(appSource).toContain(':toggle-favorite="() => togglePaneFavorite(p.id)"')
    expect(appSource).toContain(':favorite="isPaneFavorite(p.id)"')
    expect(appSource).toContain('@toggle-favorite="togglePaneFavorite"')
    expect(appSource).toContain('@toggle="togglePaneFavorite(p.id)"')
    expect(appSource).toContain('isFavorite: isPaneFavorite(p.id)')
    expect(controlPaneSource).toContain("@toggle=\"emit('toggle-favorite', p.id)\"")
    expect(terminalPaneSource).toContain('@toggle="toggleFavorite()"')
  })

  it('the card heart is on the sidebar layout list only', () => {
    const start = appSource.indexOf('class="auto-meeting-list"')
    const end = appSource.indexOf('class="spotlight-strip"', start)
    expect(appSource.slice(start, end)).toContain('<PaneFavoriteHeart')
    expect(count('<PaneFavoriteHeart')).toBe(1)
  })

  it('restore re-applies the heart wherever the mute is re-applied', () => {
    expect(count('if (saved.is_favorite) setPaneFavorite(saved.pane_id, true)')).toBe(1)
    expect(count('if (saved.is_favorite) setPaneFavorite(paneId, true)')).toBe(1)
    expect(appSource).toContain('const wasFavorite = isPaneFavorite(paneId)')
    expect(appSource).toContain('if (wasFavorite) {\n      setPaneFavorite(newId, true)\n      persistPaneFavorite(newId, true)\n    }')
  })

  it('a rebuild carries the heart to the replacement id, written after the re-keying spawn', () => {
    for (const name of ['rebuildPaneViaResume', 'rebuildPaneClean']) {
      const src = fn(name)
      expect(src, name).toContain('favorite: isPaneFavorite(paneId)')
      expect(src, name).toContain('if (snap.favorite) setPaneFavorite(newId, true)')
      const persistAt = src.indexOf('if (snap.favorite) persistPaneFavorite(newId, true)')
      const spawnAt = src.lastIndexOf("sendQuiet<ProjectPayload>('pipeline.slot_spawn'")
      expect(persistAt, name).toBeGreaterThan(spawnAt)
      expect(spawnAt, name).toBeGreaterThan(0)
      expect(src, name).toContain('setPaneMuted(paneId, false)\n      setPaneFavorite(paneId, false)')
    }
  })

  it('a reused pipeline slot record is cleared before onKill, like the mute', () => {
    const activate = fn('activateStage')
    const clearAt = activate.indexOf('for (const paneId of unrealizedPaneIds) persistPaneFavorite(paneId, false)')
    const killAt = activate.indexOf('unrealizedPaneIds.map((paneId) => onKill(paneId, { markRemoved: false }))')
    expect(clearAt).toBeGreaterThan(0)
    expect(killAt).toBeGreaterThan(clearAt)
    expect(fn('onKill')).not.toContain('persistPaneFavorite')
    expect(fn('onKill')).toContain('if (!keepInList) setPaneFavorite(paneId, false)')
  })

  it('the favorites tab is kept by every check that resets an unknown tab', () => {
    expect(appSource).toContain('const tabStillExists = activeTab.value === FAVORITES_TAB || stageTabs.value.some(')
    expect(appSource).toContain('const activeHasPanes = activeTab.value === FAVORITES_TAB\n        ? favoritePaneIdsInView.value.size > 0')
  })

  it('the tab shows the hearted panes of the workspace on screen, never a detached window', () => {
    expect(appSource).toContain('new Set(panesInView.value.filter((p) => isPaneFavorite(p.id)).map((p) => p.id))')
    expect(appSource).toContain('favoriteIds: favoritePaneIdsInView.value')
    expect(appSource).toContain(':show-favorites="!isDetachedWindow && (favoritePaneIdsInView.size > 0 || activeTab === FAVORITES_TAB)"')
  })
})

describe('an unhearted heart stays hidden until its row is hovered', () => {
  it('the heart hides itself unless hearted or focused', () => {
    expect(heartSource).toContain('.pane-fav-heart:not(.on):not(:focus-visible) {\n  opacity: 0;')
  })

  it('each host reveals it on hover', () => {
    expect(terminalPaneSource).toContain('.pane-header:hover :deep(.pane-fav-heart) {\n  opacity: 1;')
    expect(controlPaneSource).toContain('.agent-line:hover :deep(.pane-fav-heart) {\n  opacity: 1;')
    expect(appSource).toContain('.meeting-item:hover :deep(.pane-fav-heart) {\n  opacity: 1;')
  })
})

describe('a pane opened on the favorites tab is not hidden by it', () => {
  it('follows the new pane to the tab it landed on', () => {
    const follow = fn('followSpawnOffFavorites')
    expect(follow).toContain('if (activeTab.value !== FAVORITES_TAB || isPaneFavorite(paneId)) return')
    expect(follow).toContain('revealPaneTab(paneId)')
  })

  it('every user spawn path runs it', () => {
    const at = (name: string, next: string) => appSource.slice(appSource.indexOf(`async function ${name}(`), appSource.indexOf(`async function ${next}(`))
    expect(at('onAcpSpawn', 'onManualSpawn')).toContain('if (paneId && onScreen) followSpawnOffFavorites(paneId)')
    expect(fn('onManualSpawn')).toContain('if (paneId && onScreen) followSpawnOffFavorites(paneId)')
    expect(fn('onManualResume')).toContain('if (paneId) followSpawnOffFavorites(paneId)')
  })
})
