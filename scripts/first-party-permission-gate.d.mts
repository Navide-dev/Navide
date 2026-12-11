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

export function checkPermissionGate(input: {
  manifests: PluginManifest[]
  lock: { plugins: Record<string, { version: string }> }
  registry: {
    versions(id: string): Promise<Array<{ version: string; yanked?: boolean }> | null>
    manifest(id: string, version: string): Promise<unknown>
  }
  allowChange: boolean
}): Promise<{ ok: boolean; report: string }>

export function readPackageManifest(vsix: string): PluginManifest
