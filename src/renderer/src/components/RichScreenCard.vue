<script setup lang="ts">
// A screen the Formatted view has no card of its own for — a panel such as
// /config, a picker no reader knows, a question with no options to read — as a
// card in the conversation's style: the CLI's text and colours with its frames
// and its own input box left out. Keys typed on the card, paste included, go
// to the CLI exactly as typed in the terminal. A click goes to the CLI as a
// click on the same screen cell when the CLI takes the mouse; otherwise a
// click on an option row moves the CLI's cursor there. Read from xterm's buffer on each parsed write (one
// read per frame).
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { cardColumn, cursorMoveKeys, screenCardRows, type CardRow } from '../lib/richLiveScreen'
import { stripKeyAction } from '../lib/liveScreenKeys'
import { extractClipboardImage } from '../platform/terminal/lib/clipboardImage'
import RichLinkText from './RichLinkText.vue'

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
  rows.value = screenCardRows(bridge.readStyledScreen())
}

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
}

let unsubscribe: (() => void) | null = null
onMounted(() => {
  unsubscribe = bridge?.onScreenChange(schedule) ?? null
  read()
  // After the input box's own focus on mount (a macrotask, after every nextTick).
  setTimeout(takeKeyboard, 0)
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
    :class="{ asking }"
    data-testid="rich-screen-card"
    tabindex="0"
    role="group"
    :aria-label="$t('pane.rich.live.keys-hint')"
    @keydown="onKeydown"
    @paste="onPaste"
    @focus="onFocus"
  >
    <div
      v-for="(row, i) in rows"
      :key="i"
      class="rsc-row"
      :class="{ aligned: row.aligned }"
      data-testid="rich-screen-row"
      @click="onRowClick(i, $event)"
    ><span v-for="(run, j) in row.runs" :key="j" :style="run.style"><RichLinkText :text="run.text" /></span><template v-if="!row.runs.length">&#8203;</template></div>
    <p class="rsc-hint">{{ $t('pane.rich.live.keys-hint') }}</p>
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
.rsc-hint {
  margin: 8px 0 0;
  padding-top: 8px;
  border-top: 1px solid var(--border-muted);
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
</style>
