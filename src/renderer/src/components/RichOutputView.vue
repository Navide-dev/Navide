<script setup lang="ts">
// The rich output view of a CLI pane: its recent turns with each reply's
// Markdown rendered. Laid over the terminal as a sibling of .xterm-host, so
// the terminal is never resized, redrawn or cleared by switching views.
// Opening it reads the turns from before this window opened back from the
// CLI's own log; what it already holds shows at once while that runs.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { renderMarkdown, renderScreenText, isSafeLinkHref, canLoadFullReply, type RenderedMarkdown, type RichTurn } from '../lib/richTurns'
import { richTurnsKey } from '../composables/useRichTurns'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { richCopyText } from '../lib/richCopyText'
import { linkTarget } from '../lib/richLinks'
import { inputText, toolCopyText } from '../lib/richSteps'
import { interruptKeyBytes } from '../lib/richInterruptKeys'
import { addPick, NO_TURN, picksFor } from '../lib/richPicks'
import RichScreenStatus from './RichScreenStatus.vue'
import RichComposer from './RichComposer.vue'
import RichPromptCard from './RichPromptCard.vue'
import RichTurnSteps from './RichTurnSteps.vue'
import RichFullReply from './RichFullReply.vue'
import RichPromptText from './RichPromptText.vue'
import RichProgressCard from './RichProgressCard.vue'
import RichModelChip from './RichModelChip.vue'
import ComposerMeta from './ComposerMeta.vue'
import ComposerChip from './ComposerChip.vue'
import { DEFAULT_CHAT_FONT_SIZE, DEFAULT_FONT_SIZE, chatFontSize, chatFontStack, codeFontStack, paneText, terminalFontSize } from '@navide/terminal'

const props = defineProps<{
  turns: readonly RichTurn[]
  paneId?: string
  /** The turn to open at, the one the terminal was showing; null opens at the bottom. */
  anchorTurnId?: number | null
}>()
const { t, locale } = useI18n()
const store = inject(richTurnsKey, null)

// Pane text (Settings ▸ Appearance): conversation text and code text. An
// unset value adds nothing here, so the view keeps the theme's look.
const paneTextClass = computed(() => ({
  'pt-chat-size': chatFontSize.value !== DEFAULT_CHAT_FONT_SIZE,
  'pt-chat-font': !!paneText.chatFontFamily.value,
  'pt-chat-color': !!paneText.chatColor.value,
  'pt-chat-bg': !!paneText.chatBackground.value,
}))
const paneTextStyle = computed(() => ({
  '--pane-chat-scale': chatFontSize.value !== DEFAULT_CHAT_FONT_SIZE ? String(chatFontSize.value / DEFAULT_CHAT_FONT_SIZE) : undefined,
  '--pane-chat-font-family': chatFontStack(paneText.chatFontFamily.value) || undefined,
  '--pane-chat-color': paneText.chatColor.value || undefined,
  '--pane-chat-bg': paneText.chatBackground.value || undefined,
  '--pane-code-scale': terminalFontSize.value !== DEFAULT_FONT_SIZE ? String(terminalFontSize.value / DEFAULT_FONT_SIZE) : undefined,
  '--pane-code-font-family': paneText.codeFontFamily.value ? codeFontStack(paneText.codeFontFamily.value) : undefined,
  '--pane-code-color': paneText.codeColor.value || undefined,
  '--pane-code-bg': paneText.codeBackground.value || undefined,
}))

// Per turn, the reply it was last rendered from: a turn's reply is filled in
// place when its turn ends, so the cache is checked against the text itself.
// Module-wide, so switching back to this view renders nothing it has seen.
const RENDER_CACHE_MAX = 600
const cache = new Map<number, { reply: string; copy: string; out: RenderedMarkdown }>()

const rendered = computed(() => {
  const copy = t('pane.rich.copy')
  return props.turns.map((turn) => {
    if (!turn.reply) return { turn, out: null }
    let hit = cache.get(turn.id)
    if (!hit || hit.reply !== turn.reply || hit.copy !== copy) {
      hit = { reply: turn.reply, copy, out: turn.screen ? renderScreenText(turn.reply) : renderMarkdown(turn.reply, { copy }) }
      cache.set(turn.id, hit)
      while (cache.size > RENDER_CACHE_MAX) cache.delete(cache.keys().next().value as number)
    } else {
      // Most recently used last, so the oldest unseen entries go first.
      cache.delete(turn.id)
      cache.set(turn.id, hit)
    }
    return { turn, out: hit.out }
  })
})

// What the prompt card picked stays under the turn it was picked in.
const picked = (turnId: number): string[] => (props.paneId ? picksFor(props.paneId, turnId) : [])

function onPicked(label: string): void {
  if (props.paneId) addPick(props.paneId, props.turns.length ? props.turns[props.turns.length - 1].id : NO_TURN, label)
}

const history = computed(() => (props.paneId && store ? store.historyFor(props.paneId) : null))
const hasOlder = computed(() => !!props.paneId && !!store?.hasOlder(props.paneId))
const unavailable = computed(() => {
  const h = history.value
  if (h?.status !== 'error') return ''
  const code = ['no-session', 'file-missing'].includes(h.error) ? h.error : 'failed'
  return t(`pane.rich.unavailable.${code}`)
})

const scroller = ref<HTMLElement | null>(null)
let pinnedToBottom = props.anchorTurnId == null
// Held at the top until the person scrolls themselves, so turns read back
// from the log above it do not carry it away.
let anchor = props.anchorTurnId ?? null

function turnSection(id: number): HTMLElement | null {
  return scroller.value?.querySelector<HTMLElement>(`[data-turn-id="${id}"]`) ?? null
}

function releaseAnchor(): void {
  anchor = null
}

// Set while an earlier page is merged in: the distance from the bottom to
// keep, so the reply being read stays where it is as turns land above it.
let keepFromBottom: number | null = null

