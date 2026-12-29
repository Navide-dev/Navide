<script setup lang="ts">
// "Switch CLI" from the pane menu (0.2.55): pick another CLI (and, for
// Claude Code, an account) and the backend moves the pane onto it in place,
// handing the work over (pane_cli_switch.py). Only an account id is sent.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { cliSwitchReason } from '../lib/cliSwitchReason'
import { ACP_ONLY_AGENT_SPECS } from '../lib/acpOnlyAgents'

type Send = (type: string, payload: Record<string, unknown>, timeoutMs?: number) => Promise<{ ok: boolean; payload: unknown; error: { message: string } | null }>
type On = (type: string, handler: (payload: unknown) => void) => () => void
interface Options { agents: { agent_key: string; label: string; installed?: boolean }[]; accounts: { id: string; agent_key: string; name: string }[] }
interface SwitchAnswer { ok: boolean; error?: string; error_code?: string; restored?: boolean; still_writing?: boolean; kickoff_status?: string; not_back?: 'asked' | 'itself'; handoff_unsure?: boolean }

const props = defineProps<{ paneId: string; paneName: string; agentKey: string; send: Send; on: On }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'done', agentLabel: string): void }>()

const { t } = useI18n()
/** Asking the old CLI for its notes (up to 180 s) and starting the new one. */
const SWITCH_TIMEOUT_MS = 330_000
/** The one CLI that can run a single pane on an account other than its live sign-in. */
const ACCOUNT_AGENT = 'claude'

const dialogEl = ref<HTMLElement | null>(null)
const options = ref<Options | null>(null)
const agentKey = ref('')
const accountId = ref('')
const busy = ref(false)
/** The old CLI is writing its handoff: until it is done the switch can be called off. */
const writing = ref(false)
onBeforeUnmount(props.on('pane.switch_cli_asking', (raw) => {
  const ev = raw as { pane_id?: string; asking?: boolean } | null
  if (ev?.pane_id === props.paneId) writing.value = busy.value && ev.asking === true
}))
const cancelling = ref(false)
const error = ref('')
/** The switch happened, but the handoff is not (known to be) in. */
const notice = ref('')
const NOTICE_OF: Record<string, string> = { waiting: 'handoff-waiting', unverified: 'handoff-unverified', failed: 'handoff-failed' }

onMounted(async () => {
  // Focus inside, so Escape reaches this dialog's handler.
  dialogEl.value?.focus()
  const resp = await props.send('pane.switch_cli_options', { pane_id: props.paneId })
  const loaded = resp.payload as Options | null
  if (!resp.ok || !loaded) {
    error.value = t('paneCliSwitch.failed')
    return
  }
  options.value = loaded
  agentKey.value = loaded.agents.find((a) => a.agent_key !== props.agentKey && a.installed !== false)?.agent_key ?? ''
})

// The options list only the terminal CLIs; a pane may be on one Navide runs over ACP only.
const label = (key: string): string => options.value?.agents.find((a) => a.agent_key === key)?.label
  || ACP_ONLY_AGENT_SPECS.find((s) => s.agentKey === key)?.label || key
const accounts = computed(() =>
  agentKey.value === ACCOUNT_AGENT ? (options.value?.accounts ?? []).filter((a) => a.agent_key === ACCOUNT_AGENT) : [],
)
/** The pane's own CLI is a choice only for a move to another of its accounts. */
const currentPickable = computed(() =>
  props.agentKey === ACCOUNT_AGENT && (options.value?.accounts ?? []).some((a) => a.agent_key === ACCOUNT_AGENT),
)
function chipLabel(a: { agent_key: string; label: string; installed?: boolean }): string {
  if (a.installed === false) return t('label.agent-not-installed', { label: a.label })
  return a.agent_key === props.agentKey ? t('paneCliSwitch.current-chip', { label: a.label }) : a.label
}
const canSubmit = computed(() => !!agentKey.value && !busy.value && (agentKey.value !== props.agentKey || !!accountId.value))

