import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { resolveViewDeclarations } from '../../../../shared/legacyViewDeclarations'

const appSource = readFileSync(resolve(process.cwd(), 'src/renderer/src/App.vue'), 'utf8')
const mainSource = readFileSync(resolve(process.cwd(), 'src/main/index.ts'), 'utf8')

describe('titlebar button order', () => {
  // The titlebar's right cluster sits after a flex:1 spacer, so it is pinned to
  // the window's right edge and grows leftward from there. With the plugin
  // buttons appended AFTER the gear, installing or removing a plugin widened
  // the cluster and shifted ↻ and the gear — two built-in controls moving
  // because of something unrelated to them. Leading the cluster instead lets
  // plugins grow into the empty stretch and leaves the built-ins where they
  // are with no plugins at all.
  const at = (needle: string): number => {
    const i = appSource.indexOf(needle)
    expect(i, needle).toBeGreaterThan(-1)
    return i
  }

  it('renders plugin buttons before the built-in titlebar controls', () => {
    const plugins = at('class="titlebar-plugin-actions"')
    expect(plugins).toBeLessThan(at('class="titlebar-gear"'))
    expect(plugins).toBeLessThan(at('class="titlebar-account"'))
    // Reattach too. The workspace switcher is deliberately absent from this
    // list: it left the cluster for the centred identity block, where it reads
    // as Back — see the titlebar-id test below.
    expect(plugins).toBeLessThan(at('@click="reattachThisWindow"'))
  })

  it('keeps the workspace switcher out of the right-hand cluster', () => {
    // It leads .titlebar-id, ahead of the workspace name it takes you out of.
    const id = at('class="titlebar-id"')
    const name = at('class="titlebar-name titlebar-name--ws"')
    const back = at('@click="onSwitchWorkspace"')
    expect(back).toBeGreaterThan(id)
    expect(back).toBeLessThan(name)
    expect(back).toBeLessThan(at('class="titlebar-plugin-actions"'))
  })

  it('reveals the workspace switcher only while the identity block is hovered', () => {
    // Same rule .titlebar-reveal follows. It is what keeps the button
    // clickable: the hover that shows it also swaps the name for the longer
    // path, so a permanently visible button would slide as the row re-centres.
    expect(appSource).toContain('class="titlebar-ws-btn titlebar-back"')
    expect(appSource).toMatch(/\.titlebar-back \{ display: none; \}/)
    expect(appSource).toMatch(/\.titlebar-id:hover \.titlebar-back \{ display: flex; \}/)
    // display:none has to land after .titlebar-ws-btn's display:flex — equal
    // specificity, so the later rule is the only reason it wins.
    expect(appSource.indexOf('.titlebar-back { display: none; }')).toBeGreaterThan(
      appSource.indexOf('.titlebar-ws-btn {')
    )
  })

  it('gives an icon-less plugin button its title\'s first letter and a Host-written disclosure', () => {
    // A letter alone could pass for a native control, so the hover text and
    // accessible name name the plugin, its id, publisher and source, and the
    // K2 dot stays (pluginSourceMark.test.ts covers the text itself).
    const start = at('class="titlebar-plugin-actions"')
    const block = appSource.slice(start, appSource.indexOf('</div>', start))
    expect(block).toContain('<span v-else class="titlebar-plugin-fallback" aria-hidden="true">{{ pluginIconFallback(contribution.title) }}</span>')
    expect(block).not.toContain('◇')
    expect(block).toContain(':title="titlebarPluginLabel(contribution)"')
    expect(block).toContain(':aria-label="titlebarPluginLabel(contribution)"')
    expect(block).toContain('<span v-if="chromeSourceMark(contribution.source)" class="titlebar-plugin-source-mark"')
    expect(appSource).toMatch(
      /function titlebarPluginLabel\(contribution: PluginRegionContribution\): string \{\s*return pluginDisclosureTitle\(i18n\.global\.t, contribution\)\s*\}/
    )
  })

  it('clips the fallback glyph to a fixed box', () => {
    // The glyph is the plugin's own text: one wide character (﷽) must not
    // spill over the gear beside it (review M1 on #644).
    const rule = appSource.match(/\.titlebar-plugin-fallback \{[^}]*\}/)?.[0] ?? ''
    expect(rule).toContain('overflow: hidden')
    expect(rule).toMatch(/width: 14px;[\s\S]*height: 14px;/)
  })

  it('keeps the spacer that pins the cluster right', () => {
    // Without flex:1 the cluster would not be right-aligned and the order
    // above would stop meaning anything.
    expect(appSource).toMatch(/\.titlebar-spacer \{\s*flex: 1/)
  })
})

