<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../../composables/useBackend'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'

/**
 * Settings → General → Scheduler: how many times scheduled jobs run a day,
 * the shortest interval of an agent's job and the longest of any job. The
 * backend keeps the values (scheduler.settings.get / .set); null means no cap.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()

const { t } = useI18n()

type Key = 'max_runs_per_day' | 'agent_max_runs_per_day' | 'agent_min_every_ms' | 'max_every_ms'
type RunSettings = Record<Key, number | null>

const MINUTE_MS = 60_000
const DAY_MS = 24 * 60 * MINUTE_MS

/**
 * One row per setting. The field shows the value divided by `scale` (minutes
 * or days for the intervals); `first` is what a cap starts from when "no cap"
 * is unticked, and a row without it cannot be turned off.
 */
const ROWS: Array<{ key: Key; label: string; max: number; scale: number; unit?: string; first?: number }> = [
  { key: 'max_runs_per_day', label: 'per-job', max: 1440, scale: 1, first: 24 },
  { key: 'agent_max_runs_per_day', label: 'agent-job', max: 1440, scale: 1, first: 288 },
  { key: 'agent_min_every_ms', label: 'agent-min-every', max: 1440, scale: MINUTE_MS, unit: 'minutes' },
  { key: 'max_every_ms', label: 'max-every', max: 36500, scale: DAY_MS, unit: 'days', first: 366 * DAY_MS },
]
type Row = (typeof ROWS)[number]

const settings = ref<RunSettings | null>(null)
const busy = ref(false)
const error = ref('')

function shown(row: Row): string {
  const value = settings.value?.[row.key]
  return value == null ? '' : String(Math.round(value / row.scale))
}

async function request(type: string, payload: Record<string, unknown>): Promise<RunSettings | null> {
  try {
    const res = await props.backend.send<{ ok?: boolean; settings?: RunSettings }>(type, payload)
    if (res.ok && res.payload?.settings) return res.payload.settings
    error.value = res.error?.message ?? t('settings.scheduler.save-failed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
  return null
}

onMounted(async () => {
  settings.value = await request('scheduler.settings.get', {})
})

async function save(key: Key, value: number | null): Promise<void> {
  busy.value = true
  error.value = ''
  const next = await request('scheduler.settings.set', { settings: { [key]: value } })
  busy.value = false
  if (next) settings.value = next
}

function onValue(row: Row, event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // An out-of-range entry is not sent; put the field back to what is.
  if (!Number.isInteger(next) || next < 1 || next > row.max) {
    input.value = shown(row)
    return
  }
  void save(row.key, next * row.scale)
}

function onNoCap(row: Row, event: Event): void {
  const off = (event.target as HTMLInputElement).checked
  void save(row.key, off ? null : (row.first ?? null))
}
</script>

<template>
  <SettingsSection :label="t('settings.section.scheduler')" data-testid="scheduler-runs">
    <p class="sr-hint">{{ t('settings.scheduler.hint') }}</p>
    <SettingsCard>
      <SettingRow
        v-for="row in ROWS"
        :key="row.key"
        :data-settings-section="`general-scheduler-${row.label}`"
        :title="t(`settings.scheduler.${row.label}`)"
        :description="t(`settings.scheduler.${row.label}-hint`)"
      >
        <template #control>
          <span class="sr-control">
            <input
              v-if="settings && settings[row.key] !== null"
              class="nv-input sr-number"
              type="number"
              min="1"
              :max="row.max"
              :value="shown(row)"
              :disabled="busy"
              :aria-label="t(`settings.scheduler.${row.label}`)"
              :data-testid="`scheduler-${row.label}-value`"
              @change="onValue(row, $event)"
            />
            <span v-if="row.unit && settings && settings[row.key] !== null" class="sr-unit">
              {{ t(`settings.scheduler.unit-${row.unit}`) }}
            </span>
            <label v-if="row.first !== undefined" class="sr-no-cap">
              <input
                type="checkbox"
                :checked="settings?.[row.key] === null"
                :disabled="busy || !settings"
                :data-testid="`scheduler-${row.label}-no-cap`"
                @change="onNoCap(row, $event)"
              />
              {{ t('settings.scheduler.no-cap') }}
            </label>
          </span>
        </template>
      </SettingRow>
    </SettingsCard>
    <p v-if="error" class="sr-error" role="alert" data-testid="scheduler-runs-error">{{ error }}</p>
  </SettingsSection>
</template>

<style scoped>
.sr-hint { margin: 0 0 8px; font-size: var(--font-row-desc); color: var(--text-secondary); line-height: 1.4; }
.sr-error { margin: 8px 0; font-size: var(--font-row-desc); color: var(--danger-fg); }
.sr-control { display: inline-flex; align-items: center; gap: 10px; }
.sr-number { width: 96px; box-sizing: border-box; }
.sr-unit { font-size: var(--font-row-desc); color: var(--text-secondary); white-space: nowrap; }
.sr-no-cap { display: inline-flex; align-items: center; gap: 4px; font-size: var(--font-row-desc); white-space: nowrap; }
</style>