function onScroll(): void {
  const el = scroller.value
  if (!el) return
  if (el.scrollTop !== shownCardAt) shownCardAt = null
  pinnedToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 24
  if (el.scrollTop < 40 && hasOlder.value) void loadOlder()
}

watch(
  rendered,
  () => {
    // Back at the bottom, read before the new reply lands (this runs ahead of the
    // render): a panel card that scrolled to its top and then closed leaves the
    // view there, and the page reporting it is not counted on. Only ever set
    // here, never cleared: the layout moving the bottom away is not someone
    // scrolling up, which onScroll sees.
    const at = scroller.value
    if (at && at.clientHeight > 0 && anchor === null && keepFromBottom === null
      && at.scrollHeight - at.scrollTop - at.clientHeight < 24) pinnedToBottom = true
    void nextTick(() => {
      const el = scroller.value
      if (!el) return
      const held = anchor !== null ? turnSection(anchor) : null
      if (held) {
        el.scrollTop = held.offsetTop
      } else if (keepFromBottom !== null) {
        el.scrollTop = el.scrollHeight - keepFromBottom
        keepFromBottom = null
      } else if (pinnedToBottom) {
        el.scrollTop = el.scrollHeight
      }
    })
  },
  { immediate: true }
)

/** The panel's card comes under the latest reply and takes the keyboard: it
 *  is brought into view, from its top when it is taller than the view. Someone
 *  who scrolled up to read is left there. */
function showPanel(card: HTMLElement): void {
  const el = scroller.value
  if (!el || !pinnedToBottom) return
  el.scrollTop = Math.min(card.offsetTop - 8, el.scrollHeight - el.clientHeight)
  shownCardAt = el.scrollTop
}

// Where showPanel left the view, until the person scrolls themselves: the view
// was following when the card took it there, so it follows again once the card
// is gone, whatever came in under the card meanwhile.
let shownCardAt: number | null = null

function panelClosed(): void {
  const el = scroller.value
  if (!el || shownCardAt === null) return
  // Moved since, its scroll event not in yet: the person did, so it stays.
  const left = el.scrollTop === shownCardAt
  shownCardAt = null
  if (!left) return
  pinnedToBottom = true
  void nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight })
}

/** A cut reply's full text once read back, '' while it is not. */
function fullText(turn: RichTurn): string {
  const full = store?.fullReplyFor(turn.id)
  return full?.status === 'ready' ? full.text : ''
}

function fullState(turn: RichTurn): string {
  return store?.fullReplyFor(turn.id)?.status ?? ''
}

function showFull(turn: RichTurn): void {
  if (props.paneId) void store?.loadFull(props.paneId, turn)
}

// A cut reply loads whole by itself, in segments. Once per turn: only the
// last few full replies are kept, and one let go shows its button instead
// of reloading behind the person's back.
const autoLoaded = new Set<number>()
watch(
  () => props.turns,
  (turns) => {
    for (const turn of turns) {
      if (autoLoaded.has(turn.id) || !canLoadFullReply(turn)) continue
      autoLoaded.add(turn.id)
      showFull(turn)
    }
  },
  { immediate: true }
)

