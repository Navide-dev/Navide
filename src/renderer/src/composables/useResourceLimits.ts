// Settings → General → Resource limits.
//
// Every limit here defaults to what Navide did before the limit existed, so
// nothing changes until the user turns one on, and every reader fails open: a
// missing or malformed value means "no limit". The keys are shared with the
// backend (backend/agent_team_backend/resource_limits.py), which applies them.
//
// Module-scoped refs, like usePushChannelPrefs: another window editing the
// same value has to repaint this one.

import { ref, type Ref } from 'vue'

import { onSettingsChanged, settingsGet, settingsSet } from '@navide/plugin-ui/shared'
import {
  autoMemoryCap,
  CLI_ESTIMATE_BYTES,
  DISK_FREE_LIMIT,
  PLUGIN_LIMITS,
  readLimit,
  type LimitSpec,
  type LimitValue,
  type PluginLimitName,
} from '../../../shared/limitSettings'
import {
  RESOURCE_ALERTS_SETTING_KEY,
  RESOURCE_MONITOR_SETTING_KEY,
  RESOURCE_SNAPSHOT_SETTING_KEY,
} from '../lib/resourceLevel'

/** Test-runner worker cap; 0 is off. See resource_limits.TEST_WORKERS_KEY. */
export const TEST_MAX_WORKERS_KEY = 'agentTeam.limits.testMaxWorkers'
export const TEST_MAX_WORKERS_MIN = 1
export const TEST_MAX_WORKERS_MAX = 64
/** What switching the cap on starts from. */
export const TEST_MAX_WORKERS_ON_DEFAULT = 4

/** Minutes after an evolve run times out before its pane is reclaimed; 0 is
 *  never. See resource_limits.EVOLVE_RECLAIM_KEY — the defaults must match. */
export const EVOLVE_RECLAIM_KEY = 'agentTeam.limits.evolveTimeoutReclaimMinutes'
export const EVOLVE_RECLAIM_DEFAULT_MINUTES = 30
export const EVOLVE_RECLAIM_MIN_MINUTES = 1
export const EVOLVE_RECLAIM_MAX_MINUTES = 24 * 60

/** Hours a focused pane may sit untouched before the idle sweep may reclaim it
 *  too; 0 (the default) keeps today's rule that the focused pane is never
 *  reclaimed. Renderer-only: the sweep runs in App.vue (lib/idleReclaim.ts). */
export const FOCUSED_RECLAIM_KEY = 'agentTeam.limits.focusedReclaimHours'
export const FOCUSED_RECLAIM_MIN_HOURS = 1
export const FOCUSED_RECLAIM_MAX_HOURS = 48
export const FOCUSED_RECLAIM_ON_DEFAULT = 4

/** Minutes a process a pane started may make no CPU progress before that pane
 *  is told (never stopped); 0 is off. See resource_limits.STUCK_CHILD_TIMEOUT_KEY
 *  — the defaults must match. */
export const STUCK_CHILD_TIMEOUT_KEY = 'agentTeam.resources.stuckChildTimeout'
export const STUCK_CHILD_TIMEOUT_DEFAULT_MINUTES = 20
export const STUCK_CHILD_TIMEOUT_MIN_MINUTES = 1
export const STUCK_CHILD_TIMEOUT_MAX_MINUTES = 24 * 60

/** Mark new panes so servers they leave behind can be listed; on unless
 *  explicitly off. See resource_limits.TRACK_DETACHED_KEY. */
export const TRACK_DETACHED_KEY = 'agentTeam.limits.trackDetachedServers'

/** Memory auto-reclaim of idle, finished panes (plan mac-1129_572d9a, S2); on
 *  unless explicitly off. See auto_reclaim.py — the keys and defaults must match. */
export const MEMORY_RECLAIM_KEY = 'agentTeam.resources.autoReclaim'
/** The master switch over both automatic reclaims: the window's timed idle
 *  sweep and the backend's memory reclaim. On unless explicitly off; see
 *  auto_reclaim.AUTO_RECLAIM_ALL_KEY. */
export const AUTO_RECLAIM_ALL_KEY = 'agentTeam.resources.autoReclaimIdlePanes'
export const MEMORY_RECLAIM_IDLE_KEY = 'agentTeam.resources.idleMinutes'
export const MEMORY_RECLAIM_IDLE_DEFAULT = 10
export const MEMORY_RECLAIM_IDLE_MIN = 1
export const MEMORY_RECLAIM_IDLE_MAX = 24 * 60
export const MEMORY_RECLAIM_MAX_KEY = 'agentTeam.resources.maxLiveClis'
export const MEMORY_RECLAIM_MAX_DEFAULT = 40
export const MEMORY_RECLAIM_MAX_MIN = 1
export const MEMORY_RECLAIM_MAX_MAX = 500
/** How the live-CLI limit is set: sized from memory (default), the number
 *  above, or none. A number stored without a mode is "manual". See
 *  auto_reclaim.max_live_clis_of — the rule must match. */
