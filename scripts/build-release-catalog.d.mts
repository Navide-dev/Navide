import type { CatalogGrade, CatalogInstallMode, CatalogPlatform, ImpactCode, ReleaseCatalog } from '../src/shared/releaseCatalog'

export interface CatalogBoundaries {
  rules: { below: string; grade?: CatalogGrade; impacts?: ImpactCode[]; reason?: string }[]
  manualInstall: { platform: CatalogPlatform; below?: string; reason?: string }[]
}

export interface GithubRelease {
  tag_name: string
  draft: boolean
  prerelease: boolean
  published_at: string | null
  assets: { name: string; size: number }[]
}

export interface LatestYmlEntry {
  url: string
  sha512: string
  size: number
}

export type DmgOverrides = Record<string, { sha512: string; size: number }>

export declare const BOUNDARIES_PATH: string
export declare const DMG_OVERRIDES_PATH: string
export declare function correctMacManifest(
  version: string,
  entries: LatestYmlEntry[],
  overrides: DmgOverrides,
): { entries: LatestYmlEntry[]; error?: string }
export declare function parseLatestYml(text: string): LatestYmlEntry[]
export declare function gradeFor(version: string, boundaries: CatalogBoundaries): { grade: CatalogGrade; impacts: ImpactCode[] }
export declare function installModeFor(platform: CatalogPlatform, version: string, boundaries: CatalogBoundaries): CatalogInstallMode
export declare function buildCatalog(input: {
  releases: GithubRelease[]
  manifests: Map<string, LatestYmlEntry[]>
  boundaries: CatalogBoundaries
  generatedAt: string
  tag?: string
  dmgOverrides?: DmgOverrides
}): { catalog: ReleaseCatalog; warnings: string[] }
