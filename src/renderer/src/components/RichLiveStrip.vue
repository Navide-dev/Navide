<script setup lang="ts">
// The Formatted view's live screen: the pane's terminal screen as it is drawn
// right now, the part a CLI's log never carries. It sits in the transcript,
// under the latest reply, as a folded "Live screen" row; it opens by itself
// while the CLI needs the person — a TUI menu such as /model, an error or exit
// screen — and the person can open or fold it at any time. Read from xterm's own buffer on each parsed write (one read per
// frame), and keys typed into it go to the CLI exactly as typed in the
// terminal. While the CLI works, the transcript's progress card shows its
// latest lines instead (RichProgressCard).
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { readXtermTheme } from '@navide/plugin-ui'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { trimScreenRows, type ScreenRow } from '@navide/terminal'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { inputBoxRows, liveScreenShownElsewhere, presentLiveScreen, trimScreen } from '../lib/richLiveScreen'
import { stripKeyAction } from '../lib/liveScreenKeys'
import { readMenu } from '../lib/paneAnswerKeys'
import { extractClipboardImage } from '../platform/terminal/lib/clipboardImage'
import RichLinkText from './RichLinkText.vue'

const bridge = inject(paneInputKey, null)

/** Statuses whose screen needs the person: a dead CLI. A question is the
 *  prompt card's, as options or as the screen's own text. */
const ACTION_STATUSES = new Set(['error', 'exited', 'stopped'])
const COMPACT_ROWS = 10
/** The prompt card's window for reading a menu (RichPromptCard SCREEN_LINES). */
const MENU_LINES = 25
const LINE_HEIGHT = 1.2

const status = computed(() => bridge?.displayStatus.value ?? '')
const agentKey = computed(() => bridge?.agentKey.value ?? '')
const fontSize = computed(() => bridge?.fontSize.value ?? 13)

const screenText = ref('')
/** A menu (/model, a picker) is on the idle screen: open even if it was there at rest. */
const menuOnScreen = ref(false)
/** The screen the person folded the strip on: a menu on it stays folded. */
const dismissedOn = ref<string | null>(null)
const rows = shallowRef<ScreenRow[]>([])
const theme = shallowRef(readXtermTheme())
const expanded = ref(false)
/** The screen the person folded a dead CLI's screen on: it stays folded until it changes. */
const foldedOn = ref<string | null>(null)
/** The person opened the folded row; it stays open until they fold it. */
const opened = ref(false)

const live = computed(() => ACTION_STATUSES.has(status.value))
/** There is a screen to show, and the prompt card is not showing it raw already. */
const available = computed(() => {
  if (!screenText.value) return false
  return !(bridge && liveScreenShownElsewhere(bridge.paneId))
})
/** The CLI needs the person: the screen opens by itself. */
const visible = computed(() => {
  if (!available.value) return false
  if (live.value) return screenText.value !== foldedOn.value
  return menuOnScreen.value && screenText.value !== dismissedOn.value
})
const shown = computed(() => visible.value || (opened.value && available.value))
const view = computed(() => presentLiveScreen(screenText.value, agentKey.value))

const scroller = ref<HTMLElement | null>(null)
let pinnedToBottom = true

function onScroll(): void {
  const el = scroller.value
  if (el) pinnedToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 8
}

function read(): void {
  if (!bridge) return
  screenText.value = trimScreen(bridge.readVisibleScreen())
  menuOnScreen.value = status.value === 'idle'
    && readMenu(bridge.readScreenTail(MENU_LINES)).options.length > 0
  // Styled rows only while shown: a folded row pays for one text read.
  if (!shown.value) return
  theme.value = readXtermTheme()
  // The CLI's own input box is left out: the view has its own input box.
  const screen = trimScreenRows(bridge.readStyledScreen())
  const box = inputBoxRows(screen.map((row) => row.runs.map((run) => run.text).join('')))
  rows.value = box.size ? trimScreenRows(screen.filter((_, i) => !box.has(i))) : screen
  void nextTick(() => {
    const el = scroller.value
    if (el && pinnedToBottom) el.scrollTop = el.scrollHeight
  })
}

let frame = 0
function schedule(): void {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; read() })
}

watch(status, schedule)
watch(shown, (open) => { if (open) { pinnedToBottom = true; read() } })

let unsubscribe: (() => void) | null = null
onMounted(() => {
  unsubscribe = bridge?.onScreenChange(schedule) ?? null
  read()
})
onBeforeUnmount(() => {
  unsubscribe?.()
  if (frame) cancelAnimationFrame(frame)
})

/** Hide the menu on the idle screen now; the next change shows it again. */
function dismiss(): void {
  dismissedOn.value = screenText.value
  expanded.value = false
  opened.value = false
  bridge?.focusTerminal()
}

/** The folded row: open the screen, or fold it until it changes. */
function toggle(): void {
  if (!shown.value) {
    opened.value = true
    return
  }
  opened.value = false
  expanded.value = false
  if (live.value) foldedOn.value = screenText.value
  else dismissedOn.value = screenText.value
}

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

/** ⌘V (Ctrl+V off macOS) on the strip: the terminal's paste path — text as
 *  is, a screenshot written out and its path pasted (lib/clipboardImage.ts). */
