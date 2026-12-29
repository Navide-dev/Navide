<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { useBackend } from '../../composables/useBackend'
import SettingsSection from './SettingsSection.vue'
import SettingsCard from './SettingsCard.vue'
import SettingRow from './SettingRow.vue'
import ToggleSwitch from './ToggleSwitch.vue'

/**
 * Settings → System → Privacy & network: the two opt-in switches for anonymous
 * usage statistics and crash reports (kept by the backend, telemetry.*), and
 * every other place the app connects to. Turning a switch on goes through a
 * consent dialog showing the exact bytes that will be sent; turning it off
 * applies at once and asks whether to delete what was already sent.
 */
const props = defineProps<{
  backend: Pick<ReturnType<typeof useBackend>, 'send'>
  /** The Updates page's own automatic-check setting, shown here too. */
  autoCheck: boolean
  /** Until the main process answers, `autoCheck` is only a default and is not shown as a switch. */
  autoCheckRead: 'loading' | 'read' | 'failed'
}>()
const emit = defineEmits<{
  'update:autoCheck': [value: boolean]
  'open-cloud': []
}>()

const { t, locale } = useI18n()

type Kind = 'usage' | 'crash'
interface TelemetryState {
  usage_enabled: boolean
  crash_enabled: boolean
  last_sent: { kind: Kind; at: number } | null
  next_usage_send_day: string | null
  delete_pending: boolean
  /** False while nothing receives these yet, so nothing is sent. */
  service_ready: boolean
}

const state = ref<TelemetryState>({
  usage_enabled: false,
  crash_enabled: false,
  last_sent: null,
  next_usage_send_day: null,
  delete_pending: false,
  service_ready: true,
})

async function request<T>(type: string, payload: Record<string, unknown>): Promise<T | null> {
  try {
    const res = await props.backend.send<T>(type, payload)
    return res.ok && res.payload ? res.payload : null
  } catch {
    return null
  }
}

async function load(): Promise<void> {
  const next = await request<Partial<TelemetryState>>('telemetry.get', {})
  if (!next) return
  state.value = {
    usage_enabled: next.usage_enabled === true,
    crash_enabled: next.crash_enabled === true,
    last_sent: next.last_sent ?? null,
    next_usage_send_day: typeof next.next_usage_send_day === 'string' ? next.next_usage_send_day : null,
    delete_pending: next.delete_pending === true,
    service_ready: next.service_ready !== false,
  }
}

const trustRefresh = ref(true)
const trustRefreshBridge = window.agentTeam?.trustRefresh
/** Shown as a switch only once main answered with a real value, never as a guessed default. */
const trustRefreshRead = ref<'loading' | 'read' | 'failed'>(trustRefreshBridge ? 'loading' : 'failed')

onMounted(() => {
  void load()
  void trustRefreshBridge?.get().then((value) => {
    if (typeof value !== 'boolean') {
      trustRefreshRead.value = 'failed'
      return
    }
    trustRefresh.value = value
    trustRefreshRead.value = 'read'
  }).catch(() => { trustRefreshRead.value = 'failed' })
})

async function setTrustRefresh(value: boolean): Promise<void> {
  if (!trustRefreshBridge) return
  const next = await trustRefreshBridge.set(value).catch(() => trustRefresh.value)
  if (typeof next === 'boolean') trustRefresh.value = next
}

function formatDate(date: Date): string {
  return date.toLocaleDateString(locale.value, { month: 'long', day: 'numeric' })
}

/** Something is on the server to delete: a send happened, or an earlier delete still waits.
 *  One that waits for the service is only kept: asking again would add nothing. */
const hasSent = computed(() => state.value.last_sent !== null || (state.value.delete_pending && state.value.service_ready))

const sentDescription = computed(() => {
  if (state.value.delete_pending) return t(state.value.service_ready ? 'settings.privacy.sent.pending' : 'settings.privacy.sent.kept')
  const last = state.value.last_sent
  if (!last) return t('settings.privacy.sent.none')
  return t('settings.privacy.sent.last', {
    date: formatDate(new Date(last.at * 1000)),
    kind: t(last.kind === 'crash' ? 'settings.privacy.preview.tab-crash' : 'settings.privacy.preview.tab-usage'),
  })
})

/** "YYYY-MM-DD" read as a local calendar day. */
const nextSendLabel = computed(() => {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(state.value.next_usage_send_day ?? '')
  if (!match) return ''
  const day = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
  return t('settings.privacy.preview.next', { date: formatDate(day) })
})

