// @vitest-environment happy-dom
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// Mounting App starts backend, terminal, settings, and onboarding lifecycles;
// keep these checks narrow source-text assertions like the other App tests.
const appSource = readFileSync(
  resolve(process.cwd(), 'src/renderer/src/App.vue'),
  'utf8'
)

describe('App change card placement', () => {
  it('hands a pane only what waits on it, and the bell the rest', () => {
    expect(appSource.match(/:change-requests="/g)).toHaveLength(2)
    expect(appSource).toContain(':change-requests="changeRequests.byPane.value[p.id]"')
    expect(appSource).toContain(':change-requests="changeRequests.inBell.value"')
  })

  it('counts a pane as shown only while it is on screen here as a terminal pane', () => {
    const at = appSource.indexOf('const changeCardPaneIds = computed')
    expect(at).toBeGreaterThan(-1)
    const body = appSource.slice(at, appSource.indexOf('\n)\n', at))
    expect(body).toContain('p.realized && onScreenPaneIds.value.has(p.id) && !acp.owns(p.id)')
    expect(body).toContain("floatPaneStyle(p.id).display !== 'none'")
    expect(appSource).toContain('shownPanes: changeCardPaneIds,')
    // Every pane waiting for a folder's answer shows its card, and names it.
    expect(appSource).toContain("if (held?.state === 'waiting') out.set(p.id, held.path)")
    expect(appSource).toContain('startWaits: startWaitFolders,')
    expect(appSource).toContain("paneName: (id) => panes.value.find((p) => p.id === id)?.messagingName ?? '',")
  })

  it('opens the bell from the notice, and goes to the asking pane from its card', () => {
    const at = appSource.indexOf('const changeRequests = useChangeRequests(backend, {')
    expect(at).toBeGreaterThan(-1)
    const body = appSource.slice(at, appSource.indexOf('\n})', at))
    expect(body).toContain("togglePopover('notify')")
    // No status bar, no bell: the notices then stay (useChangeRequests).
    expect(body).toContain('bellShown: computed(() => shellLayout.value.chrome.statusbar)')
    expect(body).toContain("bellOpen: computed(() => openPopover.value === 'notify')")
    expect(body).toContain('showPane: (id) => showAskingPane(id, {')
  })
})
