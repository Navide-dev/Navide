// Machine memory pressure as the backend reports it (resource_monitor.py,
// plan mac-1129_572d9a S1): `resource.current` on connect, then
// `resource.level_changed` on every change.

export const RESOURCE_MONITOR_SETTING_KEY = 'agentTeam.resources.monitor'
export const RESOURCE_SNAPSHOT_SETTING_KEY = 'agentTeam.resources.snapshot'
export const RESOURCE_ALERTS_SETTING_KEY = 'agentTeam.channels.resourceAlerts'

export type ResourceLevel = 'normal' | 'warning' | 'critical'

export interface ResourceSample {
  pressure: string | null
  total_bytes: number | null
  available_bytes: number | null
  swap_total_bytes: number | null
  swap_used_bytes: number | null
  compressed_bytes: number | null
  load1: number | null
  cpu_count: number | null
}

export interface ResourceState {
  enabled: boolean
  level: ResourceLevel
  since: number
  sample: ResourceSample | null
}

const LEVELS: readonly ResourceLevel[] = ['normal', 'warning', 'critical']

/** A backend answer or event as a ResourceState; null when it is not one. */
export function parseResourceState(raw: unknown): ResourceState | null {
  if (!raw || typeof raw !== 'object') return null
  const r = raw as Record<string, unknown>
  const level = LEVELS.includes(r.level as ResourceLevel) ? (r.level as ResourceLevel) : null
  if (!level) return null
  return {
    enabled: r.enabled !== false,
    level,
    since: typeof r.since === 'number' ? r.since : 0,
    sample: r.sample && typeof r.sample === 'object' ? (r.sample as ResourceSample) : null,
  }
}

/** Bytes as "12.3 GB" / "512 MB"; "–" when unknown. */
export function formatBytes(n: number | null | undefined): string {
  if (typeof n !== 'number' || !Number.isFinite(n) || n < 0) return '–'
  const gb = n / 1024 ** 3
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.round(n / 1024 ** 2)} MB`
}
