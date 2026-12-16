<script setup lang="ts">
// What the Formatted view shows of the pane's screen in the conversation,
// under the latest reply, where the CLI's log has nothing to say:
//  - a CLI that stopped (exited, errored, stopped): the last lines it wrote,
//    its exit message among them, as a card in the conversation's style;
//  - a panel the CLI opened over its input line while idle (/config, a picker
//    no card reads): the screen card, which takes the keyboard for the CLI.
// A menu on the idle screen is the prompt card's; a question while the CLI
// waits is too. Read from xterm's buffer on each parsed write (one per frame).
import { computed, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { inputBoxRows, progressLines } from '../lib/richLiveScreen'
import { readMenu } from '../lib/paneAnswerKeys'
import RichLinkText from './RichLinkText.vue'
import RichScreenCard from './RichScreenCard.vue'

const bridge = inject(paneInputKey, null)

/** Statuses of a CLI that is no longer running. */
const DEAD_STATUSES = new Set(['error', 'exited', 'stopped'])
/** The prompt card's window for reading a menu (RichPromptCard SCREEN_LINES). */
const MENU_LINES = 25
const EXIT_LINES = 8

const status = computed(() => bridge?.displayStatus.value ?? '')
const dead = computed(() => DEAD_STATUSES.has(status.value))

const exitLines = ref<string[]>([])
/** The CLI's own input box is on the screen now / was seen on it before. */
const boxNow = ref(false)
const boxSeen = ref(false)
const menuNow = ref(false)

/** An idle CLI that drew its input box before and has something else where it
 *  was, with no menu the prompt card reads: a panel the person works in. A CLI
 *  whose input box Navide cannot recognize never gets here. */
const panel = computed(() => status.value === 'idle' && boxSeen.value && !boxNow.value && !menuNow.value)

function read(): void {
  if (!bridge) return
  const screen = bridge.readVisibleLines?.().join('\n') ?? bridge.readVisibleScreen()
  boxNow.value = inputBoxRows(screen.split('\n')).size > 0
  if (boxNow.value) boxSeen.value = true
  menuNow.value = status.value === 'idle' && readMenu(bridge.readScreenTail(MENU_LINES)).options.length > 0
  exitLines.value = dead.value ? progressLines(screen, EXIT_LINES) : []
}

let frame = 0
function schedule(): void {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; read() })
}

let unsubscribe: (() => void) | null = null
onMounted(() => {
  unsubscribe = bridge?.onScreenChange(schedule) ?? null
  read()
})
onBeforeUnmount(() => {
  unsubscribe?.()
  if (frame) cancelAnimationFrame(frame)
})
// A status change repaints nothing by itself: read again.
watch(status, schedule)
</script>

<template>
  <div v-if="bridge && dead && exitLines.length" class="rich-exit" role="status" data-testid="rich-exit" :data-status="status" data-copy-skip>
    <div v-for="(line, i) in exitLines" :key="i" class="rich-exit-line"><RichLinkText :text="line" /></div>
  </div>
  <RichScreenCard v-else-if="bridge && panel" />
</template>

<style scoped>
.rich-exit {
  max-width: 880px;
  margin: 8px auto 20px;
  padding: 10px 14px;
  border: 1px solid color-mix(in srgb, var(--danger-fg, #cf222e) 35%, var(--border-muted));
  border-radius: var(--radius-md);
  background: color-mix(in srgb, var(--danger-fg, #cf222e) 5%, var(--bg-base));
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
.rich-exit[data-status='stopped'] {
  border-color: var(--border-muted);
  background: var(--bg-subtle);
}
</style>
