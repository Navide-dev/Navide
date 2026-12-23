<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { AVAILABLE_UI_LOCALES, isBetaUiLocale } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../../composables/useBackend'
import SettingRow from './SettingRow.vue'

/**
 * Settings → Channels: the language every chat-side text (messages, buttons,
 * the "/" menu) is written in. The backend keeps it (channels.get_chat_language
 * / .set_chat_language); null means the App's language, the default. Hidden on
 * a backend that does not know it.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
}>()

const { t, locale } = useI18n()

/** undefined: not loaded (or not supported); null: same as the App. */
const language = ref<string | null | undefined>(undefined)
const busy = ref(false)
const error = ref('')

const sameAsApp = computed(() =>
  t('channels.chatLanguage.same-as-app', { language: t(`settings.appearance.language-${locale.value}`) }),
)

function label(code: string): string {
  const name = t(`settings.appearance.language-${code}`)
  return isBetaUiLocale(code) ? `${name} (${t('settings.appearance.language-beta')})` : name
}

async function request(type: string, payload: Record<string, unknown>): Promise<void> {
  try {
    const res = await props.backend.send<{ ok?: boolean; language?: string | null; error?: string }>(type, payload)
    const body = res.payload
    if (res.ok && body && body.ok !== false) {
      language.value = typeof body.language === 'string' ? body.language : null
      error.value = ''
      return
    }
    error.value = body?.error ?? res.error?.message ?? t('channels.chatLanguage.save-failed')
  } catch (err) {
    error.value = err instanceof Error ? err.message : String(err)
  }
}

onMounted(async () => {
  await request('channels.get_chat_language', {})
  // A backend without the setting: show nothing rather than an error.
  if (language.value === undefined) error.value = ''
})

async function onChange(event: Event): Promise<void> {
  const value = (event.target as HTMLSelectElement).value
  busy.value = true
  await request('channels.set_chat_language', { language: value || null })
  busy.value = false
}
</script>

<template>
  <SettingRow
    v-if="language !== undefined"
    data-settings-section="channels-chat-language"
    :title="t('channels.chatLanguage.title')"
    :description="t('channels.chatLanguage.desc')"
  >
    <template #control>
      <select
        class="nv-select cl-select"
        :value="language ?? ''"
        :disabled="busy"
        :aria-label="t('channels.chatLanguage.title')"
        data-testid="channels-chat-language"
        @change="onChange"
      >
        <option value="">{{ sameAsApp }}</option>
        <option v-for="code in AVAILABLE_UI_LOCALES" :key="code" :value="code">{{ label(code) }}</option>
      </select>
      <span v-if="error" class="cl-error" role="alert" data-testid="channels-chat-language-error">{{ error }}</span>
    </template>
  </SettingRow>
</template>

<style scoped>
.cl-select { min-width: 200px; }
.cl-error { display: block; margin-top: 4px; font-size: var(--font-row-desc); color: var(--danger-fg); }
</style>
