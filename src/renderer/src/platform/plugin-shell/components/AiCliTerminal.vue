<script setup lang="ts">
// Minimal terminal host for embedded CLI agent panels (AiCliDock).
// Deliberately a slim wrapper over useTerminal instead of reusing
// TerminalPane: this panel needs tryReattach/pasteText (not in TerminalPane's
// expose) and none of its header chrome (loop/rebuild/drag/minimize). All
// xterm, scrollback, UTF-8 and resize behavior stays inside useTerminal.
import { onMounted, onUnmounted, ref, watch } from 'vue'
import { useTerminal } from '@navide/terminal'
import { useTheme } from '@navide/plugin-ui/foundation'
import type { MentionCandidate, TerminalDockPort } from '@navide/terminal'
import { agentProfileFor } from '../agentProfile'

const props = defineProps<{
  paneId: string
  terminalPort: TerminalDockPort
  workspacePath?: string
  /** Resolves the addresses offered by the @-mention menu, with the group and
   *  status words already translated by the host. A getter, called on the `@`
   *  keystroke rather than on every render — see TerminalPane's copy of this
   *  prop for why. */
  mentionCandidates?: (paneId: string) => MentionCandidate[]
}>()

const containerRef = ref<HTMLElement | null>(null)
const terminal = useTerminal(props.paneId, props.terminalPort, {
  workspacePath: props.workspacePath,
  mentionCandidates: () => props.mentionCandidates?.(props.paneId) ?? [],
  agentProfileFor,
})
const { theme } = useTheme()
watch(theme, () => terminal.updateXtermTheme())

onMounted(() => {
  if (containerRef.value) terminal.mount(containerRef.value)
})

// A start in a folder the user has not allowed yet waits here, as a pane does in
// the main window (lib/heldPaneStarts.ts): it goes on by itself once they allow it.
/** An answer can arrive before the start it is for has been refused. */
const JUST_ALLOWED_MS = 10_000
let allowed = { path: '', at: 0 }
/** Guard went off; a start refused after that is tried once more. */
let guardOffAt = 0
const startHeld = terminal.startHeld

function startHeldNow(): void {
  void terminal.startHeldNow(false).catch(() => { /* rendered inside the terminal */ })
}

const stopFolderAnswers = props.terminalPort.onFolderAnswered?.(({ path, state }) => {
  if (state === 'approved') allowed = { path, at: Date.now() }
  if (state === 'guard-off') guardOffAt = startHeld?.value?.state === 'waiting' ? 0 : Date.now()
  if (startHeld?.value?.state !== 'waiting') return
  // A card that ran out is asked for again, whichever folder it was for.
  if (state === 'lapsed' || state === 'guard-off') startHeldNow()
  else if (startHeld.value.path !== path) return
  else if (state === 'approved') startHeldNow()
  else if (state === 'declined') terminal.declineHeldStart()
})
watch(() => startHeld?.value, (held) => {
  // Next task: the start that was just refused is still on its way out, and a
  // new one is dropped until it is.
  if (held?.state !== 'waiting') return
  if (held.path === allowed.path && Date.now() - allowed.at < JUST_ALLOWED_MS) setTimeout(startHeldNow)
  else if (Date.now() - guardOffAt < JUST_ALLOWED_MS) {
    guardOffAt = 0
    setTimeout(startHeldNow)
  }
})
// A backend that restarted no longer has the card.
watch(() => props.terminalPort.status.value, (status) => {
  if (status === 'connected' && startHeld?.value?.state === 'waiting') startHeldNow()
})

let unmounted = false
onUnmounted(() => {
  unmounted = true
  stopFolderAnswers?.()
})

/** A start here is a person's press unless the caller says otherwise. Resolves
 *  once the CLI has started, or will not: what a caller does after a start waits
 *  for the user with it. */
async function spawn(opts: Parameters<typeof terminal.spawn>[0]): Promise<void> {
  await terminal.spawn({ userInitiated: true, ...opts })
  let waited = false
  while (!unmounted && (startHeld?.value?.state === 'waiting' || (waited && terminal.status.value === 'starting'))) {
    waited = true
    await new Promise((r) => setTimeout(r, 200))
  }
}

defineExpose({
  spawn,
  tryReattach: terminal.tryReattach,
  pasteText: terminal.pasteText,
  readVisibleScreen: terminal.readVisibleScreen,
  readScreenTail: terminal.readScreenTail,
  interrupt: terminal.interrupt,
  kill: terminal.kill,
  /** Cancel an in-flight terminal.create and return the pane to the Start UI.
   *  A bare cancelPendingCreate leaves status at 'starting' (its other callers
   *  respawn immediately); this panel instead goes back to idle. Writing the
   *  returned refs is sanctioned surface (cf. TerminalPane's setStopped). */
  cancelPendingCreate: async (): Promise<void> => {
    if (startHeld?.value) await terminal.kill()
    await terminal.cancelPendingCreate()
    terminal.status.value = 'idle'
    terminal.startingStartedAt.value = null
  },
  focus: terminal.focus,
  fitTerminal: terminal.fitTerminal,
  status: terminal.status,
  displayStatus: terminal.displayStatus,
  sessionId: terminal.sessionId,
  error: terminal.error,
  lastRawActivityAt: terminal.lastRawActivityAt,
})
</script>

<template>
  <div ref="containerRef" class="ai-cli-xterm-host" :data-pane-id="paneId">
    <p v-if="startHeld" class="ai-cli-held" role="status" data-testid="ai-cli-start-held">{{
      $t(startHeld.state === 'waiting' ? 'pane.terminal.start-waiting' : 'pane.terminal.start-declined')
    }}</p>
  </div>
</template>

<style scoped>
.ai-cli-xterm-host {
  flex: 1;
  min-height: 0;
  padding: 4px 8px;
  position: relative;
  background: var(--bg-base);
}

.ai-cli-held {
  color: var(--text-secondary);
  font-size: var(--font-xs);
  left: 0;
  margin: 0;
  padding: 12px;
  position: absolute;
  right: 0;
  top: 0;
  z-index: 1;
}
</style>
