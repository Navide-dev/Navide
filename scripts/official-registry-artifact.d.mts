export interface OfficialArtifactHost {
  OFFICIAL_PLUGIN_VERSIONS: Record<string, string>
  OfficialArtifactMissingError: new (message: string) => Error
  selectOfficialVersion(detail: unknown, id: string, version: string, target: string, registryUrl: string): unknown
  verifyOfficialArtifact(input: {
    id: string
    version: string
    target: string
    registryUrl: string
    detail: unknown
    bytes: Uint8Array
    rootKeyPem: string
    hostTarget: string
  }): { digest: string; files: Array<{ path: string; data: Uint8Array; executable?: boolean }> }
  currentPluginHostTarget(): string
}

export interface OfficialArtifactContext {
  host: OfficialArtifactHost
  lock: { registry: string; plugins: Record<string, { version: string; artifacts?: Record<string, string> }> }
  cacheRoot: string
  allowOfflineCache: boolean
  /** Ask the Registry even when a verified cached copy is at hand. */
  forceRegistry?: boolean
  rootKeyPem: string
  fetch?: (url: string) => Promise<Response>
}

export function verifiedRegistryArtifact(
  context: OfficialArtifactContext,
  source: { id: string; target: string },
): Promise<{ version: string; bytes: Uint8Array; detail: unknown; digest: string; files: Array<{ path: string; data: Uint8Array; executable?: boolean }> }>