export const MEMORY_RECLAIM_MAX_MODE_KEY = 'agentTeam.resources.maxLiveClisMode'
export type LiveCliMode = 'auto' | 'manual' | 'unlimited'

/** Hold heavy scheduled jobs while memory is critical and run them once it
 *  recovers; on unless stored false. See scheduler.DEFER_HEAVY_KEY — the
 *  backend treats anything but false as on, and so does this. */
export const DEFER_HEAVY_JOBS_KEY = 'agentTeam.resources.deferHeavyJobs'

/** Entries the file tree loads per batch of one folder; 0 loads a folder
 *  whole. See resource_limits.FILE_TREE_BATCH_KEY — the defaults must match. */
export const FILE_TREE_BATCH_KEY = 'agentTeam.limits.fileTreeBatchSize'
export const FILE_TREE_BATCH_DEFAULT = 2000

/** An integer in [low, high] read from settings; anything else is `fallback`. */
function readInt(key: string, fallback: number, low: number, high: number): number {
  const raw = settingsGet<unknown>(key, fallback)
  const n = typeof raw === 'string' && raw.trim() !== '' ? Number(raw) : raw
  return typeof n === 'number' && Number.isInteger(n) && n >= low && n <= high ? n : fallback
}

interface IntLimit {
  key: string
  fallback: number
  low: number
  high: number
  value: Ref<number>
}

const limits: IntLimit[] = []

function intLimit(key: string, fallback: number, low: number, high: number): IntLimit {
  const limit: IntLimit = { key, fallback, low, high, value: ref(readInt(key, fallback, low, high)) }
  limits.push(limit)
  return limit
}

// 0 = off is inside the accepted range so "off" round-trips as a stored value.
const testMaxWorkers = intLimit(TEST_MAX_WORKERS_KEY, 0, 0, TEST_MAX_WORKERS_MAX)
const focusedReclaimHours = intLimit(FOCUSED_RECLAIM_KEY, 0, 0, FOCUSED_RECLAIM_MAX_HOURS)
const evolveReclaimMinutes = intLimit(EVOLVE_RECLAIM_KEY, EVOLVE_RECLAIM_DEFAULT_MINUTES, 0, EVOLVE_RECLAIM_MAX_MINUTES)
const memoryReclaimIdle = intLimit(MEMORY_RECLAIM_IDLE_KEY, MEMORY_RECLAIM_IDLE_DEFAULT, MEMORY_RECLAIM_IDLE_MIN, MEMORY_RECLAIM_IDLE_MAX)
const memoryReclaimMax = intLimit(MEMORY_RECLAIM_MAX_KEY, MEMORY_RECLAIM_MAX_DEFAULT, MEMORY_RECLAIM_MAX_MIN, MEMORY_RECLAIM_MAX_MAX)
const fileTreeBatchSize = intLimit(FILE_TREE_BATCH_KEY, FILE_TREE_BATCH_DEFAULT, 0, 2 ** 31 - 1)
const stuckChildTimeoutMinutes = intLimit(
  STUCK_CHILD_TIMEOUT_KEY, STUCK_CHILD_TIMEOUT_DEFAULT_MINUTES, 0, STUCK_CHILD_TIMEOUT_MAX_MINUTES,
)

function readTrackDetached(): boolean {
  const raw = settingsGet<unknown>(TRACK_DETACHED_KEY, true)
  return !(raw === false || raw === 0 || raw === '0' || raw === 'false')
}

const trackDetached = ref(readTrackDetached())

function readMemoryReclaim(): boolean {
  const raw = settingsGet<unknown>(MEMORY_RECLAIM_KEY, true)
  return !(raw === false || raw === 0 || raw === '0' || raw === 'false')
}

const memoryReclaim = ref(readMemoryReclaim())

function readAutoReclaimAll(): boolean {
  const raw = settingsGet<unknown>(AUTO_RECLAIM_ALL_KEY, true)
  return !(raw === false || raw === 0 || raw === '0' || raw === 'false')
}

const autoReclaimAll = ref(readAutoReclaimAll())

/** Whether panes may be reclaimed without being asked (the timed sweep reads it). */
export function autoReclaimAllOn(): boolean {
  return autoReclaimAll.value
}

function readDeferHeavyJobs(): boolean {
  return settingsGet<unknown>(DEFER_HEAVY_JOBS_KEY, true) !== false
}

const deferHeavyJobs = ref(readDeferHeavyJobs())

