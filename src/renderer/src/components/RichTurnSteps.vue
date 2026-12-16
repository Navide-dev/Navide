<script setup lang="ts">
// A turn's steps in the Formatted view — what Terminal shows between the
// prompt and the final reply: the agent's words mid-turn, each tool it called
// (name, a one-line summary, the full input on request) with its output
// (folded by default, errors marked, long output clipped), and attached
// images as the placeholders the terminal prints. A long turn renders its
// latest STEPS_WINDOW items first, and folded bodies are not rendered at all.
// Once the turn has ended its steps fold into one line that counts them, a
// failed call left out in the open; a click shows the list again.
// A shell command still running shows the latest lines it printed, read off
// the pane's screen (nothing when they cannot be told apart from the rest).
// Mid-turn words go back to the parent through the #text slot, so they share
// the reply's styles, link handling and copy buttons.
import { computed, inject, onBeforeUnmount, reactive, ref, watch, watchEffect } from 'vue'
import { useI18n } from 'vue-i18n'
import { vTruncate } from '@navide/plugin-ui/foundation'
import { renderMarkdown, type RenderedMarkdown, type RichStep, type RichTurn } from '../lib/richTurns'
import { STEPS_WINDOW, clipOutput, firstLine, groupSteps, inputText, stepsSummary, toolSummary } from '../lib/richSteps'
import RichScreenCard from './RichScreenCard.vue'
import RichLinkText from './RichLinkText.vue'
import { richTurnsKey } from '../composables/useRichTurns'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { callCommand, runningOutputLines } from '../lib/richLiveScreen'
import { usePreview } from '../preview/usePreview'

const props = defineProps<{
  steps: readonly RichStep[]
  /** Earliest steps the turn left out (RichTurn.stepsDropped). */
  dropped?: number
  /** The turn is still running: a call with no output yet is in progress. */
  live?: boolean
  /** A quit cut the turn off: folded, its last call with no output stays in
   *  view, where it stopped. */
  cutOff?: boolean
  /** The turn the steps belong to, for reading a cut output whole. */
  turn?: RichTurn
}>()
defineSlots<{ text(props: { out: RenderedMarkdown; at: number }): unknown }>()
const { t } = useI18n()

// Mid-turn words by their text, module-wide so a step seen once — in this
// turn, a re-render, or after switching views back — is never rendered again.
const MD_CACHE_MAX = 1000
const mdCache = new Map<string, RenderedMarkdown>()
function markdown(text: string): RenderedMarkdown {
  const copy = t('pane.rich.copy')
  const key = `${copy}\0${text}`
  let out = mdCache.get(key)
  if (out) {
    mdCache.delete(key)
  } else {
    out = renderMarkdown(text, { copy })
    while (mdCache.size >= MD_CACHE_MAX) mdCache.delete(mdCache.keys().next().value as string)
  }
  mdCache.set(key, out)
  return out
}

const items = computed(() => groupSteps(props.steps))
const unfolded = ref(false)
const folded = computed(() => !props.live && !unfolded.value && items.value.length > 0)
const summary = computed(() => {
  const s = stepsSummary(items.value)
  const parts = [t('pane.rich.steps.summary.total', s.total)]
  if (s.read) parts.push(t('pane.rich.steps.summary.read', s.read))
  if (s.changed) parts.push(t('pane.rich.steps.summary.changed', s.changed))
  if (s.commands) parts.push(t('pane.rich.steps.summary.commands', s.commands))
  return parts.join(' · ')
})
const showAll = ref(false)
const hidden = computed(() => (showAll.value || folded.value ? 0 : Math.max(0, items.value.length - STEPS_WINDOW)))
const shown = computed(() => {
  if (folded.value) {
    const list = items.value
    const last = list[list.length - 1]
    const stopped = props.cutOff && last?.kind === 'tool' && last.call && !last.result ? last : undefined
    return list.filter((item) => item === stopped || (item.kind === 'tool' && item.result?.is_error))
  }
  return hidden.value ? items.value.slice(hidden.value) : items.value
})

// Attached images: a thumbnail when the log named or carried the file, read
// on this machine through the backend; the label alone otherwise, as before.
const store = inject(richTurnsKey, null)
const thumbs = reactive(new Map<string, string>())
/** The screenshot a step shows: what its tool returned, else the file its
 *  call wrote (a browser step's); "" for none. */
