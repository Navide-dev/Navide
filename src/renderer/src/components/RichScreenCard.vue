<script setup lang="ts">
// A screen the Formatted view has no card of its own for — a panel such as
// /config, a picker no reader knows, a question with no options to read — as a
// card in the conversation's style: the CLI's text and colours with its frames
// and its own input box left out. Keys typed on the card, paste included, go
// to the CLI exactly as typed in the terminal. A click goes to the CLI as a
// click on the same screen cell when the CLI takes the mouse; otherwise a
// click on an option row moves the CLI's cursor there. Read from xterm's buffer on each parsed write (one
// read per frame).
// Given a command, it is a running step taken over: only that command's rows,
// the keyboard taken at once, the CLI's hint keys as buttons, and given back
// when focus leaves it.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'
import {
  cardColumn,
  commandCardRows,
  commandHintKeys,
  cursorMoveKeys,
  cursorRuns,
  screenCardRows,
  type CardRow,
} from '../lib/richLiveScreen'
import { stripKeyAction } from '../lib/liveScreenKeys'
import { waitsForDialog } from '../platform/terminal/lib/autoFocus'
import { extractClipboardImage } from '../platform/terminal/lib/clipboardImage'
import RichLinkText from './RichLinkText.vue'

const props = withDefaults(defineProps<{ command?: string }>(), { command: '' })
const emit = defineEmits<{ release: []; drawn: []; keyboard: [card: HTMLElement] }>()
const bridge = inject(paneInputKey, null)
const agentKey = computed(() => bridge?.agentKey.value ?? '')
const rows = shallowRef<CardRow[]>([])
const root = ref<HTMLElement | null>(null)
/** The card showed up while the person was typing: it asks for the keyboard
 *  rather than take it. */
const asking = ref(false)

function read(): void {
  if (!bridge) return
  // Untrimmed, so each row keeps its place on the screen for a click.
  if (!props.command) {
    rows.value = screenCardRows(bridge.readStyledScreen())
    return
  }
  // Taken over: like a small terminal, what is typed into the CLI's input
  // line shows, with the cursor where the terminal's is.
  rows.value = commandCardRows(screenCardRows(bridge.readStyledScreen(), { keepInput: true }), props.command)
  cursor.value = bridge.cursorCell?.() ?? null
}
const cursor = shallowRef<{ row: number; col: number } | null>(null)
watch(rows, () => emit('drawn'), { flush: 'post' })
function runsOf(row: CardRow) {
  const at = cursor.value
  return props.command && at && at.row === row.screenRow ? cursorRuns(row, at.col) : row.runs
}
const hintKeys = computed(() => (props.command ? commandHintKeys(rows.value) : []))

let frame = 0
function schedule(): void {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; read() })
}

const COMPOSER_INPUT = '[data-testid="rich-composer-input"]'

/** The keyboard comes to the card when nothing in this pane is being typed:
 *  focus is nowhere, on this pane, or on its input box with nothing in it.
 *  Never from another pane or another part of the window. */
function takeKeyboard(): void {
  const el = root.value
  if (waitsForDialog(takeKeyboard, el)) return
  const pane = el?.closest('.rich-view')?.parentElement
  const active = document.activeElement as HTMLElement | null
  if (!el || !pane) return
  if (active && active !== document.body && !pane.contains(active)) return
  const composer = pane.querySelector<HTMLTextAreaElement | HTMLInputElement>(COMPOSER_INPUT)
  if (active && active === composer && composer.value.trim()) {
    asking.value = true
    return
  }
  el.focus({ preventScroll: true })
  emit('keyboard', el)
}

let unsubscribe: (() => void) | null = null
onMounted(() => {
  unsubscribe = bridge?.onScreenChange(schedule) ?? null
  read()
  // Taken over: the person asked for the keyboard. Otherwise after the input
  // box's own focus on mount (a macrotask, after every nextTick).
  if (props.command) void nextTick(() => root.value?.focus({ preventScroll: true }))
  else setTimeout(takeKeyboard, 0)
})
onBeforeUnmount(() => {
  unsubscribe?.()
  if (frame) cancelAnimationFrame(frame)
  // Leaving with the keyboard: it goes back to this pane's input box.
  const el = root.value
  const pane = el?.closest('.rich-view')?.parentElement
  if (el && pane && el.contains(document.activeElement)) {
    void nextTick(() => pane.querySelector<HTMLElement>(COMPOSER_INPUT)?.focus({ preventScroll: true }))
  }
})

