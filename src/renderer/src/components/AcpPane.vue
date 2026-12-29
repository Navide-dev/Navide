<script setup lang="ts">
// A CLI pane whose agent runs over the Agent Client Protocol: no PTY, no
// xterm. Navide draws the conversation from the backend's acp.* events — the
// agent's messages, its tool calls, its permission requests — and sends what is
// typed here as a prompt. App.vue reaches it only through lib/acpHost.ts (the
// AcpPaneApi it exposes); it never enters App.vue's terminal-pane refs.
//
// Text from the agent is shown as text (no HTML is rendered), and the "ACP"
// mark sits in the header the pane draws, where agent output cannot reach.
import { computed, nextTick, onBeforeUnmount, ref, watch, type ShallowUnwrapRef } from 'vue'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { paneStatusLabelText } from '../lib/paneStatusLabel'
import { statusBadgeStyle } from '../composables/useStatusBadgePrefs'
import { useAcpSession, type AcpPort, type AcpPromptResult } from '../composables/useAcpSession'
import type { AcpPaneApi } from '../lib/acpHost'
import AcpTranscriptEntry from './AcpTranscriptEntry.vue'
import ComposerMeta from './ComposerMeta.vue'
import ComposerChip from './ComposerChip.vue'
import { modeName } from '../lib/acpPane'

interface Props {
  paneId: string
  title: string
  agentKey: string
  workspacePath?: string
  isFocus?: boolean
  acpPort: AcpPort
}
const props = defineProps<Props>()

const emit = defineEmits<{
  (e: 'set-focus', ev?: MouseEvent): void
  (e: 'context-menu', ev: MouseEvent): void
  (e: 'first-output'): void
}>()

const session = useAcpSession(props.paneId, props.acpPort)
session.onFirstOutput(() => emit('first-output'))
onBeforeUnmount(() => session.dispose())

const draft = ref('')
const stopped = ref(false)
const composer = ref<HTMLTextAreaElement | null>(null)
const scroller = ref<HTMLElement | null>(null)

const displayStatus = session.displayStatus
const statusBadgeText = computed(() => paneStatusLabelText(displayStatus.value))
const statusBadgeVars = computed(() => statusBadgeStyle(displayStatus.value))
const live = computed(() => session.state.value === 'idle' || session.state.value === 'running' || session.state.value === 'cancelling')
const canSend = computed(() => live.value && draft.value.trim().length > 0)
const canCancel = computed(() => session.state.value === 'running')
const ended = computed(() => !session.startHeld?.value && (session.state.value === 'exited' || session.state.value === 'failed'))

// Follow the bottom while text streams in, but only when the reader is already
// there: measured before the DOM grows (a 'pre' watcher), scrolled after it.
const FOLLOW_SLACK_PX = 24
watch(() => [session.transcript.length, session.permissions.length, session.textSeen.value], async () => {
  const el = scroller.value
  const atBottom = !el || el.scrollHeight - el.scrollTop - el.clientHeight <= FOLLOW_SLACK_PX
  await nextTick()
  if (atBottom && scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight
}, { flush: 'pre' })

async function send(): Promise<void> {
  const text = draft.value.trim()
  if (!text || !live.value) return
  draft.value = ''
  stopped.value = false
  // Refused for sure: the text goes back to the composer (unless something new
  // was typed meanwhile). Unconfirmed is not refused: the agent may have it.
  if ((await session.prompt(text)) === 'unsent' && !draft.value) draft.value = text
}

function onKeydown(ev: KeyboardEvent): void {
  if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
    ev.preventDefault()
    void send()
  }
}

// The last start's options, so "Reconnect" starts the agent the same way.
let lastSpawn: { agentKey: string; cwd: string; outputLogFile?: string } | null = null
// Its folder, for showing changed files relative to it.
const lastSpawnCwd = ref(props.workspacePath ?? '')

// Started on a new conversation that takes a handoff (a switch back to this CLI).
const handedOver = ref(false)
// After a start that asked to reopen, or took a handoff: what the pane says about it.
const resumeNotice = computed(() => {
  const how = session.resumed.value
  if (how === 'resume' || how === 'load') return 'pane.acp.resumed'
  if (how === 'new') return session.resumeCapable.value ? 'pane.acp.resume-failed' : 'pane.acp.resume-unsupported'
  return handedOver.value && session.acpSessionId.value ? 'pane.acp.handed-over' : ''
})
const canReconnect = computed(() => ended.value && !!lastSpawn && !!session.acpSessionId.value)

async function reconnect(): Promise<void> {
  if (!lastSpawn || !session.acpSessionId.value) return
  await session.create({ ...lastSpawn, loadSessionId: session.acpSessionId.value })
}