function stepImage(item: (typeof shown.value)[number]): string {
  return item.kind === 'tool' ? item.result?.image || item.call?.image || '' : ''
}
watchEffect(() => {
  for (const item of shown.value) {
    const path = item.kind === 'image' ? item.path : stepImage(item) || undefined
    if (!path || !store || thumbs.has(path)) continue
    thumbs.set(path, '')
    void store.imageUrl(path).then((url) => thumbs.set(path, url))
  }
})

// A step's screenshot opens in the preview panel, with the turn's others to page through.
const preview = usePreview()
function shotList() {
  const shots = shown.value.filter((item) => shotSrc(item))
  const items = shots.map((item) => {
    const call = item.kind === 'tool' ? item.call : undefined
    const what = call ? firstLine(toolSummary(call.input)) : ''
    return { src: shotSrc(item), caption: [call?.name, what].filter(Boolean).join(' · ') }
  })
  return { shots, items }
}
/** A step that drives a browser: a browser tool, or a command naming one. */
function isBrowserStep(item: (typeof shown.value)[number]): boolean {
  if (item.kind !== 'tool' || !item.call) return false
  return /browser/i.test(item.call.name) || /browser/i.test(inputText(item.call.input))
}
// The browser panel this turn opened, kept in step with the turn.
let opened: object | null = null
function openShot(key: string): void {
  const { shots, items } = shotList()
  const index = shots.findIndex((item) => item.key === key)
  if (index < 0) return
  if (bridge && isBrowserStep(shots[index])) {
    const stop = bridge.stop ? () => bridge.stop() : undefined
    preview.show({ kind: 'browser', source: 'user', paneId: bridge.paneId, items, index, live: !!props.live, stop })
    opened = preview.current.value
    return
  }
  preview.show({ kind: 'image', source: 'user', title: t('pane.rich.steps.shots-title'), items, index })
}
// The turn's last browser step with a picture shows as a card with a large
// thumbnail and a button to open the browser panel; earlier ones keep the
// small thumbnail in their header.
const cardKey = computed(() => {
  for (let i = shown.value.length - 1; i >= 0; i--) {
    const item = shown.value[i]
    if (isBrowserStep(item) && shotSrc(item)) return item.key
  }
  return ''
})

// The latest browser step with no screenshot of its own shows what the
// pane's browser shows now (password fields masked), captured every few
// seconds only while that step is on screen and the window is in front.
const LIVE_SHOT_MS = 2000
const liveShot = ref({ key: '', src: '' })
const liveShotKey = computed(() => {
  if (!props.live) return ''
  const last = items.value[items.value.length - 1]
  if (last?.kind !== 'tool' || !last.call || stepImage(last) || !/browser/i.test(last.call.name)) return ''
  return last.key
})
const liveShotEl = ref<HTMLElement | null>(null)
let liveSeen = false
let windowShown = true
let liveTimer = 0
let liveObserver: IntersectionObserver | null = null
const offWindow = window.agentTeam?.onWindowVisibility?.((visible: boolean) => { windowShown = visible; liveShotTick() })
async function captureLive(): Promise<void> {
  const capture = window.agentTeam?.paneBrowserShot
  if (!capture || !bridge || !liveShotKey.value || !liveSeen || !windowShown || bridge.onScreen?.() === false) return
  const key = liveShotKey.value
  const dataUrl = (await capture(bridge.paneId).catch(() => null))?.dataUrl
  if (dataUrl && key === liveShotKey.value) liveShot.value = { key, src: dataUrl }
}
let capturing = false
let disposed = false
function liveShotTick(): void {
  clearTimeout(liveTimer)
  liveTimer = 0
  if (capturing) return
  capturing = true
  void captureLive().finally(() => {
    capturing = false
    if (!disposed && liveShotKey.value && liveSeen && windowShown) liveTimer = window.setTimeout(liveShotTick, LIVE_SHOT_MS)
  })
}
watch(liveShotEl, (el) => {
  liveObserver?.disconnect()
  liveObserver = null
  liveSeen = false
  if (!el || typeof IntersectionObserver === 'undefined') return
  liveObserver = new IntersectionObserver((entries) => {
    liveSeen = entries.some((entry) => entry.isIntersecting)
    liveShotTick()
  })
  liveObserver.observe(el)
})
watch(liveShotKey, () => liveShotTick())
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(liveTimer)
  liveObserver?.disconnect()
  offWindow?.()
})
/** A step's thumbnail: its own screenshot, else the live one. */
function shotSrc(item: (typeof shown.value)[number]): string {
  return thumbs.get(stepImage(item)) || (item.key === liveShot.value.key ? liveShot.value.src : '')
}
function liveShotRef(key: string) {
  return (el: unknown) => {
    if (key === liveShotKey.value) liveShotEl.value = (el as HTMLElement | null) ?? null
  }
}

