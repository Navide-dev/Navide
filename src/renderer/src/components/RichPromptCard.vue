<script setup lang="ts">
// The prompt the CLI is waiting on (permission, option menu, yes/no), as a
// card in the Formatted view's dock. It reads the menu the way the chat relay
// and cli_answer_prompt do (lib/paneAnswerKeys) and answers only with the keys
// a person would press in Terminal, through the pane's own input
// (paneInputKey). The person at the computer may pick any option, permanent
// allows included, exactly as at the terminal. A menu on the idle screen (the
// picker a slash command such as /model opens) gets the same card. A prompt it
// cannot read shows as the screen card (RichScreenCard), keys going to the CLI.
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { awaitingPromptText, moves, readMenu, stillOnMenu, typedText, withoutInvisible, writeAnswerSteps } from '../lib/paneAnswerKeys'
import { readStartupPrompt } from '../lib/startupPrompts'
import { EMPTY_INPUT_ROW, unframeScreen } from '../lib/richLiveScreen'
import RichScreenCard from './RichScreenCard.vue'

// The awaiting-prompt watcher's window and step gap (App.vue).
const SCREEN_LINES = 25
const STEP_GAP_MS = 60
const POLL_MS = 250

const ESC = '\x1b'
const DOWN = '\x1b[B'
const UP = '\x1b[A'
// What each key sends when typed in the terminal.
const KEYS: Record<string, string> = {
  ArrowUp: UP,
  ArrowDown: DOWN,
  ArrowRight: '\x1b[C',
  ArrowLeft: '\x1b[D',
  Enter: '\r',
  Escape: ESC,
  Tab: '\t',
  Backspace: '\x7f',
}

const bridge = inject(paneInputKey, null)
const { t } = useI18n()
// What an answer picked, once its keys went in: the view keeps it in the turn
// after the card goes away.
const emit = defineEmits<{ picked: [label: string] }>()
const screen = ref('')
const root = ref<HTMLElement | null>(null)
const textInput = ref<HTMLInputElement | null>(null)
const text = ref('')
const editing = ref(-1)

// The text row sits in the v-for, so its ref is set by function, not as an array.
function setTextInput(el: unknown): void {
  textInput.value = (el as HTMLInputElement | null) ?? null
}

const awaiting = computed(() => bridge?.displayStatus.value === 'awaiting')
const idle = computed(() => bridge?.displayStatus.value === 'idle')

// The screen's tail without the frame the CLI draws around its prompt, so a
// boxed menu reads as the options it is.
const readTail = (): string => (bridge ? unframeScreen(bridge.readScreenTail(SCREEN_LINES)) : '')

function read(): void {
  if (!bridge || !(awaiting.value || idle.value)) {
    screen.value = ''
    return
  }
  let now = readTail()
  // Idle, only a menu is a prompt: the rest of the screen is the CLI at rest.
  if (!awaiting.value && !readMenu(now).options.length) now = ''
  if (now !== screen.value) screen.value = now
}

let timer: ReturnType<typeof setInterval> | null = null
let unsubscribe: (() => void) | null = null
watch(
  () => (awaiting.value ? 'awaiting' : idle.value ? 'idle' : ''),
  (mode) => {
    if (timer) clearInterval(timer)
    timer = mode === 'awaiting' ? setInterval(read, POLL_MS) : null
    // Idle, the screen is read as it is painted rather than polled.
    unsubscribe?.()
    unsubscribe = mode === 'idle' && bridge ? bridge.onScreenChange(read) : null
    read()
  },
  { immediate: true }
)
onBeforeUnmount(() => {
  if (timer) clearInterval(timer)
  unsubscribe?.()
})

/** The idle menu the card shows is still up: the same options, still idle. */
function sameIdleMenu(before: string, displayStatus: string | undefined, now: string): boolean {
  if (displayStatus !== 'idle') return false
  const labels = (text: string) => readMenu(text).options.map((o) => o.label).join('\n')
  const was = labels(before)
  return !!was && was === labels(now)
}

type Row = { label: string; box: boolean; checked: boolean; freeText: boolean }
type Prompt =
  | { kind: 'menu'; heading: string; rows: Row[]; cursor: number; numbered: boolean; multi: boolean }
  | { kind: 'yes-no'; text: string; yes: string; no: string }
  | { kind: 'raw'; text: string }

