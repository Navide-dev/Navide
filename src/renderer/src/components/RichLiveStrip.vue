<script setup lang="ts">
// The Formatted view's live screen strip: the pane's terminal screen as it is
// drawn right now — spinner and status line, slash-command output, TUI menus
// such as /model, error screens — the part a CLI's log never carries. Read
// from xterm's own buffer on each parsed write (one read per frame), shown
// only while there is something to show, and keys typed into it go to the CLI
// exactly as typed in the terminal. On a resting idle screen it folds to its
// title bar, which opens it by hand.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { readXtermTheme } from '@navide/plugin-ui'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { trimScreenRows, type ScreenRow } from '@navide/terminal'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { liveScreenShownElsewhere, presentLiveScreen, trimScreen } from '../lib/richLiveScreen'
import { stripKeyAction } from '../lib/liveScreenKeys'
import { readMenu } from '../lib/paneAnswerKeys'
import { extractClipboardImage } from '../platform/terminal/lib/clipboardImage'
import RichLinkText from './RichLinkText.vue'

const bridge = inject(paneInputKey, null)

/** Statuses whose screen is always live: work, a question, or a dead CLI. */
const LIVE_STATUSES = new Set(['starting', 'running', 'awaiting', 'error', 'exited', 'stopped'])
/** After the CLI goes quiet, how long its screen must stay still to count as resting. */
const SETTLE_QUIET_MS = 600
/** …and the longest it may keep repainting before whatever is there counts as resting. */
const SETTLE_MAX_MS = 3000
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
/** The idle screen with nothing new on it; anything else on an idle screen is shown. */
const resting = ref<string | null>(null)
const expanded = ref(false)
/** Opened by hand from the folded bar, until dismissed. */
const opened = ref(false)

const live = computed(() => LIVE_STATUSES.has(status.value))
const visible = computed(() => {
  if (!screenText.value) return false
  if (opened.value) return true
  // The prompt card is showing this screen raw already: do not show it twice.
  if (bridge && liveScreenShownElsewhere(bridge.paneId)) return false
  if (live.value) return true
  if (menuOnScreen.value && screenText.value !== dismissedOn.value) return true
  return resting.value !== null && screenText.value !== resting.value
})
const view = computed(() => presentLiveScreen(screenText.value, agentKey.value))

let settleUntil = 0
let settleTimer: ReturnType<typeof setTimeout> | null = null

function endSettle(): void {
  settleUntil = 0
  if (settleTimer) clearTimeout(settleTimer)
  settleTimer = null
}

/** The screen is still settling after the CLI went quiet: take it as resting. */
function settle(): void {
  resting.value = screenText.value
  if (Date.now() >= settleUntil) return endSettle()
  if (settleTimer) clearTimeout(settleTimer)
  settleTimer = setTimeout(endSettle, SETTLE_QUIET_MS)
}

function startSettle(): void {
  settleUntil = Date.now() + SETTLE_MAX_MS
  settle()
}

const scroller = ref<HTMLElement | null>(null)
let pinnedToBottom = true

function onScroll(): void {
  const el = scroller.value
  if (el) pinnedToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 8
}

function read(): void {
  if (!bridge) return
  screenText.value = trimScreen(bridge.readVisibleScreen())
  menuOnScreen.value = !live.value && readMenu(bridge.readScreenTail(MENU_LINES)).options.length > 0
  if (settleUntil) settle()
  // Styled rows only while shown: a hidden strip pays for one text read.
  if (!visible.value) return
  theme.value = readXtermTheme()
  rows.value = trimScreenRows(bridge.readStyledScreen())
  void nextTick(() => {
    const el = scroller.value
    if (el && pinnedToBottom) el.scrollTop = el.scrollHeight
  })
}

let frame = 0
function schedule(): void {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; read() })
}

watch(status, (now, before) => {
  if (!LIVE_STATUSES.has(now) && LIVE_STATUSES.has(before)) {
    read()
    startSettle()
  } else if (LIVE_STATUSES.has(now)) {
    endSettle()
  }
  schedule()
})
watch(visible, (shown) => { if (shown) { pinnedToBottom = true; read() } })

let unsubscribe: (() => void) | null = null
onMounted(() => {
  unsubscribe = bridge?.onScreenChange(schedule) ?? null
  read()
  if (!live.value) startSettle()
})
onBeforeUnmount(() => {
  unsubscribe?.()
  if (frame) cancelAnimationFrame(frame)
  endSettle()
})

/** Fold what is on the idle screen now; the next change opens the strip again. */
function dismiss(): void {
  resting.value = screenText.value
  dismissedOn.value = screenText.value
  opened.value = false
  expanded.value = false
  bridge?.focusTerminal()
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
  <div
    v-if="bridge && screenText"
    class="rich-live"
    :class="{ expanded, folded: !visible }"
    data-testid="rich-live"
    :data-kind="view.kind"
    :data-open="visible"
    :data-status="status"
  >
    <div class="rich-live-bar">
      <span v-truncate class="rich-live-title" :title="$t('pane.rich.live.title')">{{ $t('pane.rich.live.title') }}</span>
      <span v-truncate class="rich-live-hint" :title="$t('pane.rich.live.keys-hint')">{{ $t('pane.rich.live.keys-hint') }}</span>
      <button
        v-if="!visible"
        type="button"
        class="rich-live-btn"
        data-testid="rich-live-open"
        :title="$t('pane.rich.live.open')"
        :aria-label="$t('pane.rich.live.open')"
        @click="opened = true"
      >▴</button>
      <button
        v-if="visible"
        type="button"
        class="rich-live-btn"
        data-testid="rich-live-expand"
        :title="expanded ? $t('pane.rich.live.collapse') : $t('pane.rich.live.expand')"
        :aria-label="expanded ? $t('pane.rich.live.collapse') : $t('pane.rich.live.expand')"
        :aria-expanded="expanded"
        @click="expanded = !expanded"
      >{{ expanded ? '▾' : '▴' }}</button>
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
      v-if="visible"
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
</template>

<style scoped>
.rich-live {
  border-top: 1px solid var(--border-muted);
}
.rich-live-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 22px;
  padding: 0 8px 0 12px;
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
