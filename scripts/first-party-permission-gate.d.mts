export const ALLOW_FLAG: string
export const IMPACT: string

export interface PluginManifest {
  id: string
  version: string
  permissions?: unknown
  engines?: unknown
  [key: string]: unknown
}

export function permissionChanges(from: unknown, to: unknown): Array<{ path: string; change: string }>

export interface AppRules {
  compare(from: unknown, to: unknown): { reason: string | null; lines: string[] }
}

export function appRules(host: {
  parseInstalledManifest(raw: unknown): unknown
  isManifestV2(manifest: never): boolean
  computeDisclosure(manifest: never): unknown
  manifestHasViews(manifest: never): boolean
  diffDisclosure(from: never, to: never): unknown
  bundledUpdateNeedsApproval(bundled: never, prepared: never, diff: never): string | null
}): AppRules

export function checkPermissionGate(input: {
  manifests: PluginManifest[]
  lock: { plugins: Record<string, { version: string }> }
  registry: {
    versions(id: string): Promise<Array<{ version: string; yanked?: boolean }> | null>
    manifest(id: string, version: string): Promise<unknown>
  }
  app: AppRules
  allowChange: boolean
}): Promise<{ ok: boolean; report: string }>

export function readPackageManifest(vsix: string): PluginManifest

export function loadAppRules(root: string): Promise<AppRules>
