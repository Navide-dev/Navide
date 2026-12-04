import type { PluginLaunchDescriptor } from './frontendPluginManager'
import {
  resolveViewDeclarations,
  type ResolvedPluginLauncher,
  type ResolvedPluginSidebar,
} from '../../shared/legacyViewDeclarations'

export type PluginContributionLocation =
  | 'top'
  | 'bottom'
  | 'right'
  | 'left'
  | 'main'
  | 'window'
  | 'detail'

/** Public Host discovery record. It deliberately contains no live instance
 * identity; instance handles remain entirely inside the main process. */
export interface PluginContributionCatalogEntry {
  pluginId: string
  packageVersion: string | null
  contributionKey: string
  title: string
  /** Host-only, verified on-disk identity. IPC must project this to safe bytes. */
  iconFile: string | null
  kind: 'custom'
  location: PluginContributionLocation
  detailView?: string
  targetSchema?: string
  receives?: {
    protocolVersion: 1
    locations: Array<'left' | 'detail'>
    editorTargets?: { protocolVersion: 1 }
  }
  /** Left views: the resolved sidebar tab declaration. */
  sidebar?: ResolvedPluginSidebar
  /** Window views: the resolved titlebar launcher declaration. */
  launcher?: ResolvedPluginLauncher
  manifestOrder: number
}

/** Build deterministic navigation metadata from the active descriptor table.
 * Package id is the primary ordering key; manifest order is the stable tie
 * breaker within a package. */
export function buildPluginContributionCatalog(
  descriptors: readonly PluginLaunchDescriptor[],
  /** Whether a package is Navide's own; only those fall back to the legacy
   *  placement table when a view declares nothing. */
  isNavideFirstParty: (pluginId: string) => boolean = () => false,
): PluginContributionCatalogEntry[] {
  return descriptors
    .flatMap((descriptor) =>
      (descriptor.views ?? []).map((view, manifestOrder) => ({
        pluginId: descriptor.id,
        packageVersion: descriptor.packageVersion ?? null,
        contributionKey: view.contributionKey,
        title: view.title,
        iconFile: view.iconFile ?? null,
        kind: view.kind,
        location: view.location,
        ...(view.detailView ? { detailView: view.detailView } : {}),
        ...(view.targetSchema ? { targetSchema: view.targetSchema } : {}),
        ...(view.receives ? { receives: view.receives } : {}),
        ...resolveViewDeclarations(view, isNavideFirstParty(descriptor.id)),
        manifestOrder,
      }))
    )
    .sort((left, right) =>
      left.pluginId.localeCompare(right.pluginId) || left.manifestOrder - right.manifestOrder
    )
}