// A turn the last quit cut off, on a pane a restore resumed: the latest turn
// that started before the resume (the latest one, when turns carry no start).
const relaunch = computed(() => input?.relaunchInterrupted?.value ?? null)
const relaunchTurnId = computed<number | null>(() => {
  const mark = relaunch.value
  if (!mark) return null
  for (let i = props.turns.length - 1; i >= 0; i--) {
    const started = Date.parse(props.turns[i].startedAt ?? '')
    if (Number.isNaN(started) || started <= mark.resumedAt) return props.turns[i].id
  }
  return null
})
// The date too when the resume was not today.
const relaunchTime = computed(() => {
  if (!relaunch.value) return ''
  const at = new Date(relaunch.value.resumedAt)
  const today = at.toDateString() === new Date().toDateString()
  return at.toLocaleString(locale.value, today
    ? { hour: '2-digit', minute: '2-digit' }
    : { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
})

function reload(): void {
  if (props.paneId) void store?.load(props.paneId)
}

async function loadOlder(): Promise<void> {
  const el = scroller.value
  if (!props.paneId || !store || history.value?.busy) return
  const before = props.turns
  if (el) keepFromBottom = el.scrollHeight - el.scrollTop
  await store.loadOlder(props.paneId)
  // Nothing landed, so no render will consume it: scroll as usual again.
  if (props.turns === before) keepFromBottom = null
}

onMounted(reload)

defineExpose({
  /** Read the log again: the pane header's "⋯" offers it where ↻ is folded. */
  reload,
  /** The turn at the top of the view, or null when it is at the bottom. */
  topTurnId(): number | null {
    const el = scroller.value
    if (!el || pinnedToBottom) return null
    const top = el.scrollTop
    let id: number | null = null
    for (const sec of el.querySelectorAll<HTMLElement>('[data-turn-id]')) {
      if (sec.offsetTop + sec.offsetHeight > top) return Number(sec.dataset.turnId)
      id = Number(sec.dataset.turnId)
    }
    return id
  },
})

/** The selection as the terminal would copy it: list markers, numbers and
 *  code as written, and a reply selected whole as its original Markdown. */
function selectedText(): string {
  const sel = window.getSelection()
  const el = scroller.value
  if (!sel || !sel.rangeCount || !el) return ''
  const range = sel.getRangeAt(0)
  if (!el.contains(range.commonAncestorContainer)) return sel.toString()
  return richCopyText(range, el, rawFor)
}

/** The original text of a reply, a mid-turn step, a tool card or a tool's
 *  input or output, for an element the selection covers whole. */
function rawFor(node: HTMLElement): string | null {
  const id = Number(node.closest<HTMLElement>('[data-turn-id]')?.dataset.turnId)
  const turn = props.turns.find((t) => t.id === id)
  if (!turn) return null
  const step = (at: string | undefined) => (at === undefined ? undefined : turn.steps?.[Number(at)])
  if (node.matches('.rich-reply')) {
    // Shown whole after "show full reply": a whole copy is the whole reply.
    if (node.dataset.full !== undefined) return fullText(turn) || turn.reply
    if (node.dataset.step === undefined) return turn.reply
    const s = step(node.dataset.step)
    return s?.kind === 'text' || s?.kind === 'thinking' ? s.text : null
  }
  const card = node.closest<HTMLElement>('.rich-tool')
  if (!card) return null
  const call = step(card.dataset.stepCall)
  const result = step(card.dataset.stepResult)
  const c = call?.kind === 'tool_call' ? call : undefined
  const r = result?.kind === 'tool_result' ? result : undefined
  if (node === card) return toolCopyText(c, r)
  if (node.dataset.stepRaw === 'input') return c ? inputText(c.input) : null
  if (node.dataset.stepRaw === 'output') {
    // Shown whole after "show full output": a whole copy is the whole output.
    const whole = node.dataset.full !== undefined && r ? store?.fullOutputFor(turn.id, r.id) : null
    return whole?.status === 'ready' ? whole.text : (r?.output ?? null)
  }
  return null
}

function onCopy(e: ClipboardEvent): void {
  const text = selectedText()
  if (!text || !e.clipboardData) return
  e.preventDefault()
  e.clipboardData.setData('text/plain', text)
}

/** The terminal's own menu (Copy with the selection, Paste), as on the terminal. */
function onContextMenu(): void {
  if (!input) return
  const selection = selectedText()
  // Paste lands where the terminal's would: its input line.
  input.focusTerminal()
  input.contextMenu(selection)
}

// Esc and Ctrl+C do here what they do in Terminal: the same bytes, typed.
const input = inject(paneInputKey, null)

const working = computed(() => ['running', 'starting'].includes(input?.displayStatus.value ?? ''))
/** The CLI works and no live step on the latest turn shows it: the progress
 *  card closes the transcript (a turn with no steps yet, a reply that has not
 *  begun, or a CLI whose turn text Navide cannot read). */
const progressShown = computed(() => {
  if (!working.value) return false
  const last = props.turns[props.turns.length - 1]
  if (!last || last.reply || last.id === relaunchTurnId.value) return true
  return !last.steps?.length && !last.stepsDropped
})
watch(progressShown, (on) => {
  if (on && pinnedToBottom) void nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight })
})
// The latest turn while it has no reply: its steps are the CLI's process, in a
// card under the prompt that says where the CLI is and for how long. The
// person may fold it; it opens again for the next turn.
const DEAD_STATUSES = new Set(['error', 'exited', 'stopped'])
const processTurnId = computed<number | null>(() => {
  const last = props.turns[props.turns.length - 1]
  if (!last || last.reply || last.id === relaunchTurnId.value) return null
  return last.steps?.length || last.stepsDropped ? last.id : null
})
const processFolded = ref(false)
watch(processTurnId, () => (processFolded.value = false))
const processState = computed(() => {
  const status = input?.displayStatus.value ?? ''
  if (status === 'awaiting') return 'awaiting'
  if (status === 'error') return 'error'
  if (DEAD_STATUSES.has(status)) return 'stopped'
  return working.value ? 'working' : 'idle'
})
/** When the process card first showed for a turn with no start time. */
const processSeenAt = new Map<number, number>()
const now = ref(Date.now())
let tick: ReturnType<typeof setInterval> | null = null
watch(
  () => processState.value === 'working' && processTurnId.value !== null,
  (on) => {
    if (tick) clearInterval(tick)
    tick = on ? setInterval(() => (now.value = Date.now()), 1000) : null
    now.value = Date.now()
  },
  { immediate: true }
)
onBeforeUnmount(() => { if (tick) clearInterval(tick) })
const processElapsed = computed(() => {
  const id = processTurnId.value
  if (id === null || processState.value !== 'working') return ''
  const turn = props.turns[props.turns.length - 1]
  let start = Date.parse(turn.startedAt ?? '')
  if (Number.isNaN(start)) {
    if (!processSeenAt.has(id)) processSeenAt.set(id, Date.now())
    start = processSeenAt.get(id) as number
  }
  const s = Math.max(0, Math.floor((now.value - start) / 1000))
  const mmss = `${String(Math.floor(s / 60) % 60).padStart(s >= 3600 ? 2 : 1, '0')}:${String(s % 60).padStart(2, '0')}`
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mmss}` : mmss
})
const processStatusText = computed(() => {
  const state = processState.value
  return state === 'idle' ? '' : t(`pane.rich.process.${state}`)
})

function onKeydown(e: KeyboardEvent): void {
  const bytes = interruptKeyBytes(e)
  if (!bytes || !input) return
  e.preventDefault()
  input.typeKeys(bytes)
}

// A view opened while its pane was still being restored (--resume) asked
// before the pane's session was tracked: read again once the pane is up.
watch(
  () => input?.displayStatus.value,
  () => {
    const h = history.value
    if (h?.status === 'error' && h.error === 'no-session' && !h.busy) reload()
  }
)

// The view covers the terminal, so a drop lands here: it goes in through the
// input box, as a drop on the terminal goes in at its prompt.
const composer = ref<InstanceType<typeof RichComposer> | null>(null)
const dragOver = ref(false)
function onDragOver(e: DragEvent): void {
  if (!e.dataTransfer?.types.length) return
  e.preventDefault()
  dragOver.value = true
}
function onDrop(e: DragEvent): void {
  e.preventDefault()
  dragOver.value = false
  composer.value?.drop(e)
}

/** Where the primary button went down, to tell a click from a drag. */
let pressedAt: { x: number; y: number } | null = null
const DRAG_SLOP_PX = 4

function onMouseDownCapture(e: MouseEvent): void {
  pressedAt = e.button === 0 ? { x: e.clientX, y: e.clientY } : null
}

/** A drag that selects text, not a click: the button moved, or text is selected. */
function isSelecting(e: MouseEvent): boolean {
  if (pressedAt && Math.hypot(e.clientX - pressedAt.x, e.clientY - pressedAt.y) > DRAG_SLOP_PX) return true
  const sel = window.getSelection()
  return !!sel && !sel.isCollapsed && sel.toString() !== ''
}

/** Never navigate the window or open a new one: an http(s) link opens in the
 *  browser, a file path through the terminal's own path flow (the mini-IDE,
 *  or the plan view for a plan). Caught before anything under it (a tool
 *  card's toggle) takes the click. Middle-click opens a link the same way. */
function onLinkClickCapture(e: MouseEvent): void {
  const link = linkTarget(e.target)
  if (!link || (e.type === 'auxclick' && e.button !== 1)) return
  e.preventDefault()
  e.stopPropagation()
  if (e.type === 'click' && isSelecting(e)) return
  if (link.matches('a')) {
    const href = link.getAttribute('href') ?? ''
    if (isSafeLinkHref(href)) void window.agentTeam?.openExternal?.(href)
  } else if (link.dataset.path) {
    input?.openPath(link.dataset.path)
  }
}

async function onClick(e: MouseEvent, out: RenderedMarkdown | null): Promise<void> {
  const target = e.target as HTMLElement | null
  const button = target?.closest<HTMLButtonElement>('button.rich-copy')
  if (!button || !out) return
  const code = out.codes[Number(button.dataset.code)]
  if (code === undefined) return
  try {
    await navigator.clipboard.writeText(code)
    button.textContent = t('pane.rich.copied')
    setTimeout(() => (button.textContent = t('pane.rich.copy')), 1500)
  } catch {
    /* clipboard refused: the button simply stays as it was */
  }
}
</script>

<template>
  <div
    class="rich-view"
    :class="[{ 'drag-over': dragOver }, paneTextClass]"
    :style="paneTextStyle"
    data-testid="rich-view"
    tabindex="-1"
    @keydown="onKeydown"
    @dragover="onDragOver"
    @dragenter="onDragOver"
    @dragleave="dragOver = false"
    @drop="onDrop"
    @mousedown.capture="onMouseDownCapture"
    @click.capture="onLinkClickCapture"
    @auxclick.capture="onLinkClickCapture"
  >
    <!-- A row of its own above the turns, so it never covers one. -->
    <div v-if="history" class="rich-bar">
      <button
        v-if="hasOlder"
        type="button"
        class="rich-bar-btn"
        data-testid="rich-load-older"
        :disabled="history.busy"
        @click="loadOlder"
      >{{ $t('pane.rich.load-older') }}</button>
      <button
        type="button"
        class="rich-bar-btn rich-reload"
        :class="{ spinning: history.busy }"
        data-testid="rich-reload"
        :disabled="history.busy"
        :title="$t('pane.rich.reload')"
        :aria-label="$t('pane.rich.reload')"
        @click="reload"
      >↻</button>
    </div>
    <div
      ref="scroller"
      class="rich-output"
      data-testid="rich-output"
      @scroll.passive="onScroll"
      @wheel.passive="releaseAnchor"
      @pointerdown="releaseAnchor"
      @keydown="releaseAnchor"
      @contextmenu.prevent="onContextMenu"
      @copy="onCopy"
    >
      <template v-if="rendered.length === 0 && !progressShown">
        <p v-if="history?.status === 'loading'" class="rich-empty" data-testid="rich-loading">{{ $t('pane.rich.loading') }}</p>
        <p v-else-if="unavailable" class="rich-empty" data-testid="rich-unavailable">{{ unavailable }}</p>
        <p v-else class="rich-empty" data-testid="rich-empty">{{ $t('pane.rich.empty') }}</p>
      </template>
      <template v-else>
        <p v-if="unavailable" class="rich-note" data-testid="rich-unavailable">{{ unavailable }}</p>
        <section v-for="(item, i) in rendered" :key="item.turn.id" class="rich-turn" :data-turn-id="item.turn.id">
          <div v-if="item.turn.prompt" class="rich-prompt" data-testid="rich-prompt">
            <span class="rich-prompt-who">{{ $t('pane.rich.you') }}</span>
            <RichPromptText :text="item.turn.promptFull || item.turn.prompt" />
          </div>
          <!-- Live steps grow on the latest turn until its reply lands, in the
               process card: a row to fold it, then where the CLI is. -->
          <div
            v-if="item.turn.steps?.length || item.turn.stepsDropped"
            :class="{ 'rich-process': item.turn.id === processTurnId }"
            :data-state="item.turn.id === processTurnId ? processState : undefined"
            :data-testid="item.turn.id === processTurnId ? 'rich-process' : undefined"
          >
            <button
              v-if="item.turn.id === processTurnId"
              type="button"
              class="rich-process-toggle"
              data-testid="rich-process-toggle"
              data-copy-skip
              :aria-expanded="!processFolded"
              @click="processFolded = !processFolded"
            >
              <span class="rich-process-caret" :class="{ open: !processFolded }" aria-hidden="true">›</span>
              <span class="rich-process-dot" aria-hidden="true"></span>
              <span v-truncate class="rich-process-label">{{ $t('pane.rich.process.title') }}<template v-if="processStatusText"> · {{ processStatusText }}</template><template v-if="processElapsed"> · {{ processElapsed }}</template></span>
            </button>
            <div v-show="item.turn.id !== processTurnId || !processFolded" :class="{ 'rich-process-card': item.turn.id === processTurnId }">
              <RichTurnSteps
                :steps="item.turn.steps ?? []"
                :dropped="item.turn.stepsDropped"
                :live="i === rendered.length - 1 && !item.turn.reply && item.turn.id !== relaunchTurnId"
                :cut-off="item.turn.id === relaunchTurnId"
                :turn="item.turn"
              >
                <template #text="{ out, at }">
                  <!-- v-html: same renderMarkdown output and guarantees as the reply below -->
                  <div class="rich-reply" data-testid="rich-step-text" :data-step="at" @click="onClick($event, out)" v-html="out.html"></div>
                </template>
              </RichTurnSteps>
            </div>
          </div>
          <!-- v-html: escaped by markdownToHtml, sanitized by DOMPurify (renderMarkdown fails closed) -->
          <RichFullReply
            v-if="item.turn.truncated && fullText(item.turn)"
            :text="fullText(item.turn)"
            :screen="item.turn.screen"
            @piece-click="onClick"
          />
          <div v-else-if="item.out" class="rich-reply" data-testid="rich-reply" @click="onClick($event, item.out)" v-html="item.out.html"></div>
          <p
            v-if="item.turn.truncated && !fullText(item.turn)"
            class="rich-truncated"
            data-copy-skip
            data-testid="rich-truncated"
          >
            <template v-if="paneId && canLoadFullReply(item.turn)">
              <span>{{ $t(fullState(item.turn) === 'error' ? 'pane.rich.full.failed' : 'pane.rich.full.truncated') }}</span>
              <button
                type="button"
                class="rich-full-btn"
                data-testid="rich-show-full"
                :disabled="fullState(item.turn) === 'loading'"
                @click="showFull(item.turn)"
              >{{ $t(fullState(item.turn) === 'loading' ? 'pane.rich.full.loading' : 'pane.rich.full.show') }}</button>
            </template>
            <template v-else>{{ $t('pane.rich.truncated') }}</template>
          </p>
          <p v-for="(label, j) in picked(item.turn.id)" :key="`picked-${j}`" class="rich-picked" data-testid="rich-picked" data-copy-skip>
            {{ $t('pane.rich.prompt.picked', { label }) }}
          </p>
          <div v-if="relaunch && item.turn.id === relaunchTurnId" class="rich-relaunch" data-testid="rich-relaunch" data-copy-skip>
            <span class="rich-relaunch-text">{{ $t('pane.rich.relaunch.note') }}</span>
            <span class="rich-relaunch-time">{{ $t('pane.rich.relaunch.resumed-at', { time: relaunchTime }) }}</span>
            <span v-if="relaunch.continued" class="rich-relaunch-done" data-testid="rich-relaunch-continued">{{ $t('pane.rich.relaunch.continued') }}</span>
            <button
              v-else-if="input?.continueAvailable?.value"
              type="button"
              class="rich-full-btn"
              data-testid="rich-relaunch-continue"
              @click="input?.continueResume?.()"
            >{{ $t('pane.rich.relaunch.continue') }}</button>
          </div>
        </section>
      </template>
      <p v-for="(label, j) in picked(NO_TURN)" :key="`picked-none-${j}`" class="rich-picked" data-testid="rich-picked" data-copy-skip>
        {{ $t('pane.rich.prompt.picked', { label }) }}
      </p>
      <RichScreenStatus @keyboard="showPanel" @closed="panelClosed" />
      <RichProgressCard v-if="progressShown" />
    </div>
    <!-- The pane's interactive part, under the transcript and never scrolled
         away with it. Top to bottom: the prompt the CLI is waiting on, the
         input box; under it the account, the model, the CLI, STOP and Send. What the screen holds that
         the log does not (an exit message, a panel the CLI opened) is in the
         transcript, under the latest reply. Each reaches the CLI only
         through paneInputKey. -->
    <div class="rich-dock" data-testid="rich-dock">
      <RichPromptCard @picked="onPicked" />
      <RichComposer ref="composer" />
    </div>
    <!-- Outside the dock's scroller: a tall prompt never pushes these out of view. -->
    <ComposerMeta class="rich-meta" :class="{ 'with-continue': input?.continueAvailable?.value }">
      <slot name="meta-start" />
      <RichModelChip />
      <ComposerChip
        v-if="input?.canSwitchCli?.value"
        class="rich-switch-cli"
        :label="input.cliLabel?.value || input.agentKey.value"
        :title="$t('paneCliSwitch.button-tooltip')"
        :aria-label="$t('paneCliSwitch.title', { name: input.cliLabel?.value || input.agentKey.value })"
        interactive
        data-testid="rich-switch-cli"
        @click.stop="input.switchCli?.()"
      />
      <button
        v-if="input && working"
        type="button"
        class="rich-stop"
        data-testid="rich-interrupt-stop"
        :title="$t('pane.rich.interrupt.stop-title')"
        @click="input.stop()"
      >{{ $t('pane.rich.interrupt.stop') }}</button>
      <button
        v-if="input"
        type="button"
        class="rich-send"
        data-testid="rich-send"
        :disabled="!composer?.canSend"
        :title="$t('pane.rich.input.send-title')"
        :aria-label="$t('pane.rich.input.send-title')"
        @click="composer?.sendNow()"
      ><span class="rich-send-text">{{ $t('pane.rich.input.send') }}</span><span class="rich-send-icon" aria-hidden="true">↑</span></button>
    </ComposerMeta>
  </div>
</template>

<style scoped>
.rich-view {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 2;
  display: flex;
  flex-direction: column;
  background: var(--bg-base);
  color: var(--text-primary);
  font-size: var(--font-sm);
  line-height: 1.6;
}
.rich-view.drag-over { box-shadow: inset 0 0 0 2px var(--accent-focus); }
/* Pane text (Settings ▸ Appearance). Conversation text scales the type
   tokens (semantic.css values) in the transcript and the prompt card;
   monospace text takes the code size instead (--pane-code-scale). */
.rich-view.pt-chat-size .rich-output,
.rich-view.pt-chat-size .rich-prompt-card {
  --font-3xs: calc(10px * var(--pane-chat-scale));
  --font-2xs: calc(11px * var(--pane-chat-scale));
  --font-xs: calc(12px * var(--pane-chat-scale));
  --font-sm: calc(13px * var(--pane-chat-scale));
  --font-md: calc(14px * var(--pane-chat-scale));
  --font-lg: calc(16px * var(--pane-chat-scale));
}
.rich-view.pt-chat-font .rich-output,
.rich-view.pt-chat-font .rich-prompt-card { font-family: var(--pane-chat-font-family); }
.rich-view.pt-chat-color .rich-output,
.rich-view.pt-chat-color .rich-prompt-card {
  --text-primary: var(--pane-chat-color);
  --text-bright: var(--pane-chat-color);
}
.rich-view.pt-chat-bg { --bg-base: var(--pane-chat-bg); }
.rich-output {
  position: relative;
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 16px 24px;
  font-size: var(--font-md);
  line-height: var(--lh-loose);
  user-select: text;
  scroll-padding-bottom: 24px;
  scrollbar-width: thin;
  scrollbar-color: color-mix(in srgb, var(--text-primary) 18%, transparent) transparent;
  /* The last 24px fade out, so a turn running under the dock is not cut hard. */
  -webkit-mask-image: linear-gradient(to bottom, #000 calc(100% - 24px), transparent);
  mask-image: linear-gradient(to bottom, #000 calc(100% - 24px), transparent);
}
.rich-output::-webkit-scrollbar { width: 8px; }
.rich-output::-webkit-scrollbar-track { background: transparent; }
.rich-output::-webkit-scrollbar-thumb {
  border: 2px solid var(--bg-base);
  border-radius: 8px;
  background: color-mix(in srgb, var(--text-primary) 18%, transparent);
}
.rich-dock {
  flex: none;
  display: flex;
  flex-direction: column;
  max-height: 60%;
  overflow-y: auto;
  padding: 0 24px;
}
/* With a prompt up, a short pane gives it and the input box up to 360px, over
   the transcript; the prompt scrolls and the input box stays whole. */
.rich-dock:has(> .rich-prompt-card) { max-height: max(60%, min(100% - 16px, 360px)); }
.rich-dock > .rich-composer { flex: none; }
/* The model chip and STOP sit inside the input box, at its bottom left. */
.rich-meta {
  /* The title bar's container name: the account badge shortens here as it does there. */
  container: cli-pane-header / inline-size;
  position: relative;
  z-index: 2;
  max-width: calc(880px + 48px);
  margin-top: -34px;
  padding: 0 34px 20px;
  pointer-events: none;
}
/* TerminalPane's ↻ Continue sits at the right end of this row: leave it room. */
.rich-meta.with-continue { padding-right: 134px; }
.rich-meta > :deep(*) { pointer-events: auto; }
.rich-meta :deep(.composer-chip) {
  height: 22px;
  border: 0;
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  color: var(--text-secondary);
}
.rich-meta :deep(.composer-chip)::before {
  content: '';
  flex: none;
  width: 11px;
  height: 11px;
  background: currentColor;
  -webkit-mask: var(--chip-icon) center / contain no-repeat;
  mask: var(--chip-icon) center / contain no-repeat;
  --chip-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Crect x='6' y='6' width='12' height='12' rx='2'/%3E%3Crect x='9.5' y='9.5' width='5' height='5' rx='1'/%3E%3Cpath d='M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4'/%3E%3C/svg%3E");
}
.rich-meta :deep(.composer-chip.rich-switch-cli)::before { --chip-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M4 8h13l-3-3'/%3E%3Cpath d='M20 16H7l3 3'/%3E%3C/svg%3E"); }
/* The prompt card's primary button, at STOP's size. */
.rich-send {
  flex: none;
  height: 20px;
  padding: 0 10px;
  border: 1px solid var(--accent-emphasis);
  border-radius: 999px;
  background: var(--accent-emphasis);
  color: var(--text-on-emphasis);
  font-size: var(--font-2xs);
  cursor: pointer;
}
.rich-send:hover:not(:disabled) { filter: brightness(0.97); }
.rich-send:disabled { cursor: default; opacity: 0.55; }
.rich-send-icon { display: none; }
/* A narrow pane keeps STOP and Send whole and gives up the rest in steps:
   first the model and CLI names (tooltips and menus still have them), then the
   account, which the title bar shows too, then the word on Send. */
@container cli-pane-header (max-width: 280px) {
  .rich-meta :deep(.composer-chip) { flex: none; padding: 0 3px; }
  .rich-meta :deep(.composer-chip-label),
  .rich-meta :deep(.composer-chip-caret) { display: none; }
  .rich-meta :deep(.usage-badge) { flex-shrink: 1; min-width: 0; overflow: hidden; }
}
@container cli-pane-header (max-width: 240px) {
  .rich-meta :deep(.usage-badge-name:not(.on-key)) { display: none; }
}
@container cli-pane-header (max-width: 200px) {
  .rich-meta :deep(.usage-badge) { display: none; }
}
@container cli-pane-header (max-width: 170px) {
  .rich-send-text { display: none; }
  .rich-send .rich-send-icon { display: inline; }
  .rich-send { padding: 0 6px; }
}
.rich-dock:empty { display: none; }
.rich-stop {
  flex: none;
  height: 20px;
  padding: 0 10px;
  border: 1px solid var(--border-default);
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-2xs);
  cursor: pointer;
}
.rich-stop:hover { border-color: var(--accent-focus); }
.rich-view:focus { outline: none; }
.rich-view button:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
.rich-empty,
.rich-note {
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-note { margin: 0 0 12px; }
.rich-bar {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  /* "Load earlier" sits centered at the top of the conversation, between two
     thin rules; ↻ floats over the top right corner. */
  padding: 16px 24px 0;
}
.rich-bar::before,
.rich-bar::after {
  content: '';
  flex: 1;
  height: 1px;
  background: var(--border-muted);
}
.rich-bar:has(> .rich-reload:only-child) { padding: 0; }
.rich-bar:has(> .rich-reload:only-child)::before,
.rich-bar:has(> .rich-reload:only-child)::after { display: none; }
.rich-bar-btn {
  height: 22px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  padding: 0 8px;
  cursor: pointer;
}
.rich-bar-btn:hover:not(:disabled) { border-color: var(--accent-focus); color: var(--text-primary); }
.rich-bar-btn:disabled { cursor: default; opacity: 0.7; }
.rich-bar-btn[data-testid='rich-load-older'] {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 24px;
  padding: 0 12px;
  border-radius: var(--radius-pill);
  background: var(--bg-base);
  font-size: var(--font-xs);
}
.rich-bar-btn[data-testid='rich-load-older']::before {
  content: '';
  width: 12px;
  height: 12px;
  background: currentColor;
  -webkit-mask: var(--older-icon) center / contain no-repeat;
  mask: var(--older-icon) center / contain no-repeat;
  --older-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 19V5'/%3E%3Cpath d='m5 12 7-7 7 7'/%3E%3C/svg%3E");
}
.rich-reload {
  position: absolute;
  top: 12px;
  right: 1px;
  z-index: 3;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  padding: 0;
  border-color: var(--border-muted);
  border-radius: var(--radius-sm);
  background: color-mix(in srgb, var(--bg-base) 90%, transparent);
  color: var(--text-muted);
  font-size: 0;
}
/* A clock with a back arrow: read the log again (not the rebuild arrow). */
.rich-reload::before {
  content: '';
  width: 14px;
  height: 14px;
  background: currentColor;
  -webkit-mask: var(--reload-icon) center / contain no-repeat;
  mask: var(--reload-icon) center / contain no-repeat;
  --reload-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M3 12a9 9 0 1 0 3-6.7L3 8'/%3E%3Cpath d='M3 3v5h5'/%3E%3Cpath d='M12 7v5l3 2'/%3E%3C/svg%3E");
}
.rich-reload.spinning { animation: rich-spin 0.9s linear infinite; }
@keyframes rich-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .rich-reload.spinning { animation: none; } }
.rich-picked {
  margin: 6px 0 0;
  font-size: var(--font-xs);
  color: var(--text-secondary);
  overflow-wrap: anywhere;
}
.rich-truncated {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin: 4px 0 0;
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-full-btn {
  height: 22px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-2xs);
  padding: 0 8px;
  cursor: pointer;
}
.rich-full-btn:hover:not(:disabled) { border-color: var(--accent-focus); }
.rich-full-btn:disabled { cursor: default; opacity: 0.7; }
.rich-relaunch {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 10px;
  margin: 8px 0 0;
  padding: 6px 10px;
  border: 1px solid var(--attention-muted);
  border-left: 3px solid var(--attention-fg);
  border-radius: var(--radius-sm);
  background: var(--attention-subtle);
  color: var(--text-primary);
  font-size: var(--font-xs);
  user-select: none;
}
.rich-relaunch-text { flex: 1 1 auto; min-width: 0; }
.rich-relaunch-time,
.rich-relaunch-done { color: var(--text-secondary); }
.rich-turn {
  max-width: 880px;
  margin: 0 auto 20px;
}
/* The latest turn's process: a row to fold it, the steps in a card under it. */
.rich-process {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  margin: 4px 0 12px;
}
.rich-process-toggle {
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
  cursor: pointer;
}
.rich-process-toggle:hover { color: var(--text-primary); }
.rich-process-caret { transition: transform 0.15s ease; }
.rich-process-caret.open { transform: rotate(90deg); }
.rich-process-dot {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--text-secondary);
}
.rich-process[data-state='working'] .rich-process-dot {
  background: var(--accent-fg);
  animation: rich-process-pulse 1.2s ease-in-out infinite;
}
.rich-process[data-state='awaiting'] .rich-process-dot { background: var(--accent-fg); }
@keyframes rich-process-pulse { 50% { opacity: 0.3; } }
@media (prefers-reduced-motion: reduce) { .rich-process-dot { animation: none !important; } }
.rich-process-label { min-width: 0; }
.rich-process-card {
  align-self: stretch;
  margin-top: 8px;
  padding: 8px 12px 4px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-md);
  background: var(--bg-base);
}
.rich-process[data-state='awaiting'] .rich-process-card {
  border-color: color-mix(in srgb, var(--accent-fg) 45%, var(--border-muted));
}
.rich-turn + .rich-turn {
  padding-top: 20px;
  border-top: 1px solid var(--border-muted);
}
.rich-prompt {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  margin-bottom: 8px;
  padding: 10px 14px;
  border: 1px solid color-mix(in srgb, var(--accent-fg) 15%, var(--bg-base));
  border-radius: var(--radius-tile);
  background: color-mix(in srgb, var(--accent-fg) 5%, var(--bg-base));
  color: var(--text-primary);
  white-space: pre-wrap;
  word-break: break-word;
}
/* "You" as a small round avatar in the brand gradient. */
.rich-prompt-who {
  flex: none;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  margin: -1px 10px 0 0;
  border-radius: 50%;
  background: var(--brand-gradient);
  box-shadow: 0 0 0 2px var(--bg-base), 0 0 0 3px color-mix(in srgb, var(--accent-fg) 15%, var(--bg-base));
  color: #fff;
  font-size: var(--font-2xs);
  font-weight: 600;
  line-height: 1;
}
.rich-reply { word-break: break-word; line-height: 1.7; color: var(--text-primary); }
.rich-reply > :deep(:last-child) { margin-bottom: 0; }
.rich-reply :deep(.rich-plain) { white-space: pre-wrap; }
.rich-reply :deep(.rich-screen) {
  margin: 0;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-size: calc(12px * var(--pane-code-scale, 1));
  line-height: 1.45;
}
.rich-reply :deep(h1),
.rich-reply :deep(h2),
.rich-reply :deep(h3),
.rich-reply :deep(h4) {
  margin: 16px 0 8px;
  line-height: 1.3;
  color: var(--text-bright);
}
.rich-reply :deep(h1) { font-size: 1.4em; }
.rich-reply :deep(h2) { font-size: 1.25em; border-bottom: 1px solid var(--border-muted); padding-bottom: 4px; }
.rich-reply :deep(h3) { font-size: 1.1em; }
.rich-reply :deep(p) { margin: 8px 0; }
.rich-reply :deep(ul),
.rich-reply :deep(ol) { margin: 0 0 10px; padding-left: 22px; }
.rich-reply :deep(li) { margin: 2px 0; }
.rich-reply :deep(a) { color: var(--accent-fg); text-decoration: underline; cursor: pointer; }
/* Paths and links found in text (replies, tool cards, the live strip). */
.rich-view :deep(.rich-path) { cursor: pointer; text-decoration: underline dotted transparent; }
.rich-view :deep(.rich-path:hover) { color: var(--accent-fg); text-decoration-color: currentColor; text-decoration-style: solid; }
.rich-view :deep(a.rich-link) { color: inherit; text-decoration: underline; cursor: pointer; }
.rich-view :deep(a.rich-link:hover) { color: var(--accent-fg); }
.rich-reply :deep(blockquote) {
  margin: 0 0 10px;
  padding-left: 10px;
  border-left: 3px solid var(--border-default);
  color: var(--text-secondary);
}
.rich-reply :deep(code) {
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  /* Follows the code size, not the conversation size around it. */
  font-size: calc(0.9em * var(--pane-code-scale, 1) / var(--pane-chat-scale, 1));
  padding: 1px 5px;
  border-radius: var(--radius-xs);
  background: var(--pane-code-bg, color-mix(in srgb, var(--text-primary) 6%, var(--bg-base)));
  color: var(--pane-code-color, var(--text-primary));
}
/* As wide as its content, never the whole column. */
.rich-reply :deep(table) {
  display: inline-table;
  width: auto;
  min-width: 0;
  max-width: 100%;
  margin: 12px 0;
  border: 1px solid var(--border-muted);
  border-collapse: separate;
  border-spacing: 0;
  border-radius: var(--radius-md);
  overflow: hidden;
  font-size: var(--font-sm);
}
.rich-reply :deep(th),
.rich-reply :deep(td) {
  border: 0;
  border-bottom: 1px solid var(--border-muted);
  padding: 6px 16px;
  text-align: left;
}
.rich-reply :deep(tr:last-child td) { border-bottom: 0; }
.rich-reply :deep(th) { background: var(--bg-subtle); font-weight: 600; color: var(--text-secondary); }
.rich-reply :deep(hr) { border: none; border-top: 1px solid var(--border-muted); margin: 14px 0; }
.rich-reply :deep(.rich-code) {
  margin: 0 0 12px;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--pane-code-bg, var(--bg-inset, var(--bg-subtle)));
  overflow: hidden;
}
.rich-reply :deep(.rich-code-bar) {
  display: flex;
  user-select: none;
  align-items: center;
  justify-content: space-between;
  padding: 2px 8px;
  border-bottom: 1px solid var(--border-muted);
  font-size: var(--font-2xs);
  color: var(--text-secondary);
}
.rich-reply :deep(.rich-copy) {
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-elevated);
  color: var(--text-primary);
  font-size: var(--font-2xs);
  padding: 1px 8px;
  cursor: pointer;
}
.rich-reply :deep(.rich-copy:hover) { border-color: var(--accent-focus); }
.rich-reply :deep(pre) {
  margin: 0;
  padding: 8px 10px;
  overflow-x: auto;
}
.rich-reply :deep(pre code) {
  padding: 0;
  background: none;
  font-size: calc(12px * var(--pane-code-scale, 1));
}
.rich-reply :deep(.hljs-comment),
.rich-reply :deep(.hljs-quote) { color: var(--syntax-comment); font-style: italic; }
.rich-reply :deep(.hljs-keyword),
.rich-reply :deep(.hljs-selector-tag),
.rich-reply :deep(.hljs-literal) { color: var(--syntax-keyword); }
.rich-reply :deep(.hljs-string),
.rich-reply :deep(.hljs-regexp),
.rich-reply :deep(.hljs-addition) { color: var(--syntax-string); }
.rich-reply :deep(.hljs-number) { color: var(--syntax-number); }
.rich-reply :deep(.hljs-title),
.rich-reply :deep(.hljs-title.function_),
.rich-reply :deep(.hljs-section) { color: var(--syntax-function); }
.rich-reply :deep(.hljs-type),
.rich-reply :deep(.hljs-built_in),
.rich-reply :deep(.hljs-title.class_) { color: var(--syntax-type); }
.rich-reply :deep(.hljs-variable),
.rich-reply :deep(.hljs-attr),
.rich-reply :deep(.hljs-attribute),
.rich-reply :deep(.hljs-name),
.rich-reply :deep(.hljs-tag) { color: var(--syntax-variable); }
.rich-reply :deep(.hljs-operator),
.rich-reply :deep(.hljs-meta) { color: var(--syntax-operator); }
.rich-reply :deep(.hljs-deletion) { color: var(--syntax-invalid); }
</style>