watch([() => props.live, () => shotList().items], ([live, items]) => {
  const now = preview.current.value
  if (!opened || now !== opened || now?.kind !== 'browser') return
  now.live = !!live
  now.items = items
})

// The running shell call's latest output, from the screen, while the turn runs.
const RUNNING_LINES = 5
const bridge = inject(paneInputKey, null)
const running = computed(() => {
  if (!props.live || !bridge) return null
  const last = items.value[items.value.length - 1]
  if (last?.kind !== 'tool' || !last.call || last.result) return null
  const command = callCommand(last.call.input)
  return command ? { key: last.key, command } : null
})
const runningLines = ref<string[]>([])
let frame = 0
let unsubscribe: (() => void) | null = null
function readRunning(): void {
  const now = running.value
  if (!now || !bridge) {
    runningLines.value = []
    return
  }
  const screen = bridge.readVisibleLines?.().join('\n') ?? bridge.readVisibleScreen()
  runningLines.value = runningOutputLines(screen, now.command, RUNNING_LINES)
}
function scheduleRunning(): void {
  if (!frame) frame = requestAnimationFrame(() => { frame = 0; readRunning() })
}
watch(
  () => running.value?.key ?? '',
  (key) => {
    unsubscribe?.()
    unsubscribe = key && bridge ? bridge.onScreenChange(scheduleRunning) : null
    readRunning()
  },
  { immediate: true }
)
onBeforeUnmount(() => {
  unsubscribe?.()
  if (frame) cancelAnimationFrame(frame)
})

// The running step the person took over: its keys go straight to the CLI.
const takenOver = ref('')
watch(() => running.value?.key ?? '', (key) => {
  if (takenOver.value !== key) takenOver.value = ''
})
function toggleTakeOver(key: string): void {
  takenOver.value = takenOver.value === key ? '' : key
}
/** A click in the running output takes the command over, unless it selected text. */
function takeOverByClick(key: string): void {
  const sel = window.getSelection()
  if (sel && !sel.isCollapsed && sel.toString() !== '') return
  takenOver.value = key
}

// A cut output read whole on request ("show full output"), shown in pieces
// the browser lays out only when scrolled into view, with no link scan: an
// output of megabytes never stalls the view.
const FULL_PIECE_CHARS = 50_000
function wholeOutput(id: string | undefined) {
  return props.turn && id && store ? store.fullOutputFor(props.turn.id, id) : null
}
function canLoadOutput(id: string | undefined): boolean {
  const turn = props.turn
  return !!(turn && id && store && bridge && (turn.seq !== undefined || (turn.startedAt && turn.prompt)))
}
function loadOutput(id: string | undefined): void {
  if (props.turn && id && store && bridge) void store.loadOutput(bridge.paneId, props.turn, id)
}
/** The text in pieces of about FULL_PIECE_CHARS, each cut after a line end
 *  (a line longer than that is cut where it must be). */
function pieces(text: string): string[] {
  const out: string[] = []
  let i = 0
  while (i < text.length) {
    let end = Math.min(text.length, i + FULL_PIECE_CHARS)
    if (end < text.length) {
      const nl = text.lastIndexOf('\n', end - 1)
      if (nl >= i) end = nl + 1
    }
    out.push(end < text.length || text.endsWith('\n') ? text.slice(i, end).replace(/\n$/, '') : text.slice(i, end))
    i = end
  }
  return out
}

