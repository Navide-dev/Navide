/**
 * Sidebar tabs and window launchers are declared by the manifest
 * (`contributes.views[].sidebar` / `.launcher`, 0.2.53). The four official
 * packages ship from their own repositories and their current manifests
 * declare neither, so the Host keeps the placement it used to hard-code by id
 * for them: this table is that placement, and the only place it lives.
 *
 * It applies to a view only when the view declares nothing and the package is
 * Navide's own (`navide.*` id and a Navide provenance) — a package that merely
 * borrows an official id never gets the Git or Plans tab slot.
 */

/** Host layout views a plugin contribution can fill. Stored layouts, Cmd+4/5
 *  and the recovery panels are keyed by these ids, so they stay fixed. */
export type PluginLayoutView = 'git' | 'plans'

/** A left contribution's resolved sidebar placement, as the renderer sees it. */
export interface ResolvedPluginSidebar {
  pinned: boolean
  /** Order among pinned plugin tabs; null when the view did not say. */
  order: number | null
  /** Host-only: the fixed layout view this contribution fills (legacy table). */
  layoutView?: PluginLayoutView
  /** Host-only: the tab keeps the Host's own icon and label rather than the
   *  contribution's (Plans has always looked like a core tab). */
  hostChrome?: true
}

export interface ResolvedPluginLauncher {
  titlebar: boolean
}

interface LegacyViewDeclaration {
  sidebar?: ResolvedPluginSidebar
  launcher?: ResolvedPluginLauncher
}

const LEGACY_VIEW_DECLARATIONS: Readonly<Record<string, LegacyViewDeclaration>> = {
  'navide.git.left': { sidebar: { pinned: true, order: 40, layoutView: 'git' } },
  'navide.plans.left': { sidebar: { pinned: true, order: 50, layoutView: 'plans', hostChrome: true } },
  'navide.plans.window': { launcher: { titlebar: false } },
}

/** The plugin whose disabled state hides a layout view's tab. A disabled
 *  plugin's contributions leave the catalog, so the tab cannot learn its owner
 *  from them; the owner of a fixed layout view is this table's. */
export function pluginIdForLayoutView(view: string): string | undefined {
  for (const [contributionKey, declaration] of Object.entries(LEGACY_VIEW_DECLARATIONS)) {
    if (declaration.sidebar?.layoutView === view) return contributionKey.slice(0, contributionKey.lastIndexOf('.'))
  }
  return undefined
}

/** Resolve one catalog view's sidebar and launcher declarations. */
export function resolveViewDeclarations(view: {
  contributionKey: string
  location: string
  sidebar?: { pinned?: boolean; order?: number }
  launcher?: { titlebar?: boolean }
}, navideFirstParty: boolean): { sidebar?: ResolvedPluginSidebar; launcher?: ResolvedPluginLauncher } {
  const legacy = navideFirstParty ? LEGACY_VIEW_DECLARATIONS[view.contributionKey] : undefined
  if (view.location === 'left') {
    const sidebar: ResolvedPluginSidebar = view.sidebar === undefined && legacy?.sidebar
      ? { ...legacy.sidebar }
      : { pinned: view.sidebar?.pinned === true, order: view.sidebar?.order ?? null }
    // The layout slot is the Host's, not the manifest's: an official package
    // that starts declaring its tab keeps the slot its users' layouts name.
    if (legacy?.sidebar?.layoutView) sidebar.layoutView = legacy.sidebar.layoutView
    if (legacy?.sidebar?.hostChrome) sidebar.hostChrome = true
    return { sidebar }
  }
  if (view.location === 'window') {
    const launcher = view.launcher === undefined && legacy?.launcher
      ? { ...legacy.launcher }
      : { titlebar: view.launcher?.titlebar !== false }
    return { launcher }
  }
  return {}
}
