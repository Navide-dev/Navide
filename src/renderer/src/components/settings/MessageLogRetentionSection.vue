<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../../composables/useBackend'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'

/**
 * Settings → General → Message log: how many days messages between panes (and
 * what became of each cli_send) are kept. The backend keeps the value
 * (agent_msg.log_settings_get / _set); null keeps everything.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()

const { t } = useI18n()

const MAX_DAYS = 36500
/** What the field starts from when "keep all" is unticked. */
const FIRST_DAYS = 30

/** undefined until loaded; null keeps everything. */
const days = ref<number | null | undefined>(undefined)
const busy = ref(false)
const error = ref('')

async function request(type: string, payload: Record<string, unknown>): Promise<boolean> {
  try {
    const res = await props.backend.send<{ ok?: boolean; retention_days?: number | null }>(type, payload)
    if (res.ok && res.payload && 'retention_days' in res.payload) {
      days.value = res.payload.retention_days ?? null
      return true
    }
    error.value = res.error?.message ?? t('settings.message-log.save-failed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
  return false
}

onMounted(() => {
  void request('agent_msg.log_settings_get', {})
})

async function save(value: number | null): Promise<void> {
  busy.value = true
  error.value = ''
  await request('agent_msg.log_settings_set', { retention_days: value })
  busy.value = false
}

function onValue(event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // An out-of-range entry is not sent; put the field back to what is.
  if (!Number.isInteger(next) || next < 1 || next > MAX_DAYS) {
    input.value = days.value == null ? '' : String(days.value)
    return
  }
  void save(next)
}

function onKeepAll(event: Event): void {
  void save((event.target as HTMLInputElement).checked ? null : FIRST_DAYS)
}
</script>

<template>
  <SettingsSection :label="t('settings.section.message-log')" data-testid="message-log-retention">
    <SettingsCard>
      <SettingRow
        data-settings-section="general-message-log-retention"
        :title="t('settings.message-log.retention')"
        :description="t('settings.message-log.retention-hint')"
      >
        <template #control>
          <span class="ml-control">
            <input
              v-if="days != null"
              class="nv-input ml-number"
              type="number"
              min="1"
              :max="MAX_DAYS"
              :value="days"
              :disabled="busy"
              :aria-label="t('settings.message-log.retention')"
              data-testid="message-log-retention-days"
              @change="onValue"
            />
            <span v-if="days != null" class="ml-unit">{{ t('settings.message-log.unit-days') }}</span>
            <label class="ml-keep-all">
              <input
                type="checkbox"
                :checked="days === null"
                :disabled="busy || days === undefined"
                data-testid="message-log-retention-keep-all"
                @change="onKeepAll"
              />
              {{ t('settings.message-log.keep-all') }}
            </label>
          </span>
        </template>
      </SettingRow>
    </SettingsCard>
    <p v-if="error" class="ml-error" role="alert" data-testid="message-log-retention-error">{{ error }}</p>
  </SettingsSection>
</template>

<style scoped>
.ml-error { margin: 8px 0; font-size: var(--font-row-desc); color: var(--danger-fg); }
.ml-control { display: inline-flex; align-items: center; gap: 10px; }
.ml-number { width: 96px; box-sizing: border-box; }
.ml-unit { font-size: var(--font-row-desc); color: var(--text-secondary); white-space: nowrap; }
.ml-keep-all { display: inline-flex; align-items: center; gap: 4px; font-size: var(--font-row-desc); white-space: nowrap; }
</style>