// What the user opened, by item key: a call's input, a result, its full text.
const openInput = reactive(new Set<string>())
const openOutput = reactive(new Set<string>())
const fullOutput = reactive(new Set<string>())
// The tool card's icon, by the tool's name: read, edit, search, run, other.
const TOOL_ICONS: Record<string, string> = {
  Read: 'read',
  Edit: 'edit',
  Write: 'edit',
  MultiEdit: 'edit',
  Grep: 'search',
  Glob: 'search',
  Bash: 'exec',
}
function toolIcon(name: string | undefined): string {
  return (name && TOOL_ICONS[name]) || 'other'
}
function toggle(set: Set<string>, key: string): void {
  if (set.has(key)) set.delete(key)
  else set.add(key)
}
</script>

<template>
  <div class="rich-steps" data-testid="rich-steps">
    <button
      v-if="!live && items.length"
      type="button"
      class="rich-steps-summary"
      data-testid="rich-steps-summary"
      data-copy-skip
      :aria-expanded="!folded"
      @click="unfolded = !unfolded"
    >
      <span class="rich-tool-caret" :class="{ open: !folded }" aria-hidden="true">›</span>
      <span v-truncate class="rich-steps-summary-text">{{ summary }}</span>
    </button>
    <p v-if="dropped && !folded" class="rich-steps-note" data-testid="rich-steps-dropped" data-copy-skip>{{ t('pane.rich.steps.dropped') }}</p>
    <button
      v-if="hidden"
      type="button"
      class="rich-steps-more"
      data-testid="rich-steps-earlier"
      @click="showAll = true"
    >{{ t('pane.rich.steps.show-earlier', { count: hidden }) }}</button>
    <template v-for="item in shown" :key="item.key">
      <div v-if="item.kind === 'text'" class="rich-step rich-step-words">
        <slot name="text" :out="markdown(item.step.text)" :at="item.at" />
        <p v-if="item.step.truncated" class="rich-step-cut" data-copy-skip>{{ t('pane.rich.steps.cut') }}</p>
      </div>
      <!-- What the agent was thinking: one line, the whole on a click. -->
      <div v-else-if="item.kind === 'thinking'" class="rich-step rich-thinking" data-testid="rich-step-thinking">
        <span v-if="item.step.redacted" class="rich-thinking-head is-redacted">
          <span class="rich-thinking-label">{{ t('pane.rich.steps.thinking') }}</span>
          <span v-truncate class="rich-tool-summary">{{ t('pane.rich.steps.thinking-redacted') }}</span>
        </span>
        <template v-else>
          <button
            type="button"
            class="rich-thinking-head"
            data-testid="rich-step-thinking-toggle"
            :aria-expanded="openInput.has(item.key)"
            @click="toggle(openInput, item.key)"
          >
            <span class="rich-tool-caret" :class="{ open: openInput.has(item.key) }" aria-hidden="true">›</span>
            <span class="rich-thinking-label">{{ t('pane.rich.steps.thinking') }}</span>
            <span v-if="!openInput.has(item.key)" v-truncate class="rich-tool-summary">{{ firstLine(item.step.text).replace(/\*\*/g, '') }}</span>
          </button>
          <div v-if="openInput.has(item.key)" class="rich-thinking-body">
            <slot name="text" :out="markdown(item.step.text)" :at="item.at" />
            <p v-if="item.step.truncated" class="rich-step-cut" data-copy-skip>{{ t('pane.rich.steps.cut') }}</p>
          </div>
        </template>
      </div>
      <div v-else-if="item.kind === 'image'" class="rich-step rich-step-image" data-testid="rich-step-image">
        <img
          v-if="item.path && thumbs.get(item.path)"
          class="rich-step-thumb"
          :src="thumbs.get(item.path)"
          :alt="item.label"
          data-testid="rich-step-thumb"
          data-copy-skip
        />
        <span v-else class="rich-step-image-icon" aria-hidden="true" data-copy-skip>▣</span>
        <span>{{ item.label }}</span>
        <span class="rich-step-dim" data-copy-skip>{{ t('pane.rich.steps.image') }}</span>
      </div>
      <div
        v-else
        class="rich-step rich-tool"
        :class="{ 'is-error': item.result?.is_error, 'is-running': live && item.call && !item.result }"
        data-testid="rich-tool"
        :ref="liveShotRef(item.key)"
        :data-tool="toolIcon(item.call?.name)"
        :data-step-call="item.callAt"
        :data-step-result="item.resultAt"
      >
        <button
          v-if="item.call"
          type="button"
          class="rich-tool-head"
          data-testid="rich-tool-call"
          :aria-expanded="openInput.has(item.key)"
          :title="openInput.has(item.key) ? t('pane.rich.steps.hide-input') : t('pane.rich.steps.show-input')"
          @click="toggle(openInput, item.key)"
        >
          <span class="rich-tool-caret" :class="{ open: openInput.has(item.key) }" aria-hidden="true">›</span>
          <span class="rich-tool-name">{{ item.call.name || t('pane.rich.steps.tool') }}</span>
          <span v-truncate class="rich-tool-summary"><RichLinkText :text="toolSummary(item.call.input)" /></span>
          <span v-if="live && !item.result" class="rich-tool-running" data-testid="rich-tool-running">{{ t('pane.rich.steps.running') }}</span>
          <span v-if="running?.key === item.key" class="rich-tool-take-room" aria-hidden="true"></span>
          <img
            v-if="shotSrc(item) && cardKey !== item.key"
            class="rich-tool-thumb"
            :src="shotSrc(item)"
            alt=""
            data-testid="rich-tool-thumb"
            data-copy-skip
            :title="t('pane.rich.steps.shot-open')"
            @click.stop="openShot(item.key)"
          />
        </button>
        <div v-if="cardKey === item.key" class="rich-browser-card" data-testid="rich-browser-card" data-copy-skip>
          <div class="rich-browser-card-head">
            <span class="rich-browser-card-icon" aria-hidden="true">◎</span>
            <span class="rich-browser-card-text">
              <b>{{ t('pane.rich.steps.browser-card') }}</b>
              <span v-truncate>{{ live ? t('pane.rich.steps.browser-working') : t('pane.rich.steps.browser-done') }} · {{ firstLine(toolSummary(item.call?.input ?? '')) }}</span>
            </span>
          </div>
          <img class="rich-browser-card-shot" :src="shotSrc(item)" alt="" @click="openShot(item.key)" />
          <button type="button" class="rich-browser-card-open" data-testid="rich-browser-card-open" @click="openShot(item.key)">{{ t('pane.rich.steps.browser-open') }}</button>
        </div>
        <button
          v-if="running?.key === item.key"
          type="button"
          class="rich-tool-take"
          :class="{ on: takenOver === item.key }"
          data-testid="rich-tool-take"
          data-copy-skip
          :title="takenOver === item.key ? undefined : t('pane.rich.steps.take-over-title')"
          @mousedown.prevent
          @click="toggleTakeOver(item.key)"
        >{{ takenOver === item.key ? t('pane.rich.steps.give-back') : t('pane.rich.steps.take-over') }}</button>
        <RichScreenCard
          v-if="running?.key === item.key && takenOver === item.key"
          :command="running.command"
          data-copy-skip
          @release="takenOver = ''"
        />
        <div
          v-else-if="live && !item.result && running?.key === item.key && runningLines.length"
          class="rich-tool-live"
          data-testid="rich-tool-live"
          data-copy-skip
          :title="t('pane.rich.steps.take-over-title')"
          @click="takeOverByClick(item.key)"
        ><div v-for="(line, n) in runningLines" :key="n"><RichLinkText :text="line" /></div></div>
        <div v-if="item.call && openInput.has(item.key)" class="rich-tool-body" data-testid="rich-tool-input">
          <div class="rich-tool-label" data-copy-skip>{{ t('pane.rich.steps.input') }}</div>
          <pre class="rich-tool-pre" data-step-raw="input"><RichLinkText :text="inputText(item.call.input)" /></pre>
          <p v-if="item.call.truncated" class="rich-step-cut" data-copy-skip>{{ t('pane.rich.steps.cut') }}</p>
        </div>
        <!-- Nothing readable came back: say so, with nothing to open. -->
        <div
          v-if="item.result && !item.result.output.trim()"
          class="rich-tool-result-head is-empty"
          data-testid="rich-tool-result"
        >
          <span class="rich-tool-label">{{ item.result.is_error ? t('pane.rich.steps.error') : t('pane.rich.steps.output') }}</span>
          <span v-truncate class="rich-tool-summary">{{ t('pane.rich.steps.no-output') }}</span>
        </div>
        <template v-else-if="item.result">
          <button
            type="button"
            class="rich-tool-result-head"
            data-testid="rich-tool-result"
            :aria-expanded="openOutput.has(item.key)"
            @click="toggle(openOutput, item.key)"
          >
            <span class="rich-tool-caret" :class="{ open: openOutput.has(item.key) }" aria-hidden="true">›</span>
            <span class="rich-tool-label">{{ item.result.is_error ? t('pane.rich.steps.error') : t('pane.rich.steps.output') }}</span>
            <span v-truncate class="rich-tool-summary">{{ firstLine(item.result.output) || t('pane.rich.steps.no-output') }}</span>
          </button>
          <div v-if="openOutput.has(item.key) && wholeOutput(item.result.id)?.status === 'ready'" class="rich-tool-body" data-testid="rich-tool-output">
            <pre class="rich-tool-pre is-full" data-step-raw="output" data-full data-testid="rich-tool-output-full"><span
              v-for="(piece, n) in pieces(wholeOutput(item.result.id)!.text)" :key="n" class="rich-tool-piece">{{ piece }}</span></pre>
          </div>
          <div v-else-if="openOutput.has(item.key)" class="rich-tool-body" data-testid="rich-tool-output">
            <pre class="rich-tool-pre" data-step-raw="output"><RichLinkText :text="fullOutput.has(item.key) ? item.result.output : clipOutput(item.result.output).text" /></pre>
            <button
              v-if="clipOutput(item.result.output).clipped"
              type="button"
              class="rich-steps-more"
              data-testid="rich-tool-output-all"
              @click="toggle(fullOutput, item.key)"
            >{{ fullOutput.has(item.key) ? t('pane.rich.steps.show-less') : t('pane.rich.steps.show-all') }}</button>
            <template v-if="item.result.truncated && (fullOutput.has(item.key) || !clipOutput(item.result.output).clipped)">
              <p v-if="wholeOutput(item.result.id)?.status === 'loading'" class="rich-step-cut" role="status" data-copy-skip>{{ t('pane.rich.steps.full-output-loading') }}</p>
              <button
                v-else-if="canLoadOutput(item.result.id)"
                type="button"
                class="rich-steps-more"
                data-testid="rich-tool-output-whole"
                @click="loadOutput(item.result.id)"
              >{{ wholeOutput(item.result.id)?.status === 'error' ? t('pane.rich.steps.full-output-failed') : t('pane.rich.steps.full-output') }}</button>
              <p v-else class="rich-step-cut" data-copy-skip>{{ t('pane.rich.steps.cut') }}</p>
            </template>
          </div>
        </template>
      </div>
    </template>
  </div>
