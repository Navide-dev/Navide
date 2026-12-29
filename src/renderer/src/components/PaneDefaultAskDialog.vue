<script setup lang="ts">
// Asked once after an update: an API key was chosen for new panes and the user
// has not said since whether new panes may be billed by usage. One row per CLI;
// answering takes its row away. Closing answers nothing: it is asked again at
// the next launch.
import { nextTick, onMounted, ref } from 'vue'

export interface PaneDefaultAsk {
  agentKey: string
  profileId: string
  name: string
}

const props = defineProps<{
  asks: PaneDefaultAsk[]
  /** Records the answer; true when it was stored. */
  answer: (ask: PaneDefaultAsk, keep: boolean) => Promise<boolean>
}>()
const emit = defineEmits<{ close: [] }>()

const busy = ref(false)
const failed = ref(false)
const dialog = ref<HTMLDivElement | null>(null)

async function choose(ask: PaneDefaultAsk, keep: boolean): Promise<void> {
  if (busy.value) return
  busy.value = true
  failed.value = false
  try {
    failed.value = !(await props.answer(ask, keep))
  } catch {
    failed.value = true
  } finally {
    busy.value = false
    // The pressed button goes with its row, or was disabled: Esc needs the focus in
    // here, and Enter must not find a button.
    dialog.value?.focus()
  }
}

onMounted(async () => {
  await nextTick()
  dialog.value?.focus()
})
</script>

<template>
  <Teleport to="body">
    <div
      ref="dialog"
      class="pane-default-ask nv-modal-overlay"
      tabindex="-1"
      data-testid="pane-default-ask"
      @click.self="emit('close')"
      @keydown.esc="emit('close')"
    >
      <section
        class="card nv-modal-shell nv-modal-shell--compact"
        role="dialog"
        aria-modal="true"
        :aria-label="$t('pane-default-ask.title')"
      >
        <header>
          <h2>{{ $t('pane-default-ask.title') }}</h2>
          <button
            type="button"
            class="nv-btn nv-btn--ghost nv-btn--sm"
            :aria-label="$t('announce.close')"
            data-testid="pane-default-ask-close"
            @click="emit('close')"
          >×</button>
        </header>
        <div
          v-for="ask in asks"
          :key="ask.agentKey"
          class="ask"
          :data-testid="`pane-default-ask-${ask.agentKey}`"
        >
          <p>{{ $t(`pane-default-ask.${ask.agentKey}`, { name: ask.name }) }}</p>
          <div class="actions">
            <button type="button" class="nv-btn" :disabled="busy" data-testid="pane-default-ask-login" @click="choose(ask, false)">
              {{ $t(`pane-default-ask.${ask.agentKey}-login`) }}
            </button>
            <button type="button" class="nv-btn" :disabled="busy" data-testid="pane-default-ask-keep" @click="choose(ask, true)">
              {{ $t(`pane-default-ask.${ask.agentKey}-keep`) }}
            </button>
          </div>
        </div>
        <p v-if="failed" class="failed" role="alert">{{ $t('pane-default-ask.failed') }}</p>
        <p class="note">{{ $t('pane-default-ask.note') }}</p>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.pane-default-ask {
  position: fixed;
  inset: 0;
  z-index: calc(var(--z-modal) + 131);
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--modal-backdrop);
}
.card {
  max-height: 100%;
  overflow-y: auto;
  padding: 20px;
}
header { display: flex; align-items: flex-start; justify-content: space-between; gap: 8px; }
h2 { margin: 0 0 8px; font-size: 17px; }
p { margin: 0 0 12px; color: var(--text-secondary); overflow-wrap: anywhere; }
.ask { margin-bottom: 16px; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.failed { color: var(--danger-fg); }
.note { margin: 0; font-size: 12px; }
</style>
