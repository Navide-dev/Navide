<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../../composables/useBackend'
import SettingRow from './SettingRow.vue'

/**
 * Settings → Channels: how many lines one chat sender may send into one pane
 * per minute. The backend keeps it (channels.get_chat_rate / .set_chat_rate);
 * null means no cap, the default. Hidden on a backend that does not know it.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()

const { t } = useI18n()

/** The largest cap the backend takes. */
const MAX = 1000
/** The number a cap starts from when "no cap" is unticked. */
const FIRST_CAP = 30

/** undefined: not loaded (or not supported); null: no cap. */
const max = ref<number | null | undefined>(undefined)
const busy = ref(false)
const error = ref('')

async function request(type: string, payload: Record<string, unknown>): Promise<void> {
  try {
    const res = await props.backend.send<{ ok?: boolean; max?: number | null; error?: string }>(type, payload)
    const body = res.payload
    if (res.ok && body && body.ok !== false) {
      max.value = typeof body.max === 'number' ? body.max : null
      error.value = ''
      return
    }
    error.value = body?.error ?? res.error?.message ?? t('channels.chatRate.save-failed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}

onMounted(async () => {
  await request('channels.get_chat_rate', {})
  // A backend without the setting: show nothing rather than an error.
  if (max.value === undefined) error.value = ''
})

async function save(value: number | null): Promise<void> {
  busy.value = true
  await request('channels.set_chat_rate', { max: value })
  busy.value = false
}

function onValue(event: Event): void {
  const input = event.target as HTMLInputElement
  const next = Number(input.value)
  // An out-of-range entry is not sent; put the field back to what is.
  if (!Number.isInteger(next) || next < 1 || next > MAX) {
    input.value = String(max.value ?? '')
    return
  }
  void save(next)
}

function onNoCap(event: Event): void {
  void save((event.target as HTMLInputElement).checked ? null : FIRST_CAP)
}
</script>

<template>
  <SettingRow
    v-if="max !== undefined"
    data-settings-section="channels-chat-rate"
    :title="t('channels.chatRate.title')"
    :description="t('channels.chatRate.desc')"
  >
    <template #control>
      <span class="cr-control">
        <input
          v-if="max !== null"
          class="nv-input cr-number"
          type="number"
          min="1"
          :max="MAX"
          :value="max"
          :disabled="busy"
          :aria-label="t('channels.chatRate.title')"
          data-testid="channels-chat-rate-value"
          @change="onValue"
        />
        <label class="cr-no-cap">
          <input
            type="checkbox"
            :checked="max === null"
            :disabled="busy"
            data-testid="channels-chat-rate-no-cap"
            @change="onNoCap"
          />
          {{ t('channels.chatRate.no-cap') }}
        </label>
      </span>
      <span v-if="error" class="cr-error" role="alert" data-testid="channels-chat-rate-error">{{ error }}</span>
    </template>
  </SettingRow>
</template>

<style scoped>
.cr-control { display: inline-flex; align-items: center; gap: 10px; }
.cr-number { width: 96px; box-sizing: border-box; }
.cr-no-cap { display: inline-flex; align-items: center; gap: 4px; font-size: var(--font-row-desc); white-space: nowrap; }
.cr-error { display: block; margin-top: 4px; font-size: var(--font-row-desc); color: var(--danger-fg); }
</style>
