import { describe, expect, it } from 'vitest'
import {
  AUTO_MEMORY_FLOOR,
  autoMemoryCap,
  CLI_ESTIMATE_BYTES,
  defaultPluginLimits,
  effectivePluginLimits,
  PLUGIN_LIMITS,
  readLimit,
  WEB_VIEW_ESTIMATE_BYTES,
} from './limitSettings'

const GB = 1024 ** 3

describe('autoMemoryCap', () => {
  // Kept in step with backend auto_reclaim.auto_memory_cap (test_auto_reclaim.py pins the same numbers).
  it('sizes a limit from physical memory with a floor', () => {
    expect(autoMemoryCap(32 * GB, CLI_ESTIMATE_BYTES)).toBe(39)
    expect(autoMemoryCap(64 * GB, CLI_ESTIMATE_BYTES)).toBe(78)
    expect(autoMemoryCap(32 * GB, WEB_VIEW_ESTIMATE_BYTES)).toBe(65)
    expect(autoMemoryCap(2 * GB, CLI_ESTIMATE_BYTES)).toBe(AUTO_MEMORY_FLOOR)
    expect(autoMemoryCap(0, CLI_ESTIMATE_BYTES)).toBe(AUTO_MEMORY_FLOOR)
  })
})

describe('readLimit', () => {
  it('reads numbers, auto and unlimited, raw or JSON-encoded, and falls back on junk', () => {
    const spec = PLUGIN_LIMITS.webViewsPerPlugin
    expect(readLimit(spec, 12)).toBe(12)
    expect(readLimit(spec, '12')).toBe(12)
    expect(readLimit(spec, '"unlimited"')).toBe('unlimited')
    expect(readLimit(spec, 'auto')).toBe('auto')
    expect(readLimit(spec, 0)).toBe('auto')
    expect(readLimit(spec, 'lots')).toBe('auto')
    expect(readLimit(PLUGIN_LIMITS.uploadFiles, 'auto')).toBe(100)
  })
})

describe('effectivePluginLimits', () => {
  it('has the approved defaults', () => {
    expect(defaultPluginLimits(32 * GB)).toEqual({
      webViewsPerPlugin: 65,
      webViewsAttached: 65,
      uploadFiles: 100,
      uploadTotalMb: 2048,
      backendRestarts: null,
      networkResponseMb: 16,
      networkTimeoutSeconds: 120,
      networkRequests: 64,
      networkWebSockets: 64,
    })
  })

  it('applies stored values', () => {
    const stored: Record<string, unknown> = {
      [PLUGIN_LIMITS.networkRequests.key]: 'unlimited',
      [PLUGIN_LIMITS.backendRestarts.key]: 3,
    }
    const limits = effectivePluginLimits((key) => stored[key], 32 * GB)
    expect(limits.networkRequests).toBeNull()
    expect(limits.backendRestarts).toBe(3)
  })
})
