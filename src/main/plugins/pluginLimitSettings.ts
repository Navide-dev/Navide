import { totalmem } from 'node:os'
import { effectivePluginLimits, type EffectivePluginLimits } from '../../shared/limitSettings'

/** The plugin limits the user set (Settings → General → Resource limits), as
 *  main applies them. index.ts points the reader at ui_settings.json; until it
 *  does, and in tests, every limit is its default. Re-read at most once per
 *  REREAD_MS, so a changed setting applies within a second or so. */

const REREAD_MS = 1_000

let reader: () => Record<string, unknown> = () => ({})
let cached: { at: number; limits: EffectivePluginLimits } | null = null

export function setPluginLimitSettingsReader(next: () => Record<string, unknown>): void {
  reader = next
  cached = null
}

export function pluginLimits(now: number = Date.now()): EffectivePluginLimits {
  if (cached && now - cached.at < REREAD_MS) return cached.limits
  let settings: Record<string, unknown>
  try {
    settings = reader()
  } catch {
    settings = {}
  }
  const limits = effectivePluginLimits((key) => settings[key], totalmem())
  cached = { at: now, limits }
  return limits
}

/** Test hook: forget the cached snapshot. */
export function _resetPluginLimitsForTest(): void {
  reader = () => ({})
  cached = null
}