const prompt = computed<Prompt | null>(() => {
  if (!bridge || !screen.value.trim()) return null
  const agent = bridge.agentKey.value
  // The CLI's own empty input line is not part of the prompt.
  const tail = withoutInvisible(awaitingPromptText(screen.value))
    .split('\n')
    .filter((l) => !EMPTY_INPUT_ROW.test(l))
    .join('\n')
  const menu = readMenu(screen.value)
  if (!awaiting.value && !menu.options.length) return null
  if (menu.options.length) {
    return {
      kind: 'menu',
      heading: withoutInvisible(menu.heading),
      rows: menu.options.map((o) => ({ ...o, label: withoutInvisible(o.label) })),
      cursor: menu.cursor,
      numbered: true,
      multi: menu.options.some((o) => o.box),
    }
  }
  const startup = readStartupPrompt(agent, screen.value)
  if (startup?.options.length) {
    return {
      kind: 'menu',
      heading: withoutInvisible(startup.prompt),
      rows: startup.options.map((label) => ({ label: withoutInvisible(label), box: false, checked: false, freeText: false })),
      cursor: startup.options.indexOf(startup.cursorOn),
      numbered: false,
      multi: false,
    }
  }
  // aider's "(Y)es/(N)o … [Yes]:" line takes y/n + Enter; grok's prompt the
  // hotkey alone (lib/paneAnswerKeys).
  if (agent === 'aider') return { kind: 'yes-no', text: tail, yes: 'y\r', no: 'n\r' }
  if (agent === 'grok') return { kind: 'yes-no', text: tail, yes: 'y', no: 'n' }
  return { kind: 'raw', text: tail }
})

// A new prompt takes the keyboard, as the terminal's menu had it — but only
// from this pane (its input box, its terminal, its header) or from nowhere,
// never from another pane or another part of the window. It goes after the
// input box's own focus on mount (a macrotask, after every nextTick), so the
// card wins while a prompt is up. When the prompt ends with the keyboard on
// the card, the keyboard goes back to this pane's input box.
const COMPOSER_INPUT = '[data-testid="rich-composer-input"]'
const identity = computed(() => (prompt.value?.kind === 'menu' ? prompt.value.heading + '\n' + prompt.value.rows.map((r) => r.label).join('\n') : prompt.value?.kind ?? ''))

function paneEl(): HTMLElement | null {
  return (root.value?.closest('.rich-view')?.parentElement as HTMLElement | null | undefined) ?? null
}

function takeKeyboard(): void {
  const el = root.value
  const pane = paneEl()
  const active = document.activeElement as HTMLElement | null
  if (!el || !pane) return
  if (!active || active === document.body || pane.contains(active)) el.focus({ preventScroll: true })
}

watch(
  identity,
  (now, was) => {
    if (now === was) return
    if (!now) {
      // Before the card leaves the DOM: did it hold the keyboard?
      const el = root.value
      const pane = paneEl()
      if (el && pane && el.contains(document.activeElement)) {
        void nextTick(() => (pane.querySelector(COMPOSER_INPUT) as HTMLElement | null)?.focus({ preventScroll: true }))
      }
      return
    }
    editing.value = -1
    text.value = ''
    setTimeout(takeKeyboard, 0)
  },
  { immediate: true }
)

function type(data: string): void {
  bridge?.answerKeys(data)
  setTimeout(read, STEP_GAP_MS)
}

/** A button answers the prompt the card shows, never one that replaced it
 *  since the card last read the screen: then nothing is sent and the card
 *  redraws. Keys typed on the card pass through as in Terminal, unchecked. */
function sameAsShown(): boolean {
  if (!bridge) return false
  const now = readTail()
  const shown = screen.value
  const same =
    !awaiting.value
      ? sameIdleMenu(shown, bridge.displayStatus.value, now)
      : prompt.value?.kind === 'menu'
      ? stillOnMenu(shown, bridge.displayStatus.value, now)
      : bridge.displayStatus.value === 'awaiting' && awaitingPromptText(now) === awaitingPromptText(shown)
  if (!same) read()
  return same
}

function answer(data: string, label: string): void {
  if (!sameAsShown()) return
  type(data)
  emit('picked', label)
}

/** Keys one at a time, each after the first only while the same menu is up. */
async function typeSteps(steps: string[], label = ''): Promise<void> {
  if (!bridge || !steps.length || !sameAsShown()) return
  const result = await writeAnswerSteps({
    steps,
    menu: screen.value,
    read: () => ({ displayStatus: bridge.displayStatus.value, screen: readTail() }),
    write: async (data) => {
      bridge.answerKeys(data)
      return { ok: true }
    },
    gapMs: STEP_GAP_MS,
    stillOn: awaiting.value ? undefined : sameIdleMenu,
  })
  read()
  if (label && typeof result === 'object' && result.ok) emit('picked', label)
}