// ── Preview body (shared by the consent and preview dialogs) ──────────────
const previewTab = ref<Kind>('usage')
const previewBodies = ref<Partial<Record<Kind, string>>>({})

async function showPreview(kind: Kind): Promise<void> {
  previewTab.value = kind
  if (previewBodies.value[kind] !== undefined) return
  const res = await request<{ body?: unknown }>('telemetry.preview', { kind })
  if (res && typeof res.body === 'string') previewBodies.value = { ...previewBodies.value, [kind]: res.body }
}
const previewBody = computed(() => previewBodies.value[previewTab.value] ?? '')

type Dialog =
  | { type: 'consent'; kind: Kind }
  | { type: 'off'; kind: Kind }
  | { type: 'preview' }
  | { type: 'delete' }
const dialog = ref<Dialog | null>(null)
/** The switch the consent or turned-off dialog is about. */
const dialogKind = computed<Kind>(() => (dialog.value && 'kind' in dialog.value ? dialog.value.kind : 'usage'))
const busy = ref(false)

function openPreviewDialogs(next: Dialog, kind: Kind): void {
  previewBodies.value = {}
  dialog.value = next
  void showPreview(kind)
}

async function onSwitch(kind: Kind, on: boolean): Promise<void> {
  if (on) {
    openPreviewDialogs({ type: 'consent', kind }, kind)
    return
  }
  if (kind === 'usage') state.value.usage_enabled = false
  else state.value.crash_enabled = false
  await request('telemetry.set', { [`${kind}_enabled`]: false })
  dialog.value = { type: 'off', kind }
  void load()
}

async function agree(kind: Kind): Promise<void> {
  busy.value = true
  await request('telemetry.set', { [`${kind}_enabled`]: true })
  busy.value = false
  dialog.value = null
  await load()
}

async function deleteSent(): Promise<void> {
  busy.value = true
  await request('telemetry.delete_sent', {})
  busy.value = false
  dialog.value = null
  await load()
}

function copyPreview(): void {
  void navigator.clipboard?.writeText(previewBody.value).catch(() => undefined)
}
</script>