</template>

<style scoped>
.rich-steps {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 10px;
}
/* The view's own words: never part of a selection (richCopyText skips them too). */
.rich-steps [data-copy-skip] { user-select: none; }
.rich-steps-note,
.rich-step-cut {
  margin: 0;
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-steps-note {
  padding: 4px 10px;
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-sm);
}
.rich-steps-more {
  align-self: flex-start;
  height: 22px;
  margin-top: 4px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: var(--font-2xs);
  padding: 0 8px;
  cursor: pointer;
}
.rich-steps-summary {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  align-self: flex-start;
  max-width: 100%;
  margin: 12px 0 4px;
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
.rich-steps-summary:hover { background: var(--bg-muted); color: var(--text-primary); }
.rich-steps-summary:focus-visible { outline: var(--focus-ring-brand); outline-offset: 2px; }
.rich-steps-summary-text {
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.rich-steps-more:hover { border-color: var(--accent-focus); color: var(--text-primary); }
.rich-step-words {
  margin: 8px 0;
  color: var(--text-secondary);
  font-size: var(--font-md);
}
.rich-step-image {
  display: inline-flex;
  align-self: flex-start;
  align-items: center;
  gap: 6px;
  padding: 2px 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-subtle);
  font-size: var(--font-xs);
}
.rich-step-image-icon { color: var(--accent-fg); }
.rich-step-thumb {
  display: block;
  max-width: 160px;
  max-height: 96px;
  border-radius: var(--radius-xs);
  object-fit: contain;
}
.rich-step-dim { color: var(--text-secondary); }
.rich-tool {
  position: relative;
  margin: 8px 0;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-md);
  background: var(--bg-base);
  overflow: hidden;
}
/* The state bar: a straight 3px strip the rounded corners clip, rather than a
   left border that bends around them. */
