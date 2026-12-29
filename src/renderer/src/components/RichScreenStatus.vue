<script setup lang="ts">
// What the Formatted view shows of the pane's screen in the conversation,
// under the latest reply, where the CLI's log has nothing to say:
//  - a CLI that stopped (exited, errored, stopped): the last lines it wrote,
//    its exit message among them, as a card in the conversation's style;
//  - a panel the CLI opened over its input line while idle (/config, a picker
//    no card reads): the screen card, which takes the keyboard for the CLI.
// A menu on the idle screen is the prompt card's; a question while the CLI
// waits is too. Read from xterm's buffer on each parsed write (one per frame).
import { computed, getCurrentInstance, inject, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { inputBoxRows, progressLines } from '../lib/richLiveScreen'
import { menuIsOpen } from '../lib/paneAnswerKeys'
import { boxHolds } from '../lib/terminalPaidMenu'
import RichLinkText from './RichLinkText.vue'
import RichScreenCard from './RichScreenCard.vue'

const bridge = inject(paneInputKey, null)
// The screen card took the keyboard by itself.
const emit = defineEmits<{ keyboard: [card: HTMLElement]; closed: [] }>()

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

/** The keys a panel says it takes, on one of the screen's last rows. */
const PANEL_HINT = /\b(esc|escape) to (close|cancel|exit|go back|dismiss)\b|\benter to (select|confirm|change|apply)\b|↑\s*\/?\s*↓|\bto (navigate|select)\b/i
const PANEL_HINT_ROWS = 4
const hintNow = ref(false)

/** An idle CLI with no input box on screen and no menu the prompt card reads,
 *  that either drew its input box before (the panel opened over it) or shows
 *  the keys a panel takes at the bottom: a panel the person works in. */
const panel = computed(
  () => status.value === 'idle' && !boxNow.value && !menuNow.value && (boxSeen.value || hintNow.value)
)

/** What is written in this pane's input box, whole: the terminal tracks only
 *  the last characters typed (draftText), and not an edit made further back.
 *  The CLI's box is compared with both: the tracked line is the one that
 *  matches while this box is ahead of the CLI (an input method composing) or
 *  behind it (a line typed in the terminal view, taken in a moment later). */
const self = getCurrentInstance()
function written(): string {
  const view = (self?.proxy?.$el as Node | null | undefined)?.parentElement?.closest('.rich-view')
  return view?.parentElement?.querySelector<HTMLTextAreaElement>('[data-testid="rich-composer-input"]')?.value ?? ''
}

function read(): void {
  if (!bridge) return
  const screen = bridge.readVisibleLines?.().join('\n') ?? bridge.readVisibleScreen()
  // A numbered line being written reads as a menu's row, not as the box it is in.
  boxNow.value = inputBoxRows(screen.split('\n')).size > 0 || [written(), bridge.draftText()].some((line) => boxHolds(screen, line))
  if (boxNow.value) boxSeen.value = true
  menuNow.value = status.value === 'idle' && menuIsOpen(bridge.readScreenTail(MENU_LINES), screen)
  const rows = screen.split('\n').filter((row) => row.trim())
  hintNow.value = rows.slice(-PANEL_HINT_ROWS).some((row) => PANEL_HINT.test(row))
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
// The panel's card is gone (the panel closed, or the CLI exited over it).
watch(
  () => !!bridge && !!panel.value && !(dead.value && exitLines.value.length > 0),
  (shown, was) => { if (was && !shown) emit('closed') },
)
</script>

<template>
  <div v-if="bridge && dead && exitLines.length" class="rich-exit" role="status" data-testid="rich-exit" :data-status="status" data-copy-skip>
    <div v-for="(line, i) in exitLines" :key="i" class="rich-exit-line"><RichLinkText :text="line" /></div>
  </div>
  <RichScreenCard v-else-if="bridge && panel" @keyboard="emit('keyboard', $event)" />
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