function readLiveCliMode(): LiveCliMode {
  const raw = settingsGet<unknown>(MEMORY_RECLAIM_MAX_MODE_KEY, null)
  if (raw === 'auto' || raw === 'manual' || raw === 'unlimited') return raw
  return settingsGet<unknown>(MEMORY_RECLAIM_MAX_KEY, null) !== null ? 'manual' : 'auto'
}

const memoryReclaimMaxMode = ref<LiveCliMode>(readLiveCliMode())

/** Plugin limits (plan_054cc6 B11–B13): each a number, "unlimited", or "auto". */
const pluginLimitNames = Object.keys(PLUGIN_LIMITS) as PluginLimitName[]
const readPluginLimit = (name: PluginLimitName): LimitValue =>
  readLimit(PLUGIN_LIMITS[name], settingsGet<unknown>(PLUGIN_LIMITS[name].key, undefined))
/** Physical memory, for what an "auto" limit comes to; 0 until known. */
const totalMemoryBytes = ref(0)
let totalMemoryAsked = false
function askTotalMemory(): void {
  if (totalMemoryAsked) return
  totalMemoryAsked = true
  void window.agentTeam?.getTotalMemory?.()
    .then((bytes) => { if (typeof bytes === 'number' && bytes > 0) totalMemoryBytes.value = bytes })
    .catch(() => undefined)
}

/** What "auto" comes to on this machine at `perItemBytes` an item (the live
 *  CLI limit when left out); undefined while memory is unknown. */
export function autoLimitHint(perItemBytes: number = CLI_ESTIMATE_BYTES): string | undefined {
  return totalMemoryBytes.value > 0 ? String(autoMemoryCap(totalMemoryBytes.value, perItemBytes)) : undefined
}

const pluginLimitValues = Object.fromEntries(
  pluginLimitNames.map((name) => [name, ref<LimitValue>(readPluginLimit(name))]),
) as Record<PluginLimitName, Ref<LimitValue>>

/** Low disk space alert threshold in GB, or "unlimited" (off). */
const readDiskFree = (): LimitValue => readLimit(DISK_FREE_LIMIT, settingsGet<unknown>(DISK_FREE_LIMIT.key, undefined))
const diskFree = ref<LimitValue>(readDiskFree())

/** Memory pressure monitor, its critical snapshot and its chat alert (plan
 *  mac-1129_572d9a S1/S7/S5); each on unless stored false, as resource_monitor.py reads them. */
const readOn = (key: string): boolean => settingsGet<unknown>(key, true) !== false
const resourceMonitor = ref(readOn(RESOURCE_MONITOR_SETTING_KEY))
const resourceSnapshot = ref(readOn(RESOURCE_SNAPSHOT_SETTING_KEY))
const resourceAlerts = ref(readOn(RESOURCE_ALERTS_SETTING_KEY))
const resourceSwitches: Array<[string, Ref<boolean>]> = [
  [RESOURCE_MONITOR_SETTING_KEY, resourceMonitor],
  [RESOURCE_SNAPSHOT_SETTING_KEY, resourceSnapshot],
  [RESOURCE_ALERTS_SETTING_KEY, resourceAlerts],
]

onSettingsChanged((keys) => {
  if (keys.includes(TRACK_DETACHED_KEY)) trackDetached.value = readTrackDetached()
  if (keys.includes(MEMORY_RECLAIM_KEY)) memoryReclaim.value = readMemoryReclaim()
  if (keys.includes(AUTO_RECLAIM_ALL_KEY)) autoReclaimAll.value = readAutoReclaimAll()
  if (keys.includes(DEFER_HEAVY_JOBS_KEY)) deferHeavyJobs.value = readDeferHeavyJobs()
  if (keys.includes(MEMORY_RECLAIM_MAX_MODE_KEY) || keys.includes(MEMORY_RECLAIM_MAX_KEY)) {
    memoryReclaimMaxMode.value = readLiveCliMode()
  }
  for (const name of pluginLimitNames) {
    if (keys.includes(PLUGIN_LIMITS[name].key)) pluginLimitValues[name].value = readPluginLimit(name)
  }
  for (const [key, value] of resourceSwitches) if (keys.includes(key)) value.value = readOn(key)
  if (keys.includes(DISK_FREE_LIMIT.key)) diskFree.value = readDiskFree()
  for (const limit of limits) {
    if (keys.includes(limit.key)) limit.value.value = readInt(limit.key, limit.fallback, limit.low, limit.high)
  }
})

/** Store a value if it is in range; returns whether it was accepted. */
function setIntLimit(limit: IntLimit, next: number): boolean {
  if (!Number.isInteger(next) || next < limit.low || next > limit.high) return false
  limit.value.value = next
  settingsSet(limit.key, next)
  return true
}

export function setTestMaxWorkers(next: number): boolean {
  return setIntLimit(testMaxWorkers, next)
}