/** Again, for a start the user had refused: asked about once more. */
async function startAgain(): Promise<void> {
  if (lastSpawn) await session.create({ ...lastSpawn, userInitiated: true, openedByHand: true })
}

const handle = {
  spawn: async (opts: { cwd: string; agentKey: string; outputLogFile?: string; resumeFromPane?: string; loadSessionId?: string; handedOver?: boolean; userInitiated?: boolean; openedByHand?: boolean }): Promise<void> => {
    lastSpawn = {
      agentKey: opts.agentKey || props.agentKey,
      cwd: opts.cwd || props.workspacePath || '',
      outputLogFile: opts.outputLogFile,
    }
    lastSpawnCwd.value = lastSpawn.cwd
    handedOver.value = opts.handedOver === true
    await session.create({ ...lastSpawn, resumeFromPane: opts.resumeFromPane, loadSessionId: opts.loadSessionId, userInitiated: opts.userInitiated, openedByHand: opts.openedByHand })
  },
  startHeld: session.startHeld,
  declineHeldStart: (): void => {
    if (session.startHeld.value) session.startHeld.value = { ...session.startHeld.value, state: 'declined' }
  },
  // A message the messaging layer rendered, as a prompt (lib/acpHost.ts deliver).
  prompt: (text: string): Promise<AcpPromptResult> => session.prompt(text),
  interrupt: (): Promise<boolean> => session.cancel(),
  kill: (): Promise<void> => session.kill(),
  focus: (): void => { composer.value?.focus() },
  acpSessionId: session.acpSessionId,
  status: session.status,
  displayStatus,
  setStopped: (value: boolean): void => { stopped.value = value },
  // Read by tests and, later, by features hooked up through acpHost.
  awaitingKind: computed<'permission' | null>(() => (session.permissions.length > 0 ? 'permission' : null)),
  text: session.text,
  textSeen: session.textSeen,
  lastActivityAt: session.lastActivityAt,
  hasDraft: computed(() => draft.value.trim().length > 0),
  permissionWaitLive: (): boolean => session.permissions.length > 0,
  // Voice and the ⌘V path put text in the composer; `submit` sends it as a prompt.
  insertText: (text: string, opts: { submit?: boolean; onSubmit?: (sent: boolean) => void } = {}): boolean => {
    if (!text || !live.value) return false
    draft.value = draft.value ? `${draft.value}${text}` : text
    if (opts.submit) {
      const toSend = draft.value.trim()
      draft.value = ''
      void session.prompt(toSend).then((r) => opts.onSubmit?.(r === 'sent' || r === 'queued'))
    }
    return true
  },
}

// Compile-time check: what this pane exposes is what lib/acpHost.ts drives.
type ExposesAcpPaneApi = ShallowUnwrapRef<typeof handle> extends AcpPaneApi ? true : never
const exposesAcpPaneApi: ExposesAcpPaneApi = true
void exposesAcpPaneApi

defineExpose(handle)

const transcript = session.transcript
const permissions = session.permissions
const modes = session.modes
const currentModeName = computed(() => (session.currentModeId.value ? modeName(modes.value, session.currentModeId.value) : ''))
</script>

<template>
  <div
    class="acp-pane"
    :class="{ focused: isFocus }"
    @mousedown.left="emit('set-focus', $event)"
    @contextmenu.prevent="emit('context-menu', $event)"
  >
    <header class="acp-header">
      <span v-truncate class="acp-title">{{ title }}</span>
      <span class="acp-mark" :title="$t('pane.acp.mark-tooltip')">ACP</span>
      <span v-if="stopped" class="acp-stopped">STOP</span>
      <span class="status" :data-status="displayStatus" :style="statusBadgeVars">{{ statusBadgeText }}</span>
    </header>
    <div ref="scroller" class="acp-transcript">
      <p v-if="session.startHeld?.value" data-testid="acp-start-held">{{ $t(session.startHeld.value.state === 'waiting' ? 'pane.terminal.start-waiting' : 'pane.terminal.start-declined') }}</p>
      <button v-if="session.startHeld?.value?.state === 'declined'" type="button" data-testid="acp-start-again" @click="startAgain">{{ $t('pane.terminal.spawn-restart') }}</button>
      <p v-if="resumeNotice" class="acp-resume" :data-resumed="session.resumed.value" data-testid="acp-resume">{{ $t(resumeNotice) }}</p>
      <AcpTranscriptEntry v-for="(entry, i) in transcript" :key="i" :entry="entry" :modes="modes" :cwd="lastSpawnCwd" />
      <div v-for="request in permissions" :key="request.requestId" class="acp-permission" data-testid="acp-permission">
        <p>{{ $t('pane.acp.permission', { title: request.title || '—' }) }}</p>
        <p v-if="session.guardReasons[request.requestId]" class="acp-guard" data-testid="acp-guard-reason">{{ session.guardReasons[request.requestId] }}</p>
        <div class="acp-permission-options">
          <button
            v-for="option in request.options"
            :key="option.optionId"
            type="button"
            :data-kind="option.kind"
            @click="session.answer(request.requestId, option.optionId)"
          >{{ option.name }}</button>
        </div>
      </div>
      <div v-if="ended" class="acp-ended" data-testid="acp-ended">
        <p>{{ session.state.value === 'failed'
          ? $t('pane.acp.failed', { reason: session.error.value })
          : $t('pane.acp.exited', { code: session.exitCode.value ?? '—' }) }}</p>
        <pre v-if="session.stderrTail.value">{{ session.stderrTail.value }}</pre>
        <button v-if="canReconnect" type="button" data-testid="acp-reconnect" @click="reconnect">{{ $t('pane.acp.reconnect') }}</button>
      </div>
    </div>
    <footer class="acp-composer">
      <textarea
        ref="composer"
        v-model="draft"
        rows="2"
        :placeholder="$t('pane.acp.placeholder')"
        :disabled="!live"
        @keydown="onKeydown"
      />
      <div class="acp-actions">
        <button type="button" :disabled="!canSend" data-testid="acp-send" @click="send">{{ $t('pane.acp.send') }}</button>
        <button v-if="canCancel" type="button" data-testid="acp-cancel" @click="session.cancel()">{{ $t('pane.acp.cancel') }}</button>
      </div>
    </footer>
    <ComposerMeta v-if="currentModeName" class="acp-composer-meta">
      <ComposerChip :label="$t('pane.acp.mode', { mode: currentModeName })" data-testid="acp-mode" />
    </ComposerMeta>
  </div>