const isMac = /Mac/i.test(typeof navigator === 'undefined' ? '' : navigator.platform || '')

function onKeydown(e: KeyboardEvent): void {
  if (!bridge) return
  const action = stripKeyAction(e, {
    isMac,
    isAgentPane: !!agentKey.value && agentKey.value !== 'terminal',
    appCursorKeys: bridge.cursorKeysApplication(),
  })
  if (!action) return
  e.preventDefault()
  e.stopPropagation()
  if (action.kind === 'newline') bridge.typeNewline()
  else bridge.typeKeys(action.data)
}

/** ⌘V (Ctrl+V off macOS): the terminal's paste path — text as is, a
 *  screenshot written out and its path pasted (lib/clipboardImage.ts). */
function onPaste(e: ClipboardEvent): void {
  if (!bridge) return
  e.preventDefault()
  e.stopPropagation()
  const text = (e.clipboardData?.getData('text/plain') ?? '').replace(/\r\n?/g, '\n')
  if (text) {
    bridge.insertText(text)
    return
  }
  const image = extractClipboardImage(e.clipboardData)
  if (!image) return
  void bridge.saveClipboardImage(image).then((path) => {
    if (path) bridge.insertText(path)
  })
}

function onFocus(): void {
  asking.value = false
}

/** Taken over, focus leaving for anything outside the card gives it back; the
 *  window losing focus does not. */
function onFocusOut(e: FocusEvent): void {
  if (!props.command) return
  const next = e.relatedTarget as Node | null
  if (next && root.value?.contains(next)) return
  setTimeout(() => {
    if (!document.hasFocus()) return
    if (root.value?.contains(document.activeElement)) return
    emit('release')
  }, 0)
}

/** A key as the keyboard shows it. */
function keyGlyph(key: string): string {
  if (key === 'esc') return 'Esc'
  const letter = key === 'ctrl-b' ? 'B' : 'C'
  return isMac ? `⌃${letter}` : `Ctrl+${letter}`
}

function sendKey(data: string): void {
  bridge?.typeKeys(data)
}

/** Where in the row's text a click landed, in characters. */
function clickOffset(e: MouseEvent, rowEl: HTMLElement): number {
  type CaretDoc = Document & { caretPositionFromPoint?(x: number, y: number): { offsetNode: Node; offset: number } | null }
  const doc = document as CaretDoc
  const pos = doc.caretPositionFromPoint?.(e.clientX, e.clientY)
  const range = pos ? null : document.caretRangeFromPoint?.(e.clientX, e.clientY)
  const node = pos?.offsetNode ?? range?.startContainer
  const offset = pos?.offset ?? range?.startOffset ?? 0
  if (!node || !rowEl.contains(node)) return 0
  const before = document.createRange()
  before.setStart(rowEl, 0)
  before.setEnd(node, offset)
  return before.toString().length
}

/** A click goes to the CLI as a click on the same screen cell when the CLI
 *  takes the mouse. Otherwise a click on an option row moves the CLI's cursor
 *  there, and any other row only gives the card the keyboard. A drag that
 *  selects text sends nothing. */
function onRowClick(i: number, e: MouseEvent): void {
  const sel = window.getSelection()
  if (sel && !sel.isCollapsed && sel.toString() !== '') return
  root.value?.focus({ preventScroll: true })
  if (!bridge) return
  const row = rows.value[i]
  const el = e.currentTarget as HTMLElement | null
  if (row && el && bridge.clickCell?.(row.screenRow, cardColumn(row, clickOffset(e, el)))) return
  const keys = cursorMoveKeys(rows.value, i)
  if (keys) bridge.typeKeys(keys)
}
</script>