describe('generic plugin placement boot wiring', () => {
  it('imports PluginRegionHost at runtime and passes the Git failure to ControlPane', () => {
    expect(appSource).toMatch(
      /import PluginRegionHost,\s*\{ type PluginRegionContribution \} from ['"]\.\/components\/PluginRegionHost\.vue['"]/
    )
    expect(appSource).not.toMatch(
      /import type \{ PluginRegionContribution \} from ['"]\.\/components\/PluginRegionHost\.vue['"]/,
    )
    expect(appSource).toContain(':git-activation-failure="gitActivationFailure"')
  })

  it('carries the Git failure and the Plans recovery flag only when they apply', () => {
    expect(mainSource).toMatch(
      /const mainBootParams: Record<string, string> = \{[\s\S]*git_activation_failure: gitActivationFailure[\s\S]*legacy_plans_recovery: '1'/
    )
    expect(mainSource).toContain("loadWindow(win, { window: 'main', ...params, ...mainBootParams })")
  })

  it('passes the Host Plans recovery mode to ControlPane and listens for failures', () => {
    expect(appSource).toContain('legacyPlansRecovery')
    expect(appSource).toContain('onPlansRecoveryChanged')
    expect(appSource).toContain(':legacy-plans-recovery="legacyPlansRecovery"')
    // The reason travels with the event: without it the recovery panel can
    // only show a bare label, and it is what decides whether the storage
    // repair applies at all.
    expect(mainSource).toContain(
      "hostWindow.webContents.send('plans:recoveryChanged', { legacy: true, reason })"
    )
    expect(appSource).toContain(':legacy-plans-recovery-reason="legacyPlansRecoveryReason"')
    // Leaving recovery has to reach the open window as well; before
    // plans:retryV2 nothing ever sent legacy: false.
    expect(mainSource).toContain(
      "hostWindow.webContents.send('plans:recoveryChanged', { legacy: false })"
    )
  })

  it('tracks the Git failure notification in both directions', () => {
    expect(appSource).toMatch(
      /const gitActivationFailure = ref<string \| null>\(new URLSearchParams\(window\.location\.search\)\.get\(['"]git_activation_failure['"]\)\)/
    )
    expect(appSource).toContain('onPluginActivationFailed')
    // Git running again (a retry or a reinstall) must reach the open window
    // too; latching on a failure stranded it on the notice.
    expect(appSource).toContain("if (change.pluginId === 'navide.git') gitActivationFailure.value = change.reason")
    expect(appSource).toContain('stopPluginActivationFailed?.()')
    expect(mainSource).toContain("hostWindow.webContents.send('plugins:activationFailed', { pluginId: 'navide.git', reason })")
  })

  it('uses the typed activation failure listener exposed by preload', () => {
    const preloadSource = readFileSync(resolve(process.cwd(), 'src/preload/index.ts'), 'utf8')
    expect(preloadSource).toContain('onPluginActivationFailed')
    expect(preloadSource).toMatch(/record\.reason === null \|\| typeof record\.reason === 'string'/)
    expect(preloadSource).toContain('removeListener')
  })
})

describe('window plugin contributions filtering', () => {
  it('filters only navide.plans window contributions from the titlebar launcher list', () => {
    // Legacy UX spec: Plans are opened from the Plans side list into a relevant
    // Plan content window; there must be no standalone Plans-list launcher icon
    // in the top-right titlebar.
    expect(appSource).toMatch(
      /const windowPluginContributions = computed\(\(\) =>\s*pluginContributionsByLocation\.value\.window\.filter\(/
    )
    expect(appSource).toContain("(contribution) => contribution.launcher?.titlebar !== false")
  })

  it('keeps programmatic v2 registration usable by passing all plugin-contributions to ControlPane', () => {
    expect(appSource).toContain(':plugin-contributions="pluginContributions"')
  })

  it('excludes navide.plans window contributions while preserving all non-Plans actions', () => {
    // The Host resolves the launcher (legacy table for official packages).
    type TestContribution = { pluginId: string; contributionKey: string; location: string; launcher?: { titlebar: boolean } }
    const withLauncher = (c: Omit<TestContribution, 'launcher'>, firstParty: boolean): TestContribution => ({
      ...c,
      ...resolveViewDeclarations(c, firstParty),
    })
    const sampleContributions: TestContribution[] = [
      withLauncher({ pluginId: 'navide.plans', contributionKey: 'navide.plans.window', location: 'window' }, true),
      withLauncher({ pluginId: 'navide.git', contributionKey: 'navide.git.window', location: 'window' }, true),
      withLauncher({ pluginId: 'custom.tool', contributionKey: 'custom.tool.window', location: 'window' }, false),
    ]
    const filtered = sampleContributions.filter((c) => c.launcher?.titlebar !== false)
    expect(filtered.map((c) => c.contributionKey)).toEqual([
      'navide.git.window',
      'custom.tool.window',
    ])
  })
})

describe('plugin contribution grouping by location', () => {
  // The catalog is the Host's list of every location a manifest may declare.
  // A location without a bucket here made the grouping computed throw
  // ("Cannot read properties of undefined (reading 'push')") the moment a
  // package used it — the built-in navide.git ships a `detail` view.
  const catalogSource = readFileSync(
    resolve(process.cwd(), 'src/main/plugins/pluginContributionCatalog.ts'),
    'utf8'
  )
  const unionMembers = (source: string, pattern: RegExp): string[] => {
    const match = source.match(pattern)
    expect(match, String(pattern)).not.toBeNull()
    return [...match![1].matchAll(/'([a-z]+)'/g)].map((m) => m[1]).sort()
  }
  const catalogLocations = unionMembers(
    catalogSource,
    /export type PluginContributionLocation =([\s\S]*?)\n\n/
  )

  it('has a bucket for every location the catalog can return', () => {
    const grouped = appSource.match(
      /const grouped: Record<PluginRegionLocation, PluginRegionContribution\[\]> = \{([\s\S]*?)\}/
    )
    expect(grouped).not.toBeNull()
    const buckets = [...grouped![1].matchAll(/(\w+): \[\]/g)].map((m) => m[1]).sort()
    expect(catalogLocations).toContain('detail')
    expect(buckets).toEqual(catalogLocations)
  })

  it('declares every catalog location in the renderer and preload types', () => {
    const hostSource = readFileSync(
      resolve(process.cwd(), 'src/renderer/src/components/PluginRegionHost.vue'),
      'utf8'
    )
    const preloadSource = readFileSync(resolve(process.cwd(), 'src/preload/index.ts'), 'utf8')
    expect(unionMembers(hostSource, /export interface PluginRegionContribution \{[\s\S]*?location: ([^\n]*)/)).toEqual(
      catalogLocations
    )
    expect(unionMembers(preloadSource, /listContributions: \(\): Promise<Array<\{[\s\S]*?location: ([^\n]*)/)).toEqual(
      catalogLocations
    )
  })

  it('never renders a detail view as a main-window region', () => {
    // A detail view is mounted only by the receiver that owns it.
    expect(appSource).not.toContain("pluginContributionsAt('detail')")
    expect(appSource).toMatch(
      /function pluginContributionsAt\(location: Exclude<PluginRegionLocation, 'left' \| 'window' \| 'detail'>\)/
    )
  })
})

describe('main plugin views are a stage tab', () => {
  // devmap 0.0.3 was the first package to declare location "main", and the
  // layer it landed in covered the whole stage — tab bar, grid and terminals —
  // with nothing to switch back to. The view is now a tab: hidden until chosen,
  // and never over the tab bar.
  const layerStart = appSource.indexOf('class="plugin-region-layer plugin-region-layer--main"')
  const layerTag = appSource.slice(appSource.lastIndexOf('<div', layerStart), appSource.indexOf('</div>', layerStart))
  const mainCss = appSource.match(/\.plugin-region-layer--main \{[^}]*\}/)?.[0] ?? ''

  it('shows the main layer only while a plugin tab is active', () => {
    expect(layerStart).toBeGreaterThan(-1)
    expect(layerTag).toContain('v-show="activePluginMainKey !== null"')
    expect(layerTag).toContain(':visible="contribution.contributionKey === activePluginMainKey"')
    expect(layerTag).not.toContain(':visible="true"')
  })

  it('keeps the plugin tab state on activeTab and the main views (usePluginMainTab)', () => {
    expect(appSource).toMatch(
      /usePluginMainTab\(\s*activeTab,\s*computed\(\(\) => pluginMainTabs\.value\.map\(\(t\) => t\.key\)\)\s*\)/
    )
  })

  // The three ways to a run-group tab that do not go through the tab bar's
  // click. "+" moves activeTab to the new group, which the composable watches;
  // the other two may ask for the tab already active, so they leave outright.
  const body = (start: string): string => {
    const i = appSource.indexOf(start)
    expect(i, start).toBeGreaterThan(-1)
    return appSource.slice(i, appSource.indexOf('\n}', i))
  }

  it('leaves the plugin tab when "+" creates a run group', () => {
    expect(body('function createRunGroup(')).toContain('activeTab.value = id')
  })

  it('leaves the plugin tab before revealing a pane from the sidebar', () => {
    const reveal = body('function revealPaneTab(')
    expect(reveal.indexOf('leavePluginMainTab()')).toBeGreaterThan(-1)
    // Before the early return for a pane already on the active tab.
    expect(reveal.indexOf('leavePluginMainTab()')).toBeLessThan(reveal.indexOf('return'))
  })

  it('leaves the plugin tab on MCP ui.tab.switch', () => {
    const sw = body("registerCommand('ui.tab.switch'")
    expect(sw.indexOf('leavePluginMainTab()')).toBeGreaterThan(-1)
    expect(sw.indexOf('leavePluginMainTab()')).toBeLessThan(sw.indexOf('activeTab.value = tabId'))
  })

  it('keeps the tab bar mounted when only a main view exists, and wires the plugin tabs', () => {
    expect(appSource).toContain('v-if="stageTabs.length > 0 || pluginContributionsAt(\'main\').length > 0"')
    expect(appSource).toContain(':plugin-tabs="pluginMainTabs"')
    expect(appSource).toContain('@select-plugin-tab="openPluginMainTab"')
    // Picking a run-group tab leaves the plugin tab, so the grid comes back.
    expect(appSource).toMatch(/@update:model-value="\(key\) => \{ leavePluginMainTab\(\);/)
    // The stage drops its top padding for the bar either way, or the layer
    // (top: 36px) would cover the bar's last 8px.
    expect(appSource).toContain(":class=\"{ 'stage--tabbed': stageTabs.length > 0 || pluginContributionsAt('main').length > 0 }\"")
  })

  it('places the main layer under the tab bar, interactive, instead of over the whole stage', () => {
    expect(mainCss).toContain('top: 36px;')
    expect(mainCss).not.toMatch(/inset:\s*0/)
    expect(mainCss).toContain('pointer-events: auto;')
  })

  it('stacks the main layer above the grid and paints it opaque', () => {
    // The grid's own layers (handles, layout bar, overlays) go up to 50.
    expect(Number(mainCss.match(/z-index:\s*(\d+)/)?.[1])).toBeGreaterThan(50)
    expect(mainCss).toContain('background: var(--bg-base);')
  })
})

describe('a plugin window opened without its native backend', () => {
  const at = (needle: string): string => {
    const i = appSource.indexOf(needle)
    expect(i, needle).toBeGreaterThan(-1)
    return appSource.slice(i, appSource.indexOf('\n}', i))
  }

  it('says why once, through the toast, after a successful open', () => {
    const open = at('async function openPluginContributionWindow(')
    expect(open).toContain(
      'notePluginWindowWithoutBackend(contribution, result.backendUnavailable, result.backendUnavailableStatus)',
    )
    // A failed open returns right after its warning, before the notice: there
    // is no window to explain (#641 L1: the return that matters, not any
    // earlier one).
    expect(open).toMatch(/if \(!result\?\.ok\) \{\n\s+console\.warn\([^\n]*\)\n\s+return\n\s+\}\n\s+if \(result\.backendUnavailable\)/)
    const note = at('function notePluginWindowWithoutBackend(')
    expect(note).toContain('if (pluginWindowsWithoutBackend.has(key)) return')
    expect(note).toContain('pluginWindowWithoutBackendText(i18n.global.t, {')
    expect(note).toContain('name: revealInvisibleText(contribution.title)')
  })
})
