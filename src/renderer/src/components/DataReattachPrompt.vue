<script setup lang="ts">
// After returning from a version that ran on separate data, offer on launch to
// reattach the original data. Same wording as Settings → Updates → Install
// another version. "Later" closes the card in every window for this launch
// (main keeps that), while the offer stays in Settings until the data is
// reattached.
import { onMounted, onUnmounted, ref } from 'vue'
import type { DataReattachState, VersionsBridge } from '../../../shared/releaseCatalog'
import PathText from './settings/PathText.vue'

const state = ref<DataReattachState | null>(null)
const open = ref(false)
const failed = ref(false)
const done = ref<{ keptSeparatePath?: string } | null>(null)
// Main broadcasts the change before reattachData resolves; the window that
// asked keeps its card to show the outcome.
let reattaching = false

function bridge(): VersionsBridge | undefined {
  return (window as { agentTeam?: { versions?: VersionsBridge } }).agentTeam?.versions
}

function later(): void {
  open.value = false
  void bridge()?.dismissReattachPrompt().catch(() => {})
}

/** Another window pressed "Later" or reattached: close here too. */
function onStateChanged(next: DataReattachState): void {
  const prev = state.value
  state.value = next
  if (done.value || reattaching) return
  if (prev?.available !== next.available || prev?.promptDismissed !== next.promptDismissed) open.value = false
}

let stopListening: (() => void) | undefined

async function reattach(): Promise<void> {
  failed.value = false
  reattaching = true
  const result = await bridge()?.reattachData().catch(() => null)
  reattaching = false
  if (result?.ok) done.value = { keptSeparatePath: result.keptSeparatePath }
  else failed.value = true
}

onMounted(async () => {
  stopListening = bridge()?.onReattachStateChanged(onStateChanged)
  try {
    state.value = (await bridge()?.getReattachState()) ?? null
  } catch {
    // No answer, no card; Settings still offers it.
  }
  open.value = state.value?.available === true && !state.value.promptDismissed
})
onUnmounted(() => stopListening?.())
</script>

<template>
  <div v-if="open" class="nv-reattach" role="dialog" aria-modal="false" :aria-label="$t('updater.versions.reattach.ok')" data-testid="reattach-prompt">
    <div class="nv-reattach-text">
      <template v-if="done">
        <p>{{ $t('updater.versions.reattach.done') }}</p>
        <p v-if="done.keptSeparatePath">{{ $t('updater.versions.reattach.kept') }} <PathText :path="done.keptSeparatePath" /></p>
      </template>
      <template v-else>
        <p>{{ $t('updater.versions.reattach.prompt', { version: state?.separatedVersion ?? '' }) }}</p>
        <p v-if="failed" class="nv-reattach-err" role="alert">{{ $t('updater.versions.reattach.failed') }}</p>
      </template>
    </div>
    <div class="nv-reattach-actions">
      <button v-if="done" type="button" class="nv-btn nv-btn--sm" data-testid="reattach-prompt-close" @click="open = false">{{ $t('updater.versions.reattach.close') }}</button>
      <template v-else>
        <button type="button" class="nv-btn nv-btn--sm" data-testid="reattach-prompt-later" @click="later">{{ $t('updater.versions.reattach.later') }}</button>
        <button type="button" class="nv-btn nv-btn--sm nv-btn--primary" data-testid="reattach-prompt-ok" @click="reattach">{{ $t('updater.versions.reattach.ok') }}</button>
      </template>
    </div>
  </div>
</template>

<style scoped>
.nv-reattach {
  position: fixed;
  left: 50%;
  /* Above the Developer Mode reminder, which sits at the same centre. */
  bottom: calc(var(--space-6) + 64px);
  z-index: 36;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  max-width: min(560px, calc(100vw - 32px));
  padding: 10px 12px 10px 14px;
  border-left: 3px solid var(--accent-fg);
  border-radius: var(--radius-sm);
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-sm);
  transform: translateX(-50%);
  box-shadow: var(--shadow-md);
}
.nv-reattach-text { min-width: 0; }
.nv-reattach-text p { margin: 0; }
.nv-reattach-err { color: var(--danger-fg); }
.nv-reattach-actions { display: flex; flex: none; gap: 8px; }
</style>
