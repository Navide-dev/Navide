<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { isMacPlatform } from '@navide/plugin-ui/shared'
import type { useBackend } from '../../composables/useBackend'
import {
  EVOLVE_RECLAIM_DEFAULT_MINUTES,
  EVOLVE_RECLAIM_MAX_MINUTES,
  EVOLVE_RECLAIM_MIN_MINUTES,
  FOCUSED_RECLAIM_MAX_HOURS,
  FOCUSED_RECLAIM_MIN_HOURS,
  FOCUSED_RECLAIM_ON_DEFAULT,
  MEMORY_RECLAIM_IDLE_MAX,
  MEMORY_RECLAIM_IDLE_MIN,
  MEMORY_RECLAIM_MAX_MIN,
  setDeferHeavyJobs,
  setDiskFree,
  setResourceAlerts,
  setResourceMonitor,
  setResourceSnapshot,
  setFocusedReclaimHours,
  setAutoReclaimAll,
  setMemoryReclaim,
  setMemoryReclaimIdle,
  setMemoryReclaimMax,
  setMemoryReclaimMaxMode,
  setPluginLimit,
  autoLimitHint,
  MEMORY_RECLAIM_MAX_DEFAULT,
  setEvolveReclaimMinutes,
  setTestMaxWorkers,
  setStuckChildTimeoutMinutes,
  setFileTreeBatchSize,
  FILE_TREE_BATCH_DEFAULT,
  setTrackDetached,
  STUCK_CHILD_TIMEOUT_DEFAULT_MINUTES,
  STUCK_CHILD_TIMEOUT_MAX_MINUTES,
  STUCK_CHILD_TIMEOUT_MIN_MINUTES,
  TEST_MAX_WORKERS_MAX,
  TEST_MAX_WORKERS_MIN,
  TEST_MAX_WORKERS_ON_DEFAULT,
  useResourceLimits,
} from '../../composables/useResourceLimits'
import {
  ARENA_MAX_CANDIDATES_DEFAULT,
  setArenaMaxCandidates,
  useArenaPrefs,
} from '../../composables/useArenaPrefs'
import LimitField from '../LimitField.vue'
import { DISK_FREE_LIMIT, PLUGIN_LIMITS, type LimitSpec, type LimitValue, type PluginLimitName } from '../../../../shared/limitSettings'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'
import ToggleSwitch from './ToggleSwitch.vue'

/**
 * Settings → General → Resource limits. Every row is off (or at the behavior
 * Navide had before it) by default, and the backend fails open on anything it
 * cannot read — see composables/useResourceLimits.ts.
 */
const props = withDefaults(defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
  /** The timed idle sweep (App.vue): on/off and its threshold in minutes or 'never'. */
  idleReclaimEnabled?: boolean
  idleReclaimMinutes?: string
}>(), { idleReclaimEnabled: true, idleReclaimMinutes: '30' })
const emit = defineEmits<{
  'update:idleReclaimEnabled': [on: boolean]
  'update:idleReclaimMinutes': [minutes: string]
}>()

const { t } = useI18n()
const {
  testMaxWorkers, evolveReclaimMinutes, focusedReclaimHours, stuckChildTimeoutMinutes, trackDetached, deferHeavyJobs,
  autoReclaimAll, memoryReclaim, memoryReclaimIdle, memoryReclaimMax, resourceMonitor, resourceSnapshot, resourceAlerts,
  fileTreeBatchSize, memoryReclaimMaxMode, pluginLimits, diskFree,
} = useResourceLimits()
const { arenaMaxCandidates } = useArenaPrefs()

// Memory auto-reclaim: an out-of-range entry is not stored; the field goes back.
function onMemoryReclaimIdle(event: Event): void {
  const input = event.target as HTMLInputElement
  if (!setMemoryReclaimIdle(Number(input.value))) input.value = String(memoryReclaimIdle.value)
}

// LimitField holds one number: these stand for "no limit" and "automatic".
const UNLIMITED_FIELD = 0
const AUTO_FIELD = -1
const toField = (value: LimitValue): number =>
  value === 'unlimited' ? UNLIMITED_FIELD : value === 'auto' ? AUTO_FIELD : value
const fromField = (value: number): LimitValue =>
  value === UNLIMITED_FIELD ? 'unlimited' : value === AUTO_FIELD ? 'auto' : value