function pick(i: number): void {
  const p = prompt.value
  if (p?.kind !== 'menu') return
  if (p.rows[i].freeText) {
    editing.value = i
    void nextTick(() => textInput.value?.focus())
    return
  }
  if (!p.numbered) {
    // Unnumbered rows: the arrows to the row, then Enter.
    void typeSteps([...moves(Math.max(p.cursor, 0), i), '\r'], p.rows[i].label)
    return
  }
  // On the text row a digit would be typed into it, so step off it first.
  const off = p.multi && p.cursor >= 0 && p.rows[p.cursor].freeText ? [UP] : []
  // A multi-select's digit ticks a box; only Submit answers it.
  void typeSteps([...off, String(i + 1)], p.multi ? '' : p.rows[i].label)
}

function sendText(): void {
  const p = prompt.value
  const typed = typedText(text.value)
  if (p?.kind !== 'menu' || editing.value < 0 || !typed || p.cursor < 0) return
  const steps = [...moves(p.cursor, editing.value), typed]
  // Typing into a multi-select's "Other" row ticks it; Submit sends the box.
  if (!p.multi) steps.push('\r')
  text.value = ''
  editing.value = -1
  root.value?.focus({ preventScroll: true })
  void typeSteps(steps, p.multi ? '' : typed)
}

function submitBoxes(): void {
  const p = prompt.value
  if (p?.kind !== 'menu' || !p.multi || p.cursor < 0) return
  const last = p.rows.reduce((at, r, i) => (r.box ? i : at), -1)
  const ticked = p.rows.filter((r) => r.box && r.checked).map((r) => r.label)
  void typeSteps([...moves(p.cursor, last), DOWN, '\r'], ticked.join(', '))
}