function pick(key: string): void {
  agentKey.value = key
  if (key !== ACCOUNT_AGENT) accountId.value = ''
}

async function submit(): Promise<void> {
  if (!canSubmit.value) return
  busy.value = true
  cancelling.value = false
  error.value = ''
  try {
    const resp = await props.send(
      'pane.switch_cli', { pane_id: props.paneId, agent_key: agentKey.value, account_id: accountId.value }, SWITCH_TIMEOUT_MS,
    )
    const answer = resp.payload as SwitchAnswer | null
    const noticeKey = NOTICE_OF[answer?.kickoff_status ?? '']
    if (resp.ok && answer?.ok && noticeKey) {
      notice.value = t(`paneCliSwitch.${noticeKey}`, { agent: label(agentKey.value) })
      return
    }
    if (resp.ok && answer?.ok) {
      emit('done', label(agentKey.value))
      return
    }
    if (answer?.not_back) {
      // The CLI it was moved to is still there; asked for, that is the one it was on.
      const [old, now] = answer.not_back === 'asked' ? [agentKey.value, props.agentKey] : [props.agentKey, agentKey.value]
      notice.value = t(answer.handoff_unsure ? 'paneCliSwitch.not-back-unsure' : 'paneCliSwitch.not-back', { old: label(old), agent: label(now) })
      return
    }
    if (answer?.error_code === 'switch-cancelled') {
      emit('close')
      return
    }
    const reason = cliSwitchReason(answer?.still_writing ? 'still-writing' : answer?.error_code, label(props.agentKey))
    error.value = answer?.restored ? t('paneCliSwitch.restored', { agent: label(props.agentKey), reason }) : t('paneCliSwitch.refused', { reason })
  } catch {
    error.value = t('paneCliSwitch.refused', { reason: cliSwitchReason(undefined) })
  } finally {
    busy.value = writing.value = false
  }
}

/** Closes the dialog. While the old CLI is still being waited for, calls the switch off
 *  first: the answer to it closes the dialog. */
async function cancel(): Promise<void> {
  if (!busy.value) {
    emit('close')
    return
  }
  if (!writing.value || cancelling.value) return
  cancelling.value = true
  await props.send('pane.switch_cli_cancel', { pane_id: props.paneId }).catch(() => null)
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key !== 'Escape') return
  e.preventDefault()
  e.stopPropagation()
  void cancel()
}
</script>

<template>
  <div class="pcs-backdrop" data-testid="pane-cli-switch" @keydown="onKeydown" @click.self="!busy && emit('close')">
    <div ref="dialogEl" class="pcs-dialog" role="dialog" aria-modal="true" :aria-label="t('paneCliSwitch.title', { name: paneName })" tabindex="-1">
      <h2 class="pcs-title">{{ t('paneCliSwitch.title', { name: paneName }) }}</h2>
      <p class="pcs-sub">{{ t('paneCliSwitch.current', { agent: label(props.agentKey) }) }}</p>
      <p v-if="notice" class="pcs-text" data-testid="pane-cli-switch-notice">{{ notice }}</p>
      <template v-else-if="options">
        <h3 class="pcs-h">{{ t('commander.swap.to') }}</h3>
        <div class="pcs-chips" role="radiogroup">
          <button
            v-for="a in options.agents"
            :key="a.agent_key"
            type="button"
            role="radio"
            class="pcs-chip"
            :class="{ active: agentKey === a.agent_key }"
            :aria-checked="agentKey === a.agent_key"
            :data-agent="a.agent_key"
            :disabled="a.installed === false || (a.agent_key === props.agentKey && !currentPickable)"
            @click="pick(a.agent_key)"
          >{{ chipLabel(a) }}</button>
        </div>
        <div class="pcs-row">
          <label class="pcs-label" for="pcs-account">{{ t('commander.swap.account') }}</label>
          <select id="pcs-account" v-model="accountId" class="pcs-select" :disabled="!accounts.length" data-testid="pane-cli-switch-account">
            <option value="">{{ t('commander.swap.account-live') }}</option>
            <option v-for="a in accounts" :key="a.id" :value="a.id">{{ a.name || a.id }}</option>
          </select>
        </div>
        <p class="pcs-text">{{ t('paneCliSwitch.how', { agent: label(agentKey) }) }}</p>
      </template>
      <p v-else-if="!error" class="pcs-muted">{{ t('commander.swap.loading') }}</p>
      <p v-if="writing" class="pcs-text" data-testid="pane-cli-switch-writing">{{ t('paneCliSwitch.writing', { agent: label(props.agentKey) }) }}</p>
      <p v-if="error" class="pcs-error" data-testid="pane-cli-switch-error">{{ error }}</p>
      <footer class="pcs-foot">
        <button type="button" class="pcs-btn" :disabled="busy && (!writing || cancelling)" data-testid="pane-cli-switch-cancel" @click="cancel">{{ notice ? t('notifyBar.close') : t('commander.swap.cancel') }}</button>
        <button v-if="!notice" type="button" class="pcs-btn pcs-btn--primary" data-testid="pane-cli-switch-submit" :disabled="!canSubmit" @click="submit">
          {{ busy ? t('commander.swap.working') : t('commander.swap.submit', { agent: label(agentKey) }) }}
        </button>
      </footer>
    </div>
  </div>