// The live-CLI limit: automatic (from memory, the default), a number, or none.
function liveCliField(): number {
  return memoryReclaimMaxMode.value === 'manual' ? memoryReclaimMax.value : toField(memoryReclaimMaxMode.value)
}

function onLiveCliField(next: number): void {
  const value = fromField(next)
  if (value === 'auto' || value === 'unlimited') setMemoryReclaimMaxMode(value)
  else if (setMemoryReclaimMax(value)) setMemoryReclaimMaxMode('manual')
}

// What a Navide plugin's web views and native backend may use.
interface PluginLimitRow { name: PluginLimitName; title: string; hint?: string; numberDefault: number }
const pluginLimitRows: PluginLimitRow[] = [
  { name: 'webViewsPerPlugin', title: 'plugin-web-views', numberDefault: 32 },
  { name: 'webViewsAttached', title: 'plugin-web-views-shown', numberDefault: 9 },
  { name: 'uploadFiles', title: 'plugin-upload-files', numberDefault: 100 },
  { name: 'uploadTotalMb', title: 'plugin-upload-size', numberDefault: 2048 },
  { name: 'backendRestarts', title: 'plugin-backend-restarts', hint: 'plugin-backend-restarts-hint', numberDefault: 10 },
  { name: 'networkResponseMb', title: 'plugin-network-response', numberDefault: 16 },
  { name: 'networkTimeoutSeconds', title: 'plugin-network-timeout', numberDefault: 120 },
  { name: 'networkRequests', title: 'plugin-network-requests', numberDefault: 64 },
  { name: 'networkWebSockets', title: 'plugin-network-sockets', numberDefault: 64 },
]
const hasAuto = (name: PluginLimitName): boolean => 'autoPerItemBytes' in PLUGIN_LIMITS[name]
const pluginAutoHint = (name: PluginLimitName): string | undefined => {
  const spec: LimitSpec = PLUGIN_LIMITS[name]
  return spec.autoPerItemBytes ? autoLimitHint(spec.autoPerItemBytes) : undefined
}

function onTestWorkersToggle(on: boolean): void {
  setTestMaxWorkers(on ? TEST_MAX_WORKERS_ON_DEFAULT : 0)
}

function onTestWorkersValue(event: Event): void {
  const input = event.target as HTMLInputElement
  // An out-of-range entry is not stored; put the field back to what is.
  if (!setTestMaxWorkers(Number(input.value))) input.value = String(testMaxWorkers.value)
}

// ── servers left behind by closed panes ─────────────────────────────────────
// Listed only when asked (the scan reads every orphaned process's environment)
// and stopped only by a click; the backend re-checks identity before signalling.
interface Leftover { pid: number; started_at: number; command: string; cwd: string; rss: number }
const leftovers = ref<Leftover[]>([])
const searched = ref(false)
const detachedBusy = ref(false)
const detachedError = ref('')

async function request<T>(type: string, payload: Record<string, unknown>): Promise<(T & { ok?: boolean; error?: string }) | null> {
  try {
    const res = await props.backend.send<T & { ok?: boolean; error?: string }>(type, payload)
    if (!res.ok) {
      detachedError.value = res.error?.message ?? t('settings.limits.detached-failed')
      return null
    }
    return res.payload ?? null
  } catch (err) {
    detachedError.value = err instanceof Error ? err.message : String(err)
    return null
  }
}

async function findLeftovers(): Promise<void> {
  detachedBusy.value = true
  detachedError.value = ''
  const body = await request<{ items: Leftover[] }>('limits.detached.list', {})
  detachedBusy.value = false
  leftovers.value = body?.items ?? []
  searched.value = body !== null
}

async function stopLeftover(item: Leftover): Promise<void> {
  detachedBusy.value = true
  detachedError.value = ''
  const body = await request<object>('limits.detached.stop', { pid: item.pid, started_at: item.started_at })
  detachedBusy.value = false
  if (body?.ok) leftovers.value = leftovers.value.filter((x) => x.pid !== item.pid)
  else if (body) detachedError.value = body.error ?? t('settings.limits.detached-failed')
}