<template>
  <SettingsSection :label="t('settings.privacy.section.share')" data-testid="privacy-share">
    <p v-if="!state.service_ready" class="pn-notice" data-testid="privacy-not-sent-yet">{{ t('settings.privacy.not-sent-yet') }}</p>
    <SettingsCard>
      <SettingRow :title="t('settings.privacy.usage-enabled')" :description="t('settings.privacy.usage.desc')">
        <template #control>
          <span class="pn-controls">
            <button type="button" class="nv-btn nv-btn--sm" data-testid="privacy-usage-preview" @click="openPreviewDialogs({ type: 'preview' }, 'usage')">{{ t('settings.privacy.preview-button') }}</button>
            <ToggleSwitch
              :model-value="state.usage_enabled"
              :aria-label="t('settings.privacy.usage-enabled')"
              data-testid="privacy-usage-switch"
              @update:model-value="(v) => onSwitch('usage', v)"
            />
          </span>
        </template>
      </SettingRow>
      <SettingRow :title="t('settings.privacy.crash-enabled')" :description="t('settings.privacy.crash.desc')">
        <template #control>
          <span class="pn-controls">
            <button type="button" class="nv-btn nv-btn--sm" data-testid="privacy-crash-preview" @click="openPreviewDialogs({ type: 'preview' }, 'crash')">{{ t('settings.privacy.preview-button') }}</button>
            <ToggleSwitch
              :model-value="state.crash_enabled"
              :aria-label="t('settings.privacy.crash-enabled')"
              data-testid="privacy-crash-switch"
              @update:model-value="(v) => onSwitch('crash', v)"
            />
          </span>
        </template>
      </SettingRow>
      <SettingRow :title="t('settings.privacy.sent.title')" :description="sentDescription">
        <template #control>
          <button
            type="button"
            class="nv-btn nv-btn--sm"
            :class="{ 'nv-btn--danger': hasSent }"
            :disabled="!hasSent"
            data-testid="privacy-delete"
            @click="dialog = { type: 'delete' }"
          >{{ t('settings.privacy.delete-button') }}</button>
        </template>
      </SettingRow>
    </SettingsCard>
  </SettingsSection>

  <SettingsSection :label="t('settings.privacy.section.connections')">
    <SettingsCard>
      <SettingRow :title="t('settings.privacy.updates.title')" :description="t('settings.privacy.updates.desc')">
        <template #control>
          <ToggleSwitch
            v-if="autoCheckRead === 'read'"
            :model-value="autoCheck"
            :aria-label="t('settings.privacy.updates.title')"
            data-testid="privacy-auto-check"
            @update:model-value="(v) => emit('update:autoCheck', v)"
          />
          <span v-else-if="autoCheckRead === 'failed'" class="pn-unknown" data-testid="privacy-auto-check-unknown">{{ t('settings.privacy.unknown') }}</span>
        </template>
      </SettingRow>
      <SettingRow :title="t('settings.privacy.trust.title')" :description="t('settings.privacy.trust.desc')">
        <template #control>
          <ToggleSwitch
            v-if="trustRefreshRead === 'read'"
            :model-value="trustRefresh"
            :aria-label="t('settings.privacy.trust.title')"
            data-testid="privacy-trust-refresh"
            @update:model-value="(v) => setTrustRefresh(v)"
          />
          <span v-else-if="trustRefreshRead === 'failed'" class="pn-unknown" data-testid="privacy-trust-refresh-unknown">{{ t('settings.privacy.unknown') }}</span>
        </template>
      </SettingRow>
    </SettingsCard>
  </SettingsSection>

  <SettingsSection :label="t('settings.privacy.section.other')">
    <SettingsCard>
      <SettingRow :title="t('settings.nav.crossDevice')" :description="t('settings.privacy.cloud.desc')">
        <template #control>
          <button type="button" class="nv-btn nv-btn--sm" data-testid="privacy-open-cloud" @click="emit('open-cloud')">{{ t('settings.privacy.cloud.go') }}</button>
        </template>
      </SettingRow>
      <SettingRow :title="t('settings.privacy.manual.title')" :description="t('settings.privacy.manual.desc')" />
    </SettingsCard>
  </SettingsSection>

  <Teleport to="body">
  <div v-if="dialog" class="pn-backdrop" @click.self="dialog = null">
    <div
      class="pn-dialog"
      :class="{ 'pn-dialog--wide': dialog.type === 'consent' || dialog.type === 'preview' }"
      role="dialog"
      aria-modal="true"
      aria-labelledby="pn-dialog-title"
      :data-testid="`privacy-dialog-${dialog.type}`"
    >
      <template v-if="dialog.type === 'consent' || dialog.type === 'preview'">
        <h3 id="pn-dialog-title" class="pn-dialog-title">
          {{ dialog.type === 'preview'
            ? t('settings.privacy.preview.title')
            : t(`settings.privacy.consent.${dialogKind}-title`) }}
        </h3>
        <p v-if="!state.service_ready" class="pn-dialog-text" data-testid="privacy-dialog-not-sent-yet">{{ t('settings.privacy.not-sent-yet') }}</p>
        <p class="pn-dialog-text">
          {{ dialog.type === 'preview'
            ? t('settings.privacy.preview.text')
            : t(`settings.privacy.consent.${dialogKind}-text`) }}
        </p>
        <div class="pn-box">
          <div class="pn-box-head">
            <div class="pn-tabs" role="tablist">
              <button
                v-for="kind in (['usage', 'crash'] as const)"
                :key="kind"
                type="button"
                role="tab"
                class="pn-tab"
                :class="{ active: previewTab === kind }"
                :aria-selected="previewTab === kind"
                :data-testid="`privacy-tab-${kind}`"
                @click="showPreview(kind)"
              >{{ t(`settings.privacy.preview.tab-${kind}`) }}</button>
            </div>
            <span v-if="previewTab === 'usage' && nextSendLabel" class="pn-next">{{ nextSendLabel }}</span>
          </div>
          <!-- The exact bytes that will be sent: rendered as text, never reformatted. -->
          <pre class="pn-body" data-testid="privacy-preview-body" v-text="previewBody"></pre>
          <p class="pn-foot">{{ t('settings.privacy.preview.footer') }}</p>
        </div>
        <div class="pn-actions">
          <template v-if="dialog.type === 'consent'">
            <button type="button" class="nv-btn" data-testid="privacy-consent-cancel" @click="dialog = null">{{ t('settings.privacy.cancel') }}</button>
            <button
              type="button"
              class="nv-btn nv-btn--primary"
              :disabled="busy || previewBodies[dialogKind] === undefined"
              data-testid="privacy-consent-agree"
              @click="agree(dialogKind)"
            >{{ t('settings.privacy.consent.agree') }}</button>
          </template>
          <template v-else>
            <button type="button" class="nv-btn" data-testid="privacy-preview-copy" @click="copyPreview">{{ t('settings.privacy.preview.copy') }}</button>
            <button type="button" class="nv-btn" data-testid="privacy-preview-close" @click="dialog = null">{{ t('settings.privacy.preview.close') }}</button>
          </template>
        </div>
      </template>

      <template v-else-if="dialog.type === 'off'">
        <h3 id="pn-dialog-title" class="pn-dialog-title">{{ t(`settings.privacy.off.${dialogKind}-title`) }}</h3>
        <p v-if="!state.service_ready" class="pn-dialog-text" data-testid="privacy-dialog-not-sent-yet">{{ t('settings.privacy.not-sent-yet') }}</p>
        <p class="pn-dialog-text">{{ t('settings.privacy.off.text') }}</p>
        <div class="pn-actions">
          <button type="button" class="nv-btn" data-testid="privacy-off-keep" @click="dialog = null">{{ t('settings.privacy.off.keep') }}</button>
          <button type="button" class="nv-btn nv-btn--danger" :disabled="busy" data-testid="privacy-off-delete" @click="deleteSent">{{ t('settings.privacy.off.delete') }}</button>
        </div>
      </template>

      <template v-else>
        <h3 id="pn-dialog-title" class="pn-dialog-title">{{ t('settings.privacy.delete.title') }}</h3>
        <p class="pn-dialog-text">{{ t('settings.privacy.delete.text') }}</p>
        <div class="pn-actions">
          <button type="button" class="nv-btn" data-testid="privacy-delete-cancel" @click="dialog = null">{{ t('settings.privacy.cancel') }}</button>
          <button type="button" class="nv-btn nv-btn--danger" :disabled="busy" data-testid="privacy-delete-ok" @click="deleteSent">{{ t('settings.privacy.delete.ok') }}</button>
        </div>
      </template>
    </div>
  </div>
  </Teleport>
