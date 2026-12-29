<script setup lang="ts">
// A settings change an agent filled in with settings_set (tier b, plan
// cli-settings-mcp_9b3777): nothing changes until the user confirms it here.
// The backend holds the requests (settings_changes.py) and only a main
// window's own session may decide one.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useNotify } from '@navide/plugin-ui/foundation'
import type { useBackend } from '../composables/useBackend'
import { useDialogFocus } from '../composables/useDialogFocus'
import { revealInvisibleText } from '../../../shared/pluginAgentTools'
import { formatAgentSettingValue, settingLabel, type AgentSetting } from '../lib/settingsAgent'

interface SettingsAgentRequest {
  approval_id: string
  key: string
  value: unknown
  previous: unknown
  reason: string
  status: string
  requester?: { address?: string; pane_id?: string }
  setting?: AgentSetting | null
  /** Statistics or crash reports turned on before Navide receives them. */
  not_sent_yet?: boolean
}

const props = defineProps<{ backend: ReturnType<typeof useBackend> }>()
const { t } = useI18n()
const notify = useNotify()

const queue = ref<SettingsAgentRequest[]>([])
const busy = ref(false)
const current = computed(() => queue.value[0] ?? null)
const caller = computed(() =>
  revealInvisibleText(current.value?.requester?.address || current.value?.requester?.pane_id || ''),
)
const reason = computed(() => revealInvisibleText(current.value?.reason ?? ''))
const label = computed(() => (current.value ? settingLabel(t, current.value.setting, current.value.key) : ''))

function upsert(request: SettingsAgentRequest): void {
  const rest = queue.value.filter((r) => r.approval_id !== request.approval_id)
  queue.value = request.status === 'pending' ? [...rest, request] : rest
}

async function decide(approve: boolean): Promise<void> {
  const request = current.value
  if (!request || busy.value) return
  busy.value = true
  try {
    const res = await props.backend.send<{ ok: boolean; error?: string }>('settings.agent_request.decide', {
      approval_id: request.approval_id,
      approve,
    })
    if (!res.ok || !res.payload?.ok) {
      const error = res.payload?.error ?? res.error?.message ?? ''
      notify.toast(t('settings-agent.decide-failed', { error }), { type: 'error' })
    }
  } catch (err) {
    notify.toast(t('settings-agent.decide-failed', { error: String(err) }), { type: 'error' })
  } finally {
    busy.value = false
    queue.value = queue.value.filter((r) => r.approval_id !== request.approval_id)
  }
}

function onKeydown(event: KeyboardEvent): void {
  if (!current.value || event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  void decide(false)
}

const offs: Array<() => void> = []
onMounted(async () => {
  window.addEventListener('keydown', onKeydown, true)
  offs.push(props.backend.on('settings.agent_request.changed', (raw) => upsert(raw as SettingsAgentRequest)))
  try {
    const res = await props.backend.send<{ requests?: SettingsAgentRequest[] }>('settings.agent_request.list')
    for (const request of res.payload?.requests ?? []) upsert(request)
  } catch {
    // Not a main window, or the backend is restarting: requests arrive as events.
  }
})
onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true)
  for (const off of offs) off()
})

// Focus starts on "Keep as is": the safe answer.
const card = ref<HTMLElement | null>(null)
const keepButton = ref<HTMLButtonElement | null>(null)
useDialogFocus(card, () => keepButton.value)
</script>

<template>
  <div v-if="current" class="settings-agent-request nv-dialog-scrim">
    <div
      ref="card"
      class="nv-dialog"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="settings-agent-request-title"
      aria-describedby="settings-agent-request-desc"
      tabindex="-1"
    >
      <div class="nv-dialog-head">
        <div class="nv-dialog-heading">
          <h4 id="settings-agent-request-title" class="nv-dialog-title">{{ $t('settings-agent.title') }}</h4>
        </div>
      </div>
      <div id="settings-agent-request-desc" class="nv-dialog-body">
        <p>{{ $t('settings-agent.body', { caller: caller || $t('settings-agent.an-agent') }) }}</p>
        <dl class="settings-agent-request-facts">
          <dt>{{ $t('settings-agent.setting') }}</dt>
          <dd data-testid="settings-agent-request-setting">{{ label }}</dd>
          <dt>{{ $t('settings-agent.current') }}</dt>
          <dd>{{ formatAgentSettingValue(t, current.previous) }}</dd>
          <dt>{{ $t('settings-agent.proposed') }}</dt>
          <dd data-testid="settings-agent-request-value">
            {{ formatAgentSettingValue(t, current.value) }}
            <span class="settings-agent-request-tag">{{ $t('settings-agent.filled-by-agent') }}</span>
          </dd>
        </dl>
        <p v-if="current.not_sent_yet" data-testid="settings-agent-request-not-sent-yet">{{ $t('settings.privacy.not-sent-yet') }}</p>
        <div class="settings-agent-request-reason">
          <div class="settings-agent-request-label">{{ $t('settings-agent.reason') }}</div>
          <p data-testid="settings-agent-request-reason">{{ reason }}</p>
        </div>
      </div>
      <div class="nv-dialog-actions">
        <button ref="keepButton" class="nv-btn" :disabled="busy" data-testid="settings-agent-request-keep" @click="decide(false)">
          {{ $t('settings-agent.decline') }}
        </button>
        <button class="nv-btn nv-btn--primary" :disabled="busy" data-testid="settings-agent-request-confirm" @click="decide(true)">
          {{ $t('settings-agent.confirm') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.settings-agent-request {
  position: fixed;
  inset: 0;
  /* With the other agent requests (141-142), under the sign-in question (160). */
  z-index: calc(var(--z-modal) + 143);
  display: flex;
  align-items: center;
  justify-content: center;
}
.settings-agent-request-facts {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 4px 12px;
  margin: 10px 0;
}
.settings-agent-request-facts dt {
  color: var(--text-muted);
}
.settings-agent-request-facts dd {
  margin: 0;
  overflow-wrap: anywhere;
}
.settings-agent-request-tag {
  margin-left: 8px;
  padding: 0 6px;
  border-radius: 4px;
  background: var(--bg-subtle, rgba(127, 127, 127, 0.15));
  color: var(--text-muted);
  font-size: 0.85em;
}
.settings-agent-request-reason {
  border-left: 2px solid var(--border-default);
  padding-left: 8px;
}
.settings-agent-request-label {
  color: var(--text-muted);
  font-size: 0.9em;
}
.settings-agent-request-reason p {
  margin: 2px 0 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