function onPaste(e: ClipboardEvent): void {
  if (!bridge) return
  e.preventDefault()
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

// Rows sit on a whole-pixel grid and the screen has no vertical padding, so a
// window of COMPACT_ROWS rows scrolled to the bottom starts on a row edge: the
// top visible row is whole, as in the terminal, never cut by the bar.
const rowPx = computed(() => Math.ceil(fontSize.value * LINE_HEIGHT))
const screenStyle = computed(() => {
  const row = rowPx.value
  return {
    fontSize: `${fontSize.value}px`,
    lineHeight: `${row}px`,
    '--rich-live-row': `${row}px`,
    color: theme.value.foreground,
    background: theme.value.background,
    maxHeight: expanded.value ? 'none' : `${row * COMPACT_ROWS}px`,
  }
})
</script>

<template>
  <div v-if="bridge && available" class="rich-live-wrap" data-copy-skip>
    <button
      type="button"
      class="rich-live-toggle"
      :class="{ attention: visible }"
      data-testid="rich-live-toggle"
      :aria-expanded="shown"
      @click="toggle"
    >
      <span class="rich-live-caret" :class="{ open: shown }" aria-hidden="true">›</span>
      <span class="rich-live-dot" aria-hidden="true"></span>
      <span v-truncate class="rich-live-toggle-text">{{ $t('pane.rich.live.title') }}</span>
    </button>
    <div
      v-if="shown"
      class="rich-live"
      :class="{ expanded, attention: visible }"
      data-testid="rich-live"
      :data-kind="view.kind"
      :data-open="shown"
      :data-status="status"
    >
      <div class="rich-live-bar">
        <span v-truncate class="rich-live-title" :title="$t('pane.rich.live.title')">{{ $t('pane.rich.live.title') }}</span>
        <span v-truncate class="rich-live-hint" :title="$t('pane.rich.live.keys-hint')">{{ $t('pane.rich.live.keys-hint') }}</span>
        <button
          type="button"
          class="rich-live-btn"
          data-testid="rich-live-expand"
          :title="expanded ? $t('pane.rich.live.collapse') : $t('pane.rich.live.expand')"
          :aria-label="expanded ? $t('pane.rich.live.collapse') : $t('pane.rich.live.expand')"
          :aria-expanded="expanded"
          @click="expanded = !expanded"
        >{{ expanded ? '▴' : '▾' }}</button>
        <button
          v-if="visible && !live"
          type="button"
          class="rich-live-btn"
          data-testid="rich-live-dismiss"
          :title="$t('pane.rich.live.dismiss')"
          :aria-label="$t('pane.rich.live.dismiss')"
          @click="dismiss"
        >×</button>
      </div>
      <div
        ref="scroller"
        class="rich-live-screen"
        data-testid="rich-live-screen"
        tabindex="0"
        role="log"
        :aria-label="$t('pane.rich.live.title')"
        :style="screenStyle"
        @scroll.passive="onScroll"
        @keydown="onKeydown"
        @paste="onPaste"
      >
        <div v-for="(row, i) in rows" :key="i" v-memo="[row.sig]" class="rich-live-row"><span
          v-for="(run, j) in row.runs" :key="j" :style="run.style"><RichLinkText :text="run.text" /></span><template v-if="!row.runs.length">&#8203;</template></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* In the transcript under the latest reply: a folded row, the screen under it
   as a card when open. */
.rich-live-wrap {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  margin: 4px 0 8px;
}
.rich-live-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  max-width: 100%;
  padding: 4px 12px 4px 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-pill);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  cursor: pointer;
}
.rich-live-toggle:hover { background: var(--bg-muted); color: var(--text-primary); }
.rich-live-toggle:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
/* The CLI needs the person: the row and the card take the accent. */
.rich-live-toggle.attention {
  border-color: color-mix(in srgb, var(--accent-fg) 45%, transparent);
  background: color-mix(in srgb, var(--accent-fg) 7%, var(--bg-base));
  color: var(--text-primary);
}
.rich-live-caret {
  flex: none;
  display: inline-block;
  width: 8px;
  color: var(--text-secondary);
  transition: transform 0.12s;
}
.rich-live-caret.open { transform: rotate(90deg); }
.rich-live-dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--text-muted);
}
.rich-live-toggle.attention .rich-live-dot {
  background: var(--accent-fg);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-fg) 22%, transparent);
}
@media (prefers-reduced-motion: reduce) { .rich-live-caret { transition: none; } }
.rich-live-toggle-text { min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.rich-live {
  align-self: stretch;
  margin-top: 8px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.rich-live.attention {
  border-color: color-mix(in srgb, var(--accent-fg) 45%, transparent);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent-fg) 10%, transparent);
}
.rich-live-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 28px;
  padding: 0 8px 0 12px;
  border-bottom: 1px solid var(--border-muted);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
}
/* One line in every language: the hint gives way first, then the title. */
.rich-live-title { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.rich-live-hint { flex: 1 1 0; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; opacity: 0.8; }
.rich-live-btn {
  flex: none;
  width: 20px;
  height: 18px;
  padding: 0;
  border: 1px solid transparent;
  border-radius: var(--radius-xs);
  background: none;
  color: inherit;
  font-size: var(--font-xs);
  line-height: 1;
  cursor: pointer;
}
.rich-live-btn:hover { border-color: var(--border-default); color: var(--text-primary); }
.rich-live-screen {
  overflow: auto;
  /* No vertical padding: it would shift the row grid off the window's edge. */
  padding: 0 12px;
  scroll-snap-type: y proximity;
  font-family: Menlo, Monaco, "Courier New", monospace;
  white-space: pre;
  user-select: text;
  outline: none;
}
/* A horizontal scrollbar would take height from the window and cut a row;
   a screen wider than the strip still scrolls sideways by trackpad. */
.rich-live-screen::-webkit-scrollbar:horizontal { height: 0; }
.rich-live-screen:focus-visible { box-shadow: inset 0 0 0 1px var(--accent-focus); }
.rich-live-row { height: var(--rich-live-row); scroll-snap-align: start; }
</style>