function leftoverMeta(item: Leftover): string {
  return t('settings.limits.detached-meta', {
    cwd: item.cwd || '—',
    size: `${Math.round(item.rss / (1024 * 1024))} MB`,
    since: new Date(item.started_at * 1000).toLocaleString(),
  })
}

function onFocusedReclaimToggle(on: boolean): void {
  setFocusedReclaimHours(on ? FOCUSED_RECLAIM_ON_DEFAULT : 0)
}

function onFocusedReclaimValue(event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // 0 means never, which the switch expresses; the field only takes hours.
  if (next < FOCUSED_RECLAIM_MIN_HOURS || !setFocusedReclaimHours(next)) {
    input.value = String(focusedReclaimHours.value)
  }
}

// Spotlight: an opt-in hand-off, never a change Navide makes to the system.
const onMac = isMacPlatform()
const spotlightError = ref('')

async function openSpotlightSettings(): Promise<void> {
  spotlightError.value = ''
  const res = await window.agentTeam?.openSpotlightSettings?.()
  if (res && !res.ok) spotlightError.value = res.error ?? t('settings.limits.detached-failed')
}

function onEvolveReclaimToggle(on: boolean): void {
  setEvolveReclaimMinutes(on ? EVOLVE_RECLAIM_DEFAULT_MINUTES : 0)
}

function onEvolveReclaimValue(event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // 0 means never, which the switch expresses; the field only takes a grace.
  if (next < EVOLVE_RECLAIM_MIN_MINUTES || !setEvolveReclaimMinutes(next)) {
    input.value = String(evolveReclaimMinutes.value)
  }
}

function onStuckChildToggle(on: boolean): void {
  setStuckChildTimeoutMinutes(on ? STUCK_CHILD_TIMEOUT_DEFAULT_MINUTES : 0)
}

function onStuckChildValue(event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // 0 means off, which the switch expresses; the field only takes a timeout.
  if (next < STUCK_CHILD_TIMEOUT_MIN_MINUTES || !setStuckChildTimeoutMinutes(next)) {
    input.value = String(stuckChildTimeoutMinutes.value)
  }
}
</script>