</template>

<style scoped>
.pn-controls { display: inline-flex; align-items: center; gap: 8px; }
.pn-notice { margin: 0 0 8px; font-size: var(--font-row-desc); line-height: 1.5; color: var(--text-secondary); }
.pn-unknown { font-size: var(--font-xs); color: var(--text-secondary); }
/* Teleported to <body>: above the Settings dialog, with the app font. */
.pn-backdrop { position: fixed; inset: 0; z-index: calc(var(--z-modal) + 130); display: flex; align-items: center; justify-content: center; background: color-mix(in srgb, var(--bg-base) 55%, transparent); font-family: var(--font-ui); }
.pn-dialog { width: min(460px, calc(100vw - 32px)); max-height: calc(100vh - 64px); display: flex; flex-direction: column; gap: 10px; padding: 16px 18px; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-elevated); box-shadow: var(--shadow-lg, 0 8px 24px rgba(0, 0, 0, 0.3)); }
.pn-dialog--wide { width: min(640px, calc(100vw - 32px)); }
.pn-dialog-title { margin: 0; font-size: var(--font-sm); overflow-wrap: anywhere; }
.pn-dialog-text { margin: 0; font-size: var(--font-xs); line-height: 1.5; color: var(--text-secondary); }
.pn-box { display: flex; flex-direction: column; min-height: 0; border: 1px solid var(--border-default); border-radius: var(--radius-sm); overflow: hidden; }
.pn-box-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 8px; background: var(--bg-subtle); border-bottom: 1px solid var(--border-muted); }
.pn-tabs { display: flex; gap: 4px; }
.pn-tab { padding: 3px 10px; border: 1px solid transparent; border-radius: var(--radius-sm); background: none; color: var(--text-secondary); font-size: var(--font-xs); cursor: pointer; }
.pn-tab.active { border-color: var(--border-default); background: var(--bg-elevated); color: var(--text-primary); font-weight: 600; }
.pn-next { font-size: var(--font-xs); color: var(--text-secondary); white-space: nowrap; }
.pn-body { margin: 0; padding: 10px 12px; min-height: 120px; max-height: 320px; overflow: auto; font-family: var(--font-mono); font-size: var(--font-xs); line-height: 1.5; white-space: pre; }
.pn-foot { margin: 0; padding: 6px 10px; border-top: 1px solid var(--border-muted); font-size: var(--font-xs); color: var(--text-secondary); }
.pn-actions { display: flex; justify-content: flex-end; gap: 8px; margin-top: 4px; }
</style>
