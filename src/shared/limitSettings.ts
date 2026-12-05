// User-adjustable limits (plan_054cc6, B3/B11/B12/B13): each one is a number,
// "unlimited", or for some "auto" (sized from physical memory). Shared by the
// renderer (Settings → General → Resource limits), which stores them, and the
// main process, which applies the plugin ones. The CLI cap (B3) is applied by
// the backend; auto_reclaim.py repeats autoMemoryCap and must stay in step.

export type LimitValue = number | 'auto' | 'unlimited'

/** Share of physical memory an "auto" limit may plan to use. */
export const AUTO_MEMORY_SHARE = 0.3
/** What one CLI pane is planned at (the status bar's reclaim estimate). */
export const CLI_ESTIMATE_BYTES = 250 * 1024 * 1024
/** What one plugin web view is planned at. */
export const WEB_VIEW_ESTIMATE_BYTES = 150 * 1024 * 1024
/** An "auto" limit is never below this. */
export const AUTO_MEMORY_FLOOR = 4

/** How many items of `perItemBytes` fit in AUTO_MEMORY_SHARE of `totalBytes`,
 *  never fewer than AUTO_MEMORY_FLOOR. 32 GB at 250 MB a CLI is 39. */
export function autoMemoryCap(totalBytes: number, perItemBytes: number): number {
  if (!Number.isFinite(totalBytes) || totalBytes <= 0 || perItemBytes <= 0) return AUTO_MEMORY_FLOOR
  return Math.max(AUTO_MEMORY_FLOOR, Math.floor((totalBytes * AUTO_MEMORY_SHARE) / perItemBytes))
}

export interface LimitSpec {
  key: string
  fallback: LimitValue
  /** Whether "auto" is offered; its size per item when it is. */
  autoPerItemBytes?: number
  min: number
  max: number
}

export const MB = 1024 * 1024

export const PLUGIN_LIMITS = {
  webViewsPerPlugin: {
    key: 'agentTeam.plugins.webViewsPerPlugin', fallback: 'auto', autoPerItemBytes: WEB_VIEW_ESTIMATE_BYTES, min: 1, max: 10_000,
  },
  webViewsAttached: {
    key: 'agentTeam.plugins.webViewsAttached', fallback: 'auto', autoPerItemBytes: WEB_VIEW_ESTIMATE_BYTES, min: 1, max: 10_000,
  },
  uploadFiles: { key: 'agentTeam.plugins.uploadFiles', fallback: 100, min: 1, max: 100_000 },
  /** In MB. */
  uploadTotalMb: { key: 'agentTeam.plugins.uploadTotalMb', fallback: 2048, min: 1, max: 1_048_576 },
  /** Restarts of a crashing native backend inside the crash window. */
  backendRestarts: { key: 'agentTeam.plugins.backendRestarts', fallback: 'unlimited', min: 1, max: 10_000 },
  /** In MB. */
  networkResponseMb: { key: 'agentTeam.plugins.networkResponseMb', fallback: 16, min: 1, max: 1_048_576 },
  networkTimeoutSeconds: { key: 'agentTeam.plugins.networkTimeoutSeconds', fallback: 120, min: 1, max: 86_400 },
  networkRequests: { key: 'agentTeam.plugins.networkRequests', fallback: 64, min: 1, max: 10_000 },
  networkWebSockets: { key: 'agentTeam.plugins.networkWebSockets', fallback: 64, min: 1, max: 10_000 },
} as const satisfies Record<string, LimitSpec>

export type PluginLimitName = keyof typeof PLUGIN_LIMITS

/** Free space, in GB, below which a workspace or temp disk is told about
 *  (plan windows_79d712, feat-disk); "unlimited" is no alert. The backend
 *  reads it in disk_monitor.py — the key and default must match. */
export const DISK_FREE_LIMIT = {
  key: 'agentTeam.resources.diskFreeGb', fallback: 10, min: 1, max: 1_000_000,
} as const satisfies LimitSpec

/** A stored value as the user meant it; anything unreadable is the default.
 *  Values may arrive JSON-encoded (main reads ui_settings.json raw). */
export function readLimit(spec: LimitSpec, raw: unknown): LimitValue {
  let value = raw
  if (typeof value === 'string') {
    const text = value.trim()
    if (text === 'auto' || text === 'unlimited') value = text
    else if (text !== '') {
      try {
        value = JSON.parse(text)
      } catch {
        return spec.fallback
      }
    }
  }
  if (value === 'unlimited') return 'unlimited'
  if (value === 'auto') return spec.autoPerItemBytes ? 'auto' : spec.fallback
  return typeof value === 'number' && Number.isInteger(value) && value >= spec.min && value <= spec.max
    ? value
    : spec.fallback
}

/** The number to enforce, or null for no limit. */
export function effectiveLimit(spec: LimitSpec, value: LimitValue, totalMemoryBytes: number): number | null {
  if (value === 'unlimited') return null
  if (value === 'auto') return autoMemoryCap(totalMemoryBytes, spec.autoPerItemBytes ?? CLI_ESTIMATE_BYTES)
  return value
}

export type EffectivePluginLimits = Record<PluginLimitName, number | null>

/** Every plugin limit, resolved from a settings snapshot. */
export function effectivePluginLimits(
  read: (key: string) => unknown,
  totalMemoryBytes: number,
): EffectivePluginLimits {
  const out = {} as EffectivePluginLimits
  for (const name of Object.keys(PLUGIN_LIMITS) as PluginLimitName[]) {
    const spec: LimitSpec = PLUGIN_LIMITS[name]
    out[name] = effectiveLimit(spec, readLimit(spec, read(spec.key)), totalMemoryBytes)
  }
  return out
}

/** The defaults, for code that runs without settings (tests, first launch). */
export function defaultPluginLimits(totalMemoryBytes: number): EffectivePluginLimits {
  return effectivePluginLimits(() => undefined, totalMemoryBytes)
}