<template>
  <SettingsSection :label="t('settings.section.resource-limits')" data-testid="resource-limits">
    <p class="rl-hint">{{ t('settings.limits.hint') }}</p>
    <SettingsCard>
      <SettingRow
        data-settings-section="limits-test-workers"
        :title="t('settings.limits.test-workers')"
        :description="t('settings.limits.test-workers-hint')"
        fold-description
        new-panes-only
      >
        <template #control>
          <ToggleSwitch
            :model-value="testMaxWorkers > 0"
            :aria-label="t('settings.limits.test-workers')"
            data-testid="limit-test-workers-toggle"
            @update:model-value="onTestWorkersToggle"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="testMaxWorkers > 0"
        data-settings-section="limits-test-workers-value"
        :title="t('settings.limits.test-workers-value')"
      >
        <template #control>
          <input
            class="nv-input rl-number"
            type="number"
            :min="TEST_MAX_WORKERS_MIN"
            :max="TEST_MAX_WORKERS_MAX"
            :value="testMaxWorkers"
            data-testid="limit-test-workers-value"
            @change="onTestWorkersValue"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-resource-monitor"
        :title="t('settings.limits.resource-monitor')"
        :description="t('settings.limits.resource-monitor-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="resourceMonitor"
            :aria-label="t('settings.limits.resource-monitor')"
            data-testid="limit-resource-monitor-toggle"
            @update:model-value="setResourceMonitor"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-resource-snapshot"
        :title="t('settings.limits.resource-snapshot')"
        :description="t('settings.limits.resource-snapshot-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="resourceSnapshot"
            :aria-label="t('settings.limits.resource-snapshot')"
            data-testid="limit-resource-snapshot-toggle"
            @update:model-value="setResourceSnapshot"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-resource-alerts"
        :title="t('settings.limits.resource-alerts')"
        :description="t('settings.limits.resource-alerts-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="resourceAlerts"
            :aria-label="t('settings.limits.resource-alerts')"
            data-testid="limit-resource-alerts-toggle"
            @update:model-value="setResourceAlerts"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-disk-free"
        :title="t('settings.limits.disk-free')"
        :description="t('settings.limits.disk-free-hint')"
        fold-description
      >
        <template #control>
          <LimitField
            :model-value="toField(diskFree)"
            :default-number="DISK_FREE_LIMIT.fallback"
            :unlimited-value="UNLIMITED_FIELD"
            :unlimited-label="t('settings.limits.disk-free-off')"
            :min="DISK_FREE_LIMIT.min"
            :label="t('settings.limits.disk-free')"
            testid="limit-disk-free"
            @update:model-value="(value: number) => setDiskFree(fromField(value))"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-auto-reclaim"
        :title="t('settings.limits.auto-reclaim')"
        :description="t('settings.limits.auto-reclaim-hint')"
      >
        <template #control>
          <ToggleSwitch
            :model-value="autoReclaimAll"
            :aria-label="t('settings.limits.auto-reclaim')"
            data-testid="limit-auto-reclaim-toggle"
            @update:model-value="setAutoReclaimAll"
          />
        </template>
      </SettingRow>
      <div v-if="autoReclaimAll" class="rl-sub" data-testid="limit-auto-reclaim-details">
      <SettingRow
        data-settings-section="limits-idle-reclaim"
        :title="t('settings.general.idle-reclaim')"
        :description="t('settings.general.idle-reclaim-hint')"
      >
        <template #control>
          <ToggleSwitch
            :model-value="idleReclaimEnabled"
            :aria-label="t('settings.general.idle-reclaim')"
            data-testid="limit-idle-reclaim-toggle"
            @update:model-value="(on: boolean) => emit('update:idleReclaimEnabled', on)"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="idleReclaimEnabled"
        data-settings-section="limits-idle-reclaim-after"
        :title="t('settings.general.idle-reclaim-after')"
        :description="t('settings.general.idle-reclaim-after-hint')"
      >
        <template #control>
          <select
            class="nv-input"
            :value="idleReclaimMinutes"
            :aria-label="t('settings.general.idle-reclaim-after')"
            data-testid="limit-idle-reclaim-after"
            @change="emit('update:idleReclaimMinutes', ($event.target as HTMLSelectElement).value)"
          >
            <option value="15">{{ t('settings.general.idle-reclaim-15m') }}</option>
            <option value="30">{{ t('settings.general.idle-reclaim-30m') }}</option>
            <option value="60">{{ t('settings.general.idle-reclaim-1h') }}</option>
            <option value="180">{{ t('settings.general.idle-reclaim-3h') }}</option>
            <option value="480">{{ t('settings.general.idle-reclaim-8h') }}</option>
            <option value="never">{{ t('settings.general.idle-reclaim-never') }}</option>
          </select>
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-memory-reclaim"
        :title="t('settings.limits.memory-reclaim')"
        :description="t('settings.limits.memory-reclaim-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="memoryReclaim"
            :aria-label="t('settings.limits.memory-reclaim')"
            data-testid="limit-memory-reclaim-toggle"
            @update:model-value="setMemoryReclaim"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="memoryReclaim"
        data-settings-section="limits-memory-reclaim-idle"
        :title="t('settings.limits.memory-reclaim-idle')"
      >
        <template #control>
          <input
            class="nv-input rl-number"
            type="number"
            :min="MEMORY_RECLAIM_IDLE_MIN"
            :max="MEMORY_RECLAIM_IDLE_MAX"
            :value="memoryReclaimIdle"
            data-testid="limit-memory-reclaim-idle"
            @change="onMemoryReclaimIdle"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="memoryReclaim"
        data-settings-section="limits-memory-reclaim-max"
        :title="t('settings.limits.memory-reclaim-max')"
      >
        <template #control>
          <LimitField
            :model-value="liveCliField()"
            :default-number="MEMORY_RECLAIM_MAX_DEFAULT"
            :unlimited-value="UNLIMITED_FIELD"
            :auto-value="AUTO_FIELD"
            :auto-hint="autoLimitHint()"
            :min="MEMORY_RECLAIM_MAX_MIN"
            :label="t('settings.limits.memory-reclaim-max')"
            testid="limit-memory-reclaim-max"
            @update:model-value="onLiveCliField"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-focused-reclaim"
        :title="t('settings.limits.focused-reclaim')"
        :description="t('settings.limits.focused-reclaim-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="focusedReclaimHours > 0"
            :aria-label="t('settings.limits.focused-reclaim')"
            data-testid="limit-focused-reclaim-toggle"
            @update:model-value="onFocusedReclaimToggle"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="focusedReclaimHours > 0"
        data-settings-section="limits-focused-reclaim-value"
        :title="t('settings.limits.focused-reclaim-value')"
      >
        <template #control>
          <input
            class="nv-input rl-number"
            type="number"
            :min="FOCUSED_RECLAIM_MIN_HOURS"
            :max="FOCUSED_RECLAIM_MAX_HOURS"
            :value="focusedReclaimHours"
            data-testid="limit-focused-reclaim-value"
            @change="onFocusedReclaimValue"
          />
        </template>
      </SettingRow>
      </div>
      <SettingRow
        data-settings-section="limits-evolve-reclaim"
        :title="t('settings.limits.evolve-reclaim')"
        :description="t('settings.limits.evolve-reclaim-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="evolveReclaimMinutes > 0"
            :aria-label="t('settings.limits.evolve-reclaim')"
            data-testid="limit-evolve-reclaim-toggle"
            @update:model-value="onEvolveReclaimToggle"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="evolveReclaimMinutes > 0"
        data-settings-section="limits-evolve-reclaim-value"
        :title="t('settings.limits.evolve-reclaim-value')"
      >
        <template #control>
          <input
            class="nv-input rl-number"
            type="number"
            :min="EVOLVE_RECLAIM_MIN_MINUTES"
            :max="EVOLVE_RECLAIM_MAX_MINUTES"
            :value="evolveReclaimMinutes"
            data-testid="limit-evolve-reclaim-value"
            @change="onEvolveReclaimValue"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-stuck-child"
        :title="t('settings.limits.stuck-child')"
        :description="t('settings.limits.stuck-child-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="stuckChildTimeoutMinutes > 0"
            :aria-label="t('settings.limits.stuck-child')"
            data-testid="limit-stuck-child-toggle"
            @update:model-value="onStuckChildToggle"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="stuckChildTimeoutMinutes > 0"
        data-settings-section="limits-stuck-child-value"
        :title="t('settings.limits.stuck-child-value')"
      >
        <template #control>
          <input
            class="nv-input rl-number"
            type="number"
            :min="STUCK_CHILD_TIMEOUT_MIN_MINUTES"
            :max="STUCK_CHILD_TIMEOUT_MAX_MINUTES"
            :value="stuckChildTimeoutMinutes"
            data-testid="limit-stuck-child-value"
            @change="onStuckChildValue"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-defer-heavy-jobs"
        :title="t('settings.limits.defer-heavy-jobs')"
        :description="t('settings.limits.defer-heavy-jobs-hint')"
        fold-description
      >
        <template #control>
          <ToggleSwitch
            :model-value="deferHeavyJobs"
            :aria-label="t('settings.limits.defer-heavy-jobs')"
            data-testid="limit-defer-heavy-jobs-toggle"
            @update:model-value="setDeferHeavyJobs"
          />
        </template>
      </SettingRow>
      <SettingRow
        v-if="onMac"
        data-settings-section="limits-spotlight"
        :title="t('settings.limits.spotlight')"
        :description="t('settings.limits.spotlight-hint')"
        fold-description
      >
        <template #control>
          <button type="button" class="nv-btn nv-btn--sm" data-testid="limit-spotlight-open" @click="openSpotlightSettings">
            {{ t('settings.limits.spotlight-open') }}
          </button>
        </template>
      </SettingRow>
      <p v-if="spotlightError" class="rl-error" role="alert">{{ spotlightError }}</p>
      <SettingRow
        data-settings-section="limits-detached"
        :title="t('settings.limits.detached')"
        :description="t('settings.limits.detached-hint')"
        fold-description
        new-panes-only
      >
        <template #control>
          <ToggleSwitch
            :model-value="trackDetached"
            :aria-label="t('settings.limits.detached')"
            data-testid="limit-detached-toggle"
            @update:model-value="setTrackDetached"
          />
        </template>
      </SettingRow>
      <div v-if="trackDetached" class="rl-detached">
        <button type="button" class="nv-btn nv-btn--sm" :disabled="detachedBusy" data-testid="limit-detached-find" @click="findLeftovers">
          {{ t('settings.limits.detached-find') }}
        </button>
        <p v-if="detachedError" class="rl-error" role="alert" data-testid="limit-detached-error">{{ detachedError }}</p>
        <p v-if="searched && leftovers.length === 0" class="rl-hint" data-testid="limit-detached-empty">
          {{ t('settings.limits.detached-empty') }}
        </p>
        <div v-for="item in leftovers" :key="item.pid" class="rl-row" data-testid="limit-detached-row">
          <div class="rl-row-text">
            <code v-truncate class="rl-cmd">{{ item.command }}</code>
            <span class="rl-meta">PID {{ item.pid }} · {{ leftoverMeta(item) }}</span>
          </div>
          <button type="button" class="nv-btn nv-btn--sm" :disabled="detachedBusy" data-testid="limit-detached-stop" @click="stopLeftover(item)">
            {{ t('settings.limits.detached-stop') }}
          </button>
        </div>
      </div>
      <SettingRow
        data-settings-section="limits-file-tree-batch"
        :title="t('settings.limits.file-tree-batch')"
        :description="t('settings.limits.file-tree-batch-hint')"
        fold-description
      >
        <template #control>
          <LimitField
            :model-value="fileTreeBatchSize"
            :default-number="FILE_TREE_BATCH_DEFAULT"
            :min="1"
            :step="100"
            :label="t('settings.limits.file-tree-batch')"
            testid="limit-file-tree-batch"
            @update:model-value="setFileTreeBatchSize"
          />
        </template>
      </SettingRow>
      <SettingRow
        data-settings-section="limits-arena-max"
        :title="t('settings.limits.arena-max')"
        :description="t('settings.limits.arena-max-hint')"
        fold-description
      >
        <template #control>
          <LimitField
            :model-value="arenaMaxCandidates"
            :default-number="ARENA_MAX_CANDIDATES_DEFAULT"
            :min="2"
            :label="t('settings.limits.arena-max')"
            testid="limit-arena-max"
            @update:model-value="setArenaMaxCandidates"
          />
        </template>
      </SettingRow>
    </SettingsCard>
    <p class="rl-hint rl-subhead">{{ t('settings.limits.plugins-hint') }}</p>
    <SettingsCard>
      <SettingRow
        v-for="row in pluginLimitRows"
        :key="row.name"
        :data-settings-section="`limits-plugin-${row.title}`"
        :title="t(`settings.limits.${row.title}`)"
        :description="row.hint ? t(`settings.limits.${row.hint}`) : undefined"
        :fold-description="!!row.hint"
      >
        <template #control>
          <LimitField
            :model-value="toField(pluginLimits[row.name].value)"
            :default-number="row.numberDefault"
            :unlimited-value="UNLIMITED_FIELD"
            :auto-value="hasAuto(row.name) ? AUTO_FIELD : undefined"
            :auto-hint="pluginAutoHint(row.name)"
            :min="PLUGIN_LIMITS[row.name].min"
            :label="t(`settings.limits.${row.title}`)"
            :testid="`limit-plugin-${row.name}`"
            @update:model-value="(value: number) => setPluginLimit(row.name, fromField(value))"
          />
        </template>
      </SettingRow>
    </SettingsCard>
  </SettingsSection>
</template>

<style scoped>
.rl-hint { margin: 0 0 8px; font-size: var(--font-row-desc); color: var(--text-secondary); line-height: 1.4; }
/* The rows the master switch governs sit indented under it, divided like the card's own rows. */
.rl-sub > * + * { border-top: 1px solid var(--settings-card-divider, var(--border-muted)); }
.rl-sub :deep(.setting-row) { padding-left: calc(var(--space-row-x) + 20px); }
.rl-subhead { margin-top: 16px; }
.rl-number { width: 96px; box-sizing: border-box; }
.rl-error { margin: 8px 0; font-size: var(--font-row-desc); color: var(--danger-fg); }
.rl-detached { padding: 8px 12px 12px; }
.rl-row { display: flex; align-items: center; gap: 10px; padding: 6px 0; border-top: 1px solid var(--border-muted); }
.rl-row-text { display: flex; flex-direction: column; min-width: 0; flex: 1; }
.rl-cmd { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: var(--font-row-desc); }
.rl-meta { font-size: var(--font-row-desc); color: var(--text-secondary); }
</style>
