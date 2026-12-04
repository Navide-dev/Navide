<script setup lang="ts">
// Shown in the main window when the Mini-IDE could not be opened (G4): why,
// and the three ways back — retry the open, repair an unreadable storage
// record (storage failures only), reinstall from Navide Marketplace. Every
// action goes to the Host, never the backend, so the panel works without one.
// It replaces the message box that offered no action; the old Mini-IDE copy
// still takes over first where it can, exactly as before.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { invokeCommand } from '@navide/plugin-ui/shared'
import { useDialogFocus } from '../composables/useDialogFocus'

export interface MiniIdeUnavailableNotice {
  kind: 'diff' | 'file' | 'bare'
  reason: string
  storage: boolean
  /** The open Retry repeats; without one the panel offers no Retry. */
  requestId?: string
}

const props = defineProps<{ notice: MiniIdeUnavailableNotice }>()
const emit = defineEmits<{ close: [] }>()
const { t } = useI18n()

const summary = computed(() => t(`label.mini-ide-recovery-kind-${props.notice.kind}`))

const retrying = ref(false)
const retryMessage = ref('')
async function retry(): Promise<void> {
  const retryV2 = window.agentTeam?.retryMiniIdeV2
  const requestId = props.notice.requestId
  if (!retryV2 || !requestId || retrying.value) return
  retrying.value = true
  retryMessage.value = ''
  try {
    const result = await retryV2(requestId)
    // A failed retry brings this panel back with the new reason.
    if (result.ok) emit('close')
    else retryMessage.value = t('label.plans-retry-failed', { reason: result.reason ?? '' })
  } catch (err) {
    retryMessage.value = t('label.plans-retry-failed', { reason: err instanceof Error ? err.message : String(err) })
  } finally {
    retrying.value = false
  }
}

const repairing = ref(false)
const repairMessage = ref('')
async function repair(): Promise<void> {
  const repairRecord = window.agentTeam?.repairMiniIdeStorageRecord
  if (!repairRecord || repairing.value) return
  repairing.value = true
  repairMessage.value = ''
  try {
    const result = await repairRecord()
    repairMessage.value = !result.ok
      ? t('label.plans-repair-failed', { reason: result.reason ?? '' })
      : result.repaired
        ? t('label.mini-ide-repair-done')
        : t('label.plans-repair-clean')
  } catch (err) {
    repairMessage.value = t('label.plans-repair-failed', { reason: err instanceof Error ? err.message : String(err) })
  } finally {
    repairing.value = false
  }
}

// Installing stays the user's own press on the Marketplace page, so the panel
// gets out of its way once the page is open.
const reinstallMessage = ref('')
async function reinstall(): Promise<void> {
  const result = await invokeCommand('ui.plugins.openMarketplace', { id: 'navide.mini-ide' })
  if (result.ok) {
    emit('close')
    return
  }
  reinstallMessage.value = t('label.plans-reinstall-failed', { reason: result.error ?? '' })
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') return
  event.preventDefault()
  event.stopPropagation()
  emit('close')
}
onMounted(() => window.addEventListener('keydown', onKeydown, true))
onBeforeUnmount(() => window.removeEventListener('keydown', onKeydown, true))

const card = ref<HTMLElement | null>(null)
const retryButton = ref<HTMLButtonElement | null>(null)
const reinstallButton = ref<HTMLButtonElement | null>(null)
useDialogFocus(card, () => retryButton.value ?? reinstallButton.value)
</script>

<template>
  <div class="mini-ide-recovery nv-dialog-scrim" data-mini-ide-recovery-panel>
    <div
      ref="card"
      class="nv-dialog nv-dialog--standard"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby="mini-ide-recovery-title"
      aria-describedby="mini-ide-recovery-desc"
      tabindex="-1"
    >
      <div class="nv-dialog-head">
        <span class="nv-dialog-icon nv-dialog-icon--danger" aria-hidden="true">
          <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round">
            <path d="M8 1.8 14.6 13.6H1.4Z" stroke-linejoin="round" />
            <path d="M8 6.2v3.4M8 11.6v.1" />
          </svg>
        </span>
        <div class="nv-dialog-heading">
          <h4 id="mini-ide-recovery-title" class="nv-dialog-title">{{ t('label.mini-ide-recovery-title') }}</h4>
        </div>
      </div>
      <div id="mini-ide-recovery-desc" class="nv-dialog-body">
        <p>{{ summary }}</p>
        <p v-if="notice.reason" class="mini-ide-recovery__reason" data-mini-ide-recovery-reason>
          {{ t('label.mini-ide-recovery-reason', { reason: notice.reason }) }}
        </p>
        <p v-if="retryMessage" class="mini-ide-recovery__message" data-mini-ide-retry-error>{{ retryMessage }}</p>
        <p v-if="repairMessage" class="mini-ide-recovery__message" data-mini-ide-repair-message>{{ repairMessage }}</p>
        <p v-if="reinstallMessage" class="mini-ide-recovery__message" data-mini-ide-reinstall-error>{{ reinstallMessage }}</p>
      </div>
      <div class="nv-dialog-actions">
        <button class="nv-btn" data-mini-ide-recovery-close @click="emit('close')">
          {{ t('confirm-close.confirm') }}
        </button>
        <button
          v-if="notice.storage"
          class="nv-btn"
          data-mini-ide-repair
          :disabled="repairing"
          @click="repair()"
        >
          {{ t(repairing ? 'label.plans-repair-running' : 'label.plans-repair-record') }}
        </button>
        <button
          ref="reinstallButton"
          class="nv-btn"
          :class="{ 'nv-btn--primary': !notice.requestId }"
          data-mini-ide-reinstall
          @click="reinstall()"
        >
          {{ t('label.plans-reinstall-marketplace') }}
        </button>
        <button
          v-if="notice.requestId"
          ref="retryButton"
          class="nv-btn nv-btn--primary"
          data-mini-ide-retry
          :disabled="retrying"
          @click="retry()"
        >
          {{ t(retrying ? 'label.plans-retry-running' : 'label.mini-ide-retry') }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* semantic.css styles the scrim's look only; each dialog positions its own
   overlay. */
.mini-ide-recovery {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 150);
  display: flex;
  align-items: center;
  justify-content: center;
}
.mini-ide-recovery__reason,
.mini-ide-recovery__message {
  margin: 6px 0 0;
  overflow-wrap: anywhere;
  color: var(--text-muted);
  font-size: 0.9em;
}
</style>
