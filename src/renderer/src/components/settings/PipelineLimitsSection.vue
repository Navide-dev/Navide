<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../../composables/useBackend'
import { applyPipelineLimits, DEFAULT_LIMITS, type PipelineLimits } from '../../lib/pipelineGraph'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'

/**
 * Settings → General → Pipelines: the ceilings a pipeline's loops, retries,
 * retry wait and sub-pipeline nesting may reach. The backend keeps the values
 * (pipeline.limits.get / .set); null means no limit.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()

const { t } = useI18n()

type Key = keyof PipelineLimits

const MINUTE_MS = 60_000

/** One row per setting; the field shows the value divided by `scale`. */
const ROWS: Array<{ key: Key; label: string; scale: number; unit?: string }> = [
  { key: 'max_loops', label: 'max-loops', scale: 1 },
  { key: 'max_tries', label: 'max-tries', scale: 1 },
  { key: 'max_subpipeline_depth', label: 'max-depth', scale: 1 },
  { key: 'max_parallel_commands', label: 'max-parallel', scale: 1 },
  { key: 'max_retry_wait_ms', label: 'max-wait', scale: MINUTE_MS, unit: 'minutes' },
]
type Row = (typeof ROWS)[number]

const settings = ref<PipelineLimits | null>(null)
const busy = ref(false)
const error = ref('')

function shown(row: Row): string {
  const value = settings.value?.[row.key]
  return value == null ? '' : String(Math.round(value / row.scale))
}

async function request(type: string, payload: Record<string, unknown>): Promise<PipelineLimits | null> {
  try {
    const res = await props.backend.send<{ ok?: boolean; settings?: PipelineLimits }>(type, payload)
    if (res.ok && res.payload?.settings) {
      applyPipelineLimits(res.payload.settings)
      return res.payload.settings
    }
    error.value = res.error?.message ?? t('settings.pipelineLimits.save-failed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
  return null
}

onMounted(async () => {
  settings.value = await request('pipeline.limits.get', {})
})

async function save(key: Key, value: number | null): Promise<void> {
  busy.value = true
  error.value = ''
  const next = await request('pipeline.limits.set', { settings: { [key]: value } })
  busy.value = false
  if (next) settings.value = next
}

function onValue(row: Row, event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // An out-of-range entry is not sent; put the field back to what is.
  if (!Number.isInteger(next) || next < 1) {
    input.value = shown(row)
    return
  }
  void save(row.key, next * row.scale)
}

function onNoCap(row: Row, event: Event): void {
  const off = (event.target as HTMLInputElement).checked
  void save(row.key, off ? null : DEFAULT_LIMITS[row.key])
}
</script>

<template>
  <SettingsSection :label="t('settings.section.pipelines')" data-testid="pipeline-limits">
    <SettingsCard>
      <SettingRow
        v-for="row in ROWS"
        :key="row.key"
        :data-settings-section="`general-pipeline-${row.label}`"
        :title="t(`settings.pipelineLimits.${row.label}`)"
        :description="t(`settings.pipelineLimits.${row.label}-hint`)"
      >
        <template #control>
          <span class="pl-control">
            <input
              v-if="settings && settings[row.key] !== null"
              class="nv-input pl-number"
              type="number"
              min="1"
              :value="shown(row)"
              :disabled="busy"
              :aria-label="t(`settings.pipelineLimits.${row.label}`)"
              :data-testid="`pipeline-${row.label}-value`"
              @change="onValue(row, $event)"
            />
            <span v-if="row.unit && settings && settings[row.key] !== null" class="pl-unit">
              {{ t('settings.pipelineLimits.unit-minutes') }}
            </span>
            <label class="pl-no-cap">
              <input
                type="checkbox"
                :checked="settings?.[row.key] === null"
                :disabled="busy || !settings"
                :data-testid="`pipeline-${row.label}-no-cap`"
                @change="onNoCap(row, $event)"
              />
              {{ t('settings.pipelineLimits.no-cap') }}
            </label>
          </span>
        </template>
      </SettingRow>
    </SettingsCard>
    <p v-if="error" class="pl-error" role="alert" data-testid="pipeline-limits-error">{{ error }}</p>
  </SettingsSection>
</template>

<style scoped>
.pl-error { margin: 8px 0; font-size: var(--font-row-desc); color: var(--danger-fg); }
.pl-control { display: inline-flex; align-items: center; gap: 10px; }
.pl-number { width: 96px; box-sizing: border-box; }
.pl-unit { font-size: var(--font-row-desc); color: var(--text-secondary); white-space: nowrap; }
.pl-no-cap { display: inline-flex; align-items: center; gap: 4px; font-size: var(--font-row-desc); white-space: nowrap; }
</style>