.rich-tool::before {
  content: '';
  position: absolute;
  top: 0;
  bottom: 0;
  left: 0;
  z-index: 1;
  width: 3px;
  background: var(--border-default);
  pointer-events: none;
}
.rich-tool.is-running::before { background: var(--accent-fg); }
.rich-tool.is-error::before { background: var(--danger-fg); }
.rich-tool.is-running {
  background-image: linear-gradient(90deg, transparent 0%, color-mix(in srgb, var(--accent-fg) 6%, transparent) 50%, transparent 100%);
  background-size: 200% 100%;
  animation: rich-tool-sweep 1.8s linear infinite;
}
@keyframes rich-tool-sweep { from { background-position: 100% 0; } to { background-position: -100% 0; } }
@media (prefers-reduced-motion: reduce) { .rich-tool.is-running { animation: none; } }
.rich-tool.is-error .rich-tool-result-head {
  background: color-mix(in srgb, var(--danger-fg) 6%, transparent);
}
.rich-tool-head,
.rich-tool-result-head {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  min-width: 0;
  padding: 6px 12px;
  border: none;
  background: none;
  color: var(--text-primary);
  font: inherit;
  font-size: calc(12.5px * var(--pane-chat-scale, 1));
  line-height: 1.5;
  text-align: left;
  cursor: pointer;
}
.rich-tool-result-head {
  padding: 5px 12px;
  border-top: 1px solid var(--border-muted);
  background: var(--bg-subtle);
  color: var(--text-secondary);
  font-size: var(--font-xs);
}
.rich-tool-head:hover,
.rich-tool-result-head:hover { background: var(--bg-subtle); }
.rich-tool-result-head.is-empty { cursor: default; }
.rich-tool-head:focus-visible,
.rich-tool-result-head:focus-visible { outline: var(--focus-ring-brand); outline-offset: -2px; }
.rich-tool-caret {
  flex: none;
  display: inline-block;
  width: 8px;
  color: var(--text-secondary);
  transition: transform 0.12s;
}
.rich-tool-caret.open { transform: rotate(90deg); }
@media (prefers-reduced-motion: reduce) { .rich-tool-caret { transition: none; } }
.rich-tool-name {
  flex: none;
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-weight: 600;
  color: var(--text-primary);
}
/* One 14px line icon per kind of tool; blue while the call runs. */
.rich-tool-name::before {
  content: '';
  display: inline-block;
  width: 14px;
  height: 14px;
  margin-right: 6px;
  vertical-align: -2px;
  background: var(--text-muted);
  -webkit-mask: var(--tool-icon) center / 14px 14px no-repeat;
  mask: var(--tool-icon) center / 14px 14px no-repeat;
}
.rich-tool.is-running .rich-tool-name::before { background: var(--accent-fg); }
.rich-tool { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='12' cy='12' r='3'/%3E%3Ccircle cx='12' cy='12' r='9'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='read'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z'/%3E%3Cpath d='M14 3v5h5M9 13h6M9 17h6'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='edit'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='M12 20h9'/%3E%3Cpath d='M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='search'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Ccircle cx='11' cy='11' r='7'/%3E%3Cpath d='m20 20-3.5-3.5'/%3E%3C/svg%3E"); }
.rich-tool[data-tool='exec'] { --tool-icon: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m5 8 4 4-4 4M12 16h7'/%3E%3Crect x='2' y='3' width='20' height='18' rx='3'/%3E%3C/svg%3E"); }
.rich-tool-summary {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  color: var(--text-secondary);
}
.rich-tool-label {
  flex: none;
  font-size: var(--font-2xs);
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}
.rich-tool.is-error .rich-tool-result-head .rich-tool-label,
.rich-tool.is-error .rich-tool-result-head .rich-tool-summary { color: var(--danger-fg); }
.rich-tool-live {
  cursor: text;
  margin: 2px 0 4px 22px;
  padding: 6px 10px;
  border-left: 2px solid color-mix(in srgb, var(--accent-fg) 40%, var(--border-muted));
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-size: calc(12px * var(--pane-code-scale, 1));
  line-height: 1.5;
  color: var(--text-secondary);
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  user-select: text;
}
/* A step's screenshot, 96×60 at the right end of its header; a click opens it
   in the preview panel. */
.rich-tool-thumb {
  flex: none;
  align-self: center;
  width: 96px;
  height: 60px;
  object-fit: cover;
  object-position: top left;
  border: 1px solid var(--border-muted);
  border-radius: var(--radius-sm);
  background: var(--bg-subtle);
  cursor: zoom-in;
}
.rich-tool-thumb:hover { border-color: var(--accent-fg); }
.rich-browser-card {
  box-sizing: border-box;
  width: 300px;
  max-width: calc(100% - 24px);
  margin: 2px 12px 10px;
  padding: 12px;
  border: 1px solid var(--border-default);
  border-radius: 12px;
  background: var(--bg-subtle);
}
.rich-browser-card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
.rich-browser-card-icon {
  flex: none;
  display: grid;
  place-items: center;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--accent-fg) 12%, transparent);
  color: var(--accent-fg);
}
.rich-browser-card-text { display: flex; flex-direction: column; min-width: 0; }
.rich-browser-card-text b { font-size: var(--font-sm, 13px); color: var(--text-bright); }
.rich-browser-card-text span { font-size: var(--font-xs); color: var(--text-secondary); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.rich-browser-card-shot {
  display: block;
  width: 100%;
  aspect-ratio: 16 / 10;
  object-fit: cover;
  object-position: top left;
  border: 1px solid var(--border-muted);
  border-radius: 8px;
  background: var(--bg-base);
  cursor: zoom-in;
}
.rich-browser-card-open {
  width: 100%;
  height: 32px;
  margin-top: 10px;
  border: 1px solid var(--border-default);
  border-radius: 16px;
  background: var(--bg-base);
  color: var(--text-primary);
  font-size: var(--font-xs);
  cursor: pointer;
}
.rich-browser-card-open:hover { border-color: var(--accent-fg); }
/* Take over / give back, at the right end of the running step's header. */
.rich-tool-take-room { flex: none; width: 44px; }
.rich-tool-take {
  position: absolute;
  top: 5px;
  right: 10px;
  padding: 0 10px;
  border: 1px solid var(--accent-fg);
  border-radius: 999px;
  background: var(--bg-base);
  color: var(--accent-fg);
  font: inherit;
  font-size: var(--font-2xs);
  line-height: 1.7;
  cursor: pointer;
}
.rich-tool-take:hover { background: color-mix(in srgb, var(--accent-fg) 10%, var(--bg-base)); }
.rich-tool-take.on { background: var(--accent-fg); color: var(--bg-base); }
.rich-tool-running {
  flex: none;
  font-size: var(--font-2xs);
  color: var(--accent-fg);
  animation: rich-tool-pulse 1.2s ease-in-out infinite;
}
@keyframes rich-tool-pulse { 50% { opacity: 0.45; } }
@media (prefers-reduced-motion: reduce) { .rich-tool-running { animation: none; } }
.rich-tool-body {
  padding: 4px 10px 8px;
  border-top: 1px solid var(--border-muted);
}
/* Thinking: quieter than the agent's words. */
.rich-thinking-head {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
  min-width: 0;
  padding: 2px 0;
  border: 0;
  background: none;
  color: var(--text-secondary);
  font: inherit;
  font-size: var(--font-xs);
  text-align: left;
  cursor: pointer;
}
.rich-thinking-head.is-redacted { cursor: default; }
.rich-thinking-label { flex: none; font-style: italic; }
.rich-thinking-body {
  margin: 2px 0 4px 14px;
  padding-left: 10px;
  border-left: 2px solid var(--border-muted);
  color: var(--text-secondary);
}

/* A whole output: pieces laid out only when in view. */
.rich-tool-piece {
  display: block;
  content-visibility: auto;
  contain-intrinsic-size: auto 600px;
}
.rich-tool-pre {
  margin: 4px 0 0;
  max-height: 480px;
  overflow: auto;
  padding: 6px 8px;
  border-radius: var(--radius-xs);
  background: var(--pane-code-bg, var(--bg-inset, var(--bg-base)));
  color: var(--pane-code-color, currentColor);
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-size: calc(12px * var(--pane-code-scale, 1));
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