export function setEvolveReclaimMinutes(next: number): boolean {
  return setIntLimit(evolveReclaimMinutes, next)
}

export function setStuckChildTimeoutMinutes(next: number): boolean {
  return setIntLimit(stuckChildTimeoutMinutes, next)
}

export function setFileTreeBatchSize(next: number): boolean {
  return setIntLimit(fileTreeBatchSize, next)
}

export function setFocusedReclaimHours(next: number): boolean {
  return setIntLimit(focusedReclaimHours, next)
}

export function setTrackDetached(on: boolean): void {
  trackDetached.value = on
  settingsSet(TRACK_DETACHED_KEY, on)
}

export function setAutoReclaimAll(on: boolean): void {
  autoReclaimAll.value = on
  settingsSet(AUTO_RECLAIM_ALL_KEY, on)
}

export function setMemoryReclaim(on: boolean): void {
  memoryReclaim.value = on
  settingsSet(MEMORY_RECLAIM_KEY, on)
}

export function setMemoryReclaimIdle(next: number): boolean {
  return setIntLimit(memoryReclaimIdle, next)
}

export function setMemoryReclaimMax(next: number): boolean {
  return setIntLimit(memoryReclaimMax, next)
}

export function setMemoryReclaimMaxMode(mode: LiveCliMode): void {
  memoryReclaimMaxMode.value = mode
  settingsSet(MEMORY_RECLAIM_MAX_MODE_KEY, mode)
}

/** Store a plugin limit if it is valid for it; returns whether it was accepted. */
export function setPluginLimit(name: PluginLimitName, next: LimitValue): boolean {
  const spec: LimitSpec = PLUGIN_LIMITS[name]
  if (next === 'auto' && !spec.autoPerItemBytes) return false
  if (typeof next === 'number' && (!Number.isInteger(next) || next < spec.min || next > spec.max)) return false
  pluginLimitValues[name].value = next
  settingsSet(spec.key, next)
  return true
}

/** Store the low disk space threshold if valid; returns whether it was accepted. */
export function setDiskFree(next: LimitValue): boolean {
  if (next === 'auto') return false
  if (typeof next === 'number' && (!Number.isInteger(next) || next < DISK_FREE_LIMIT.min || next > DISK_FREE_LIMIT.max)) {
    return false
  }
  diskFree.value = next
  settingsSet(DISK_FREE_LIMIT.key, next)
  return true
}

export function setDeferHeavyJobs(on: boolean): void {
  deferHeavyJobs.value = on
  settingsSet(DEFER_HEAVY_JOBS_KEY, on)
}

function setSwitch(key: string, value: Ref<boolean>, on: boolean): void {
  value.value = on
  settingsSet(key, on)
}

export function setResourceMonitor(on: boolean): void {
  setSwitch(RESOURCE_MONITOR_SETTING_KEY, resourceMonitor, on)
}

export function setResourceSnapshot(on: boolean): void {
  setSwitch(RESOURCE_SNAPSHOT_SETTING_KEY, resourceSnapshot, on)
}

export function setResourceAlerts(on: boolean): void {
  setSwitch(RESOURCE_ALERTS_SETTING_KEY, resourceAlerts, on)
}

export function useResourceLimits() {
  askTotalMemory()
  return {
    memoryReclaimMaxMode,
    pluginLimits: pluginLimitValues,
    testMaxWorkers: testMaxWorkers.value,
    evolveReclaimMinutes: evolveReclaimMinutes.value,
    focusedReclaimHours: focusedReclaimHours.value,
    stuckChildTimeoutMinutes: stuckChildTimeoutMinutes.value,
    fileTreeBatchSize: fileTreeBatchSize.value,
    trackDetached,
    autoReclaimAll,
    memoryReclaim,
    memoryReclaimIdle: memoryReclaimIdle.value,
    memoryReclaimMax: memoryReclaimMax.value,
    deferHeavyJobs,
    resourceMonitor,
    resourceSnapshot,
    resourceAlerts,
    diskFree,
  }
}

/** Test hook: re-read every limit from the (reset) settings cache. */
export function _resetResourceLimitsForTest(): void {
  trackDetached.value = readTrackDetached()
  memoryReclaim.value = readMemoryReclaim()
  autoReclaimAll.value = readAutoReclaimAll()
  deferHeavyJobs.value = readDeferHeavyJobs()
  memoryReclaimMaxMode.value = readLiveCliMode()
  for (const name of pluginLimitNames) pluginLimitValues[name].value = readPluginLimit(name)
  diskFree.value = readDiskFree()
  totalMemoryBytes.value = 0
  totalMemoryAsked = false
  for (const [key, value] of resourceSwitches) value.value = readOn(key)
  for (const limit of limits) limit.value.value = readInt(limit.key, limit.fallback, limit.low, limit.high)
}