<template>
  <div
    v-if="bridge && rows.length"
    ref="root"
    class="rich-screen-card"
    :class="{ asking, 'is-taken': !!command }"
    data-testid="rich-screen-card"
    tabindex="0"
    role="group"
    :aria-label="$t('pane.rich.live.keys-hint')"
    @keydown="onKeydown"
    @paste="onPaste"
    @focus="onFocus"
    @focusout="onFocusOut"
  >
    <div
      v-for="(row, i) in rows"
      :key="i"
      class="rsc-row"
      :class="{ aligned: row.aligned }"
      data-testid="rich-screen-row"
      @click="onRowClick(i, $event)"
    ><span
      v-for="(run, j) in runsOf(row)"
      :key="j"
      :style="run.style"
      :class="{ 'rsc-cursor': 'cursor' in run }"
      :data-testid="'cursor' in run ? 'rich-screen-cursor' : undefined"
    ><RichLinkText :text="run.text" /></span><template v-if="!runsOf(row).length">&#8203;</template></div>
    <div v-if="command" class="rsc-hint rsc-take-bar">
      <span class="rsc-take-hint">{{ $t('pane.rich.steps.take-over-hint') }}</span>
      <button
        v-for="k in hintKeys"
        :key="k.key"
        type="button"
        class="rsc-key"
        :data-testid="`rich-take-key-${k.key}`"
        @mousedown.prevent
        @click="sendKey(k.data)"
      ><kbd :class="{ solo: k.key === 'ctrl-c' }">{{ keyGlyph(k.key) }}</kbd><template v-if="k.key !== 'ctrl-c'">{{ $t(`pane.rich.steps.key-${k.key}`) }}</template></button>
    </div>
    <p v-else class="rsc-hint">{{ $t('pane.rich.live.keys-hint') }}</p>
  </div>
</template>

<style scoped>
.rich-screen-card {
  max-width: 880px;
  margin: 8px auto;
  padding: 12px 14px 10px;
  border: 1px solid color-mix(in srgb, var(--accent-fg) 45%, var(--border-muted));
  border-radius: var(--radius-md);
  background: var(--bg-base);
  color: var(--text-primary);
  outline: none;
}
.rich-screen-card:focus,
.rich-screen-card:focus-visible {
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-focus) 22%, transparent);
}
/* It showed up while the person was typing: a pulse asks for the keyboard. */
.rich-screen-card.asking { animation: rsc-ask 1.2s ease-in-out 2; }
@keyframes rsc-ask { 50% { box-shadow: 0 0 0 4px color-mix(in srgb, var(--accent-fg) 30%, transparent); } }
@media (prefers-reduced-motion: reduce) { .rich-screen-card.asking { animation: none; } }
.rsc-row {
  min-height: 1.6em;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
  cursor: default;
}
/* Columns and drawings line up only in a fixed-width font. */
.rsc-row.aligned {
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-size: calc(13px * var(--pane-code-scale, 1));
  white-space: pre;
  overflow-x: auto;
}
/* A running step taken over: inside the step's card, under its header. */
.rich-screen-card.is-taken {
  max-width: none;
  margin: 2px 12px 10px 22px;
  padding: 8px 10px 6px;
  border-color: var(--accent-fg);
}
.rich-screen-card.is-taken .rsc-row {
  font-family: var(--font-mono, ui-monospace, monospace);
  font-size: var(--font-xs);
  white-space: pre;
  overflow-x: auto;
}
/* The terminal's cursor, blinking as the terminal's does. */
.rsc-cursor {
  background: var(--text-primary);
  color: var(--bg-base);
  animation: rsc-blink 1s steps(1) infinite;
}
@keyframes rsc-blink { 50% { background: transparent; color: inherit; } }
@media (prefers-reduced-motion: reduce) { .rsc-cursor { animation: none; } }
.rsc-take-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.rsc-take-hint { flex: 1 1 auto; min-width: 0; }
.rsc-key {
  flex: none;
  padding: 1px 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-primary);
  font: inherit;
  white-space: nowrap;
  cursor: pointer;
}
.rsc-key:hover { background: var(--bg-hover, var(--bg-subtle)); }
.rsc-key kbd { font-family: inherit; font-weight: 600; margin-right: 4px; }
.rsc-key kbd.solo { margin-right: 0; }
.rsc-hint {
  margin: 8px 0 0;
  padding-top: 8px;
  border-top: 1px solid var(--border-muted);
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
</style>