function onKeydown(e: KeyboardEvent): void {
  if (e.target === textInput.value) {
    if (e.key === 'Enter' && !e.isComposing) {
      e.preventDefault()
      sendText()
    } else if (e.key === 'Escape') {
      e.preventDefault()
      editing.value = -1
      root.value?.focus({ preventScroll: true })
    }
    e.stopPropagation()
    return
  }
  if (e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return
  const data = e.key === 'Tab' && e.shiftKey ? '\x1b[Z' : KEYS[e.key] ?? (e.key.length === 1 ? e.key : '')
  if (!data) return
  e.preventDefault()
  e.stopPropagation()
  type(data)
}
</script>

<template>
  <div
    v-if="prompt"
    ref="root"
    class="rich-prompt-card"
    :class="`kind-${prompt.kind}`"
    data-testid="rich-prompt-card"
    tabindex="0"
    role="group"
    :aria-label="$t('pane.rich.prompt.title')"
    @keydown="onKeydown"
  >
    <div class="rpc-title">{{ $t('pane.rich.prompt.title') }}</div>
    <template v-if="prompt.kind === 'menu'">
      <pre v-if="prompt.heading" class="rpc-text" data-testid="rich-prompt-heading">{{ prompt.heading }}</pre>
      <div class="rpc-options" role="listbox">
        <template v-for="(row, i) in prompt.rows" :key="i">
          <button
            type="button"
            class="rpc-option"
            :class="{ current: i === prompt.cursor }"
            role="option"
            :aria-selected="i === prompt.cursor"
            tabindex="-1"
            data-testid="rich-prompt-option"
            @click="pick(i)"
          >
            <span v-if="prompt.numbered" class="rpc-num">{{ i + 1 }}</span>
            <span v-if="row.box" class="rpc-box" aria-hidden="true">{{ row.checked ? '☑' : '☐' }}</span>
            <span class="rpc-label">{{ row.label }}</span>
          </button>
          <div v-if="editing === i" class="rpc-text-row">
            <input
              :ref="setTextInput"
              v-model="text"
              class="rpc-input"
              data-testid="rich-prompt-text"
              :placeholder="$t('pane.rich.prompt.text-placeholder')"
            />
            <button type="button" class="rpc-btn primary" data-testid="rich-prompt-send-text" :disabled="!text.trim()" @click="sendText">
              {{ $t('pane.rich.prompt.send-text') }}
            </button>
          </div>
        </template>
      </div>
      <div v-if="prompt.multi" class="rpc-actions">
        <button type="button" class="rpc-btn primary" data-testid="rich-prompt-submit" @click="submitBoxes">{{ $t('pane.rich.prompt.submit') }}</button>
      </div>
    </template>
    <template v-else-if="prompt.kind === 'yes-no'">
      <pre class="rpc-text">{{ prompt.text }}</pre>
      <div class="rpc-actions">
        <button type="button" class="rpc-btn primary" data-testid="rich-prompt-yes" @click="answer(prompt.yes, t('pane.rich.prompt.yes'))">{{ $t('pane.rich.prompt.yes') }}</button>
        <button type="button" class="rpc-btn" data-testid="rich-prompt-no" @click="answer(prompt.no, t('pane.rich.prompt.no'))">{{ $t('pane.rich.prompt.no') }}</button>
      </div>
    </template>
    <template v-else>
      <RichScreenCard class="rpc-screen" data-testid="rich-prompt-raw" />
    </template>
    <p v-if="prompt.kind !== 'raw'" class="rpc-hint">{{ $t(awaiting ? 'pane.rich.prompt.hint' : 'pane.rich.prompt.hint-menu') }}</p>
  </div>
</template>

<style scoped>
.rich-prompt-card {
  position: relative;
  max-width: 880px;
  margin: 8px auto;
  padding: 12px 14px 12px 18px;
  border: 1px solid color-mix(in srgb, var(--accent-fg) 22%, var(--bg-base));
  border-radius: var(--radius-tile);
  background: color-mix(in srgb, var(--accent-fg) 3%, var(--bg-base));
  box-shadow: 0 2px 8px color-mix(in srgb, var(--accent-fg) 6%, transparent);
  outline: none;
}
/* The brand bar down the left edge. */
.rich-prompt-card::before {
  content: '';
  position: absolute;
  left: -1px;
  top: -1px;
  bottom: -1px;
  width: 4px;
  border-radius: var(--radius-tile) 0 0 var(--radius-tile);
  background: var(--brand-gradient-v);
}
.rich-prompt-card:focus-visible,
.rich-prompt-card:focus { box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent-focus) 35%, transparent); }
.rpc-title {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
  font-size: var(--font-xs);
  font-weight: 700;
  color: var(--accent-fg);
  text-transform: uppercase;
  letter-spacing: 0.04em;
}
/* A brand dot that glows out once every 2s; still with reduced motion. */
.rpc-title::before {
  content: '';
  flex: none;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--brand-gradient);
  animation: rpc-ask 2s ease-out infinite;
}
@keyframes rpc-ask {
  0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--brand-indigo) 45%, transparent); }
  70% { box-shadow: 0 0 0 6px color-mix(in srgb, var(--brand-indigo) 0%, transparent); }
  100% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--brand-indigo) 0%, transparent); }
}
@media (prefers-reduced-motion: reduce) { .rpc-title::before { animation: none; } }
.rpc-text {
  unicode-bidi: isolate;
  margin: 0 0 8px;
  font-family: var(--pane-code-font-family, var(--font-mono, ui-monospace, monospace));
  font-size: calc(12px * var(--pane-code-scale, 1));
  white-space: pre-wrap;
  word-break: break-word;
  color: var(--text-primary);
}
/* The screen card inside the prompt card: the prompt card is its frame. */
.rpc-screen {
  max-height: 320px;
  overflow-y: auto;
  margin: 0;
  padding: 0;
  border: 0;
  background: none;
}
.rpc-options { display: flex; flex-direction: column; gap: 4px; }
.rpc-option {
  display: flex;
  align-items: baseline;
  gap: 8px;
  width: 100%;
  padding: 5px 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-base);
  color: var(--text-primary);
  font-size: var(--font-sm);
  text-align: left;
  cursor: pointer;
}
.rpc-option:hover { border-color: var(--accent-focus); }
.rpc-option.current { border-color: var(--accent-focus); background: var(--bg-muted); }
.rpc-num {
  flex: none;
  min-width: 18px;
  font-family: var(--font-mono, ui-monospace, monospace);
  color: var(--text-secondary);
}
.rpc-box { flex: none; }
.rpc-label { word-break: break-word; unicode-bidi: isolate; }
.rpc-text-row { display: flex; gap: 6px; margin: 2px 0 4px 26px; }
.rpc-input {
  flex: 1 1 auto;
  min-width: 0;
  height: 26px;
  padding: 0 8px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-base);
  color: var(--text-primary);
  font-size: var(--font-sm);
}
.rpc-actions { display: flex; gap: 6px; margin-top: 8px; }
.rpc-btn {
  height: 26px;
  padding: 0 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-base);
  color: var(--text-primary);
  font-size: var(--font-xs);
  cursor: pointer;
}
.rpc-btn.primary { border-color: var(--accent-focus); color: var(--accent-fg); }
.rpc-btn:hover:not(:disabled) { border-color: var(--accent-focus); }
.rpc-btn:disabled { opacity: 0.6; cursor: default; }
.rpc-hint {
  margin: 0;
  font-size: var(--font-2xs);
  line-height: 1.5;
  color: var(--text-muted);
}
</style>