</template>

<style scoped>
.acp-pane {
  display: flex;
  flex-direction: column;
  min-height: 0;
  height: 100%;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-base);
  overflow: hidden;
}
.acp-pane.focused { border-color: var(--accent-focus); }
.acp-header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border-bottom: 1px solid var(--border-muted);
  background: var(--bg-elevated);
  font-size: var(--font-xs);
}
.acp-title { flex: 1; min-width: 0; font-weight: 600; color: var(--text-primary); }
.acp-mark, .acp-stopped {
  padding: 0 5px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  font-size: var(--font-3xs);
  color: var(--text-secondary);
}
/* The status badge reads exactly like a terminal pane's (TerminalPane.vue). */
.status {
  font-size: var(--font-3xs);
  text-transform: uppercase;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--status-badge-bg, var(--bg-muted));
  color: var(--status-badge-fg, var(--text-secondary));
}
.status[data-status='running'] {
  background: var(--status-badge-bg, var(--success-muted));
  color: var(--status-badge-fg, var(--success-fg));
}
.status[data-status='starting'] {
  background: var(--status-badge-bg, var(--status-starting-muted));
  color: var(--status-badge-fg, var(--status-starting-fg));
}
.status[data-status='error'] {
  background: var(--status-badge-bg, var(--danger-deep));
  color: var(--status-badge-fg, var(--danger-fg));
}
.status[data-status='exited'] {
  background: var(--status-badge-bg, var(--bg-muted));
  color: var(--status-badge-fg, var(--text-primary));
}
.status[data-status='idle'] {
  background: var(--status-badge-bg, var(--status-idle-muted));
  color: var(--status-badge-fg, var(--status-idle-fg));
}
.status[data-status='awaiting'] {
  background: var(--status-badge-bg, color-mix(in srgb, var(--warning-fg) 20%, transparent));
  color: var(--status-badge-fg, var(--warning-fg));
}
.acp-transcript {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
  font-size: var(--font-sm);
  line-height: 1.5;
  color: var(--text-primary);
}
.acp-permission {
  border: 1px solid var(--warning-fg);
  border-radius: var(--radius-sm);
  padding: 6px 8px;
  margin-bottom: 8px;
}
.acp-permission-options { display: flex; flex-wrap: wrap; gap: 6px; }
.acp-guard { color: var(--warning-fg); font-size: var(--font-xs); }
.acp-ended { color: var(--text-secondary); }
.acp-resume { color: var(--text-secondary); font-size: var(--font-xs); }
.acp-resume[data-resumed='new'] { color: var(--warning-fg); }
.acp-ended pre { white-space: pre-wrap; font-size: var(--font-2xs); }
.acp-composer {
  display: flex;
  gap: 6px;
  padding: 6px 8px;
  border-top: 1px solid var(--border-muted);
}
.acp-composer textarea { flex: 1; resize: none; font: inherit; }
.acp-actions { display: flex; flex-direction: column; gap: 4px; }
/* The shared row spans the pane and lines up with the input box above it. */
.acp-pane > .acp-composer-meta { align-self: stretch; max-width: none; margin: 0; padding: 0 8px 6px; }
</style>