</template>

<style scoped>
/* Mounted beside `.app`, which holds the shell's font: name it here too. */
.pcs-backdrop { font-family: -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif; position: fixed; inset: 0; z-index: 1000; background: color-mix(in srgb, var(--bg-base) 60%, transparent); display: flex; align-items: center; justify-content: center; padding: 16px; }
.pcs-dialog { width: min(480px, 100%); max-height: 100%; overflow: auto; background: var(--bg-subtle); border: 1px solid var(--border-default); border-radius: var(--radius-md); padding: 18px 20px; box-shadow: var(--shadow-lg, 0 12px 32px rgba(0, 0, 0, 0.35)); outline: none; }
.pcs-title { margin: 0; font-size: var(--font-md); font-weight: 700; color: var(--text-bright); }
.pcs-sub { margin: 4px 0 0; font-size: var(--font-xs); color: var(--text-secondary); }
.pcs-h { margin: 14px 0 8px; font-size: var(--font-2xs); font-weight: 600; color: var(--text-secondary); }
.pcs-chips { display: flex; flex-wrap: wrap; gap: 6px; max-height: 112px; overflow: auto; }
.pcs-chip { background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: 999px; padding: 3px 12px; font-size: var(--font-xs); cursor: pointer; white-space: nowrap; }
.pcs-chip:disabled { opacity: 0.45; cursor: default; }
.pcs-chip.active { border-color: var(--accent-fg); background: var(--accent-subtle); color: var(--accent-fg); }
.pcs-row { display: flex; align-items: center; gap: 10px; margin-top: 10px; }
.pcs-label { font-size: var(--font-xs); color: var(--text-secondary); white-space: nowrap; }
.pcs-select { min-width: 0; flex: 1; background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 4px 8px; font: inherit; font-size: var(--font-xs); }
.pcs-text { margin: 12px 0 0; font-size: var(--font-xs); color: var(--text-primary); line-height: var(--lh-base); }
.pcs-muted { margin: 12px 0 0; color: var(--text-muted); font-size: var(--font-2xs); }
.pcs-error { margin: 12px 0 0; color: var(--danger-fg); font-size: var(--font-xs); }
.pcs-foot { display: flex; justify-content: flex-end; gap: 8px; margin-top: 18px; }
.pcs-btn { background: var(--bg-base); color: var(--text-primary); border: 1px solid var(--border-default); border-radius: var(--radius-sm); padding: 5px 14px; font-size: var(--font-xs); cursor: pointer; }
.pcs-btn:disabled { opacity: 0.5; cursor: default; }
.pcs-btn--primary { background: var(--accent-emphasis); border-color: var(--accent-emphasis); color: var(--text-on-emphasis); }
</style>
