<script setup lang="ts">
// The prompt the CLI is waiting on (permission, option menu, yes/no), as a
// card in the Formatted view's dock. It reads the menu the way the chat relay
// and cli_answer_prompt do (lib/paneAnswerKeys) and answers only with the keys
// a person would press in Terminal, through the pane's own input
// (paneInputKey). The person at the computer may pick any option, permanent
// allows included, exactly as at the terminal. A menu on the idle screen (the
// picker a slash command such as /model opens) gets the same card. A prompt it
// cannot read shows as the screen card (RichScreenCard), keys going to the CLI.
import { computed, getCurrentInstance, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { paneSendKey } from '../composables/usePaneSend'
import { awaitingPromptText, menuIsAsked, menuIsOpen, menuIsScrolled, moves, readMenu, stillOnMenu, typedText, withoutInvisible, writeAnswerSteps } from '../lib/paneAnswerKeys'
import { readStartupPrompt } from '../lib/startupPrompts'
import { CURSOR_ROW, EMPTY_INPUT_ROW, unframeScreen } from '../lib/richLiveScreen'
import { boxHolds } from '../lib/terminalPaidMenu'
import { waitsForDialog } from '../platform/terminal/lib/autoFocus'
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
const send = inject(paneSendKey, null)
const { t, locale } = useI18n()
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

// Waiting on a question asked in the text of a reply, the CLI has opened no
// prompt: the screen is read as when idle, where only a menu is a prompt.
const asksInText = (status: string | undefined): boolean => status === 'awaiting' && bridge?.awaitingKind?.value === 'question'
const awaiting = computed(() => bridge?.displayStatus.value === 'awaiting' && !asksInText('awaiting'))
const idle = computed(() => bridge?.displayStatus.value === 'idle' || asksInText(bridge?.displayStatus.value))

// The screen's tail without the frame the CLI draws around its prompt, so a
// boxed menu reads as the options it is.
const readTail = (): string => (bridge ? unframeScreen(bridge.readScreenTail(SCREEN_LINES)) : '')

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

/** Whether the numbered rows on screen are the CLI's menu. Waiting, they may
 *  be a list in the conversation above a prompt with no numbers; idle, such a
 *  list too, or one being written in the input box. */
const menuOpen = ref(false)
function readMenuOpen(): boolean {
  if (!bridge) return false
  if (awaiting.value) return menuIsAsked(bridge.agentKey.value, readTail(), bridge.readScreenTail(SCREEN_LINES))
  const screen = bridge.readVisibleLines?.().join('\n') ?? bridge.readVisibleScreen()
  return menuIsOpen(bridge.readScreenTail(SCREEN_LINES), screen) && ![written(), bridge.draftText()].some((line) => boxHolds(screen, line))
}

/** Idle, Claude Code has a menu open whose rows are scrolled out of view: its
 *  options cannot be listed, so the screen is shown, cursor and all. Seen in
 *  Claude Code only; another CLI's reply may end on such rows. */
const menuScrolled = ref(false)
function readMenuScrolled(): boolean {
  if (!bridge || awaiting.value || bridge.agentKey.value !== 'claude') return false
  const screen = bridge.readVisibleLines?.().join('\n') ?? bridge.readVisibleScreen()
  return menuIsScrolled(bridge.readScreenTail(SCREEN_LINES), screen)
}

function read(): void {
  if (!bridge || !(awaiting.value || idle.value)) {
    screen.value = ''
    return
  }
  menuOpen.value = readMenuOpen()
  menuScrolled.value = readMenuScrolled()
  // Idle, only a menu is a prompt: the rest of the screen is the CLI at rest.
  const now = awaiting.value || menuOpen.value || menuScrolled.value ? readTail() : ''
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
  if (!(displayStatus === 'idle' || asksInText(displayStatus)) || !readMenuOpen()) return false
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
  if (!awaiting.value && !menuOpen.value && !menuScrolled.value) return null
  if (menuScrolled.value) return { kind: 'raw', text: tail }
  if (menuOpen.value && menu.options.length) {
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

/** The screen is shown under a numbered list that is not the prompt: kept
 *  short, so the input box stays in view, and resting on its last rows,
 *  where the prompt is. */
const underList = computed(() => prompt.value?.kind === 'raw' && !menuScrolled.value && readMenu(screen.value).options.length > 0)

/** In a short pane the card scrolls: the row the CLI's cursor is on is brought
 *  into view, with the row above it (the question, over the first option).
 *  Only when the cursor or the card's height changed, so a repaint leaves the
 *  card where the person scrolled it. */
let shownFor: { scroller: HTMLElement; key: string } | null = null
function keepCursorInView(): void {
  const rows = [...(root.value?.querySelectorAll<HTMLElement>('.rpc-option, [data-testid="rich-screen-row"]') ?? [])]
  let at = rows.length - 1
  while (at >= 0 && !(rows[at].matches('.rpc-option') ? rows[at].matches('.current') : CURSOR_ROW.test(rows[at].textContent ?? ''))) at--
  const scroller = rows[at]?.closest<HTMLElement>('.rpc-short, .rpc-screen:not(.under-list), .rpc-body')
  if (!scroller) return
  const key = `${at} ${scroller.clientHeight} ${rows[at].textContent}`
  if (shownFor?.scroller === scroller && shownFor.key === key) return
  shownFor = { scroller, key }
  const view = scroller.getBoundingClientRect()
  const below = rows[at].getBoundingClientRect().bottom - view.bottom
  const above = (rows[at - 1] ?? rows[at]).getBoundingClientRect().top - view.top
  if (below > 0) scroller.scrollTop += below
  else if (above < 0) scroller.scrollTop += Math.max(above, below)
}
onMounted(keepCursorInView)

// A new prompt takes the keyboard, as the terminal's menu had it — but only
// from this pane (its input box, its terminal, its header) or from nowhere,
// never from another pane or another part of the window. It goes after the
// input box's own focus on mount (a macrotask, after every nextTick), so the
// card wins while a prompt is up. When the prompt ends with the keyboard on
// the card, the keyboard goes back to this pane's input box.
const COMPOSER_INPUT = '[data-testid="rich-composer-input"]'
const identity = computed(() => (prompt.value?.kind === 'menu' ? prompt.value.heading + '\n' + prompt.value.rows.map((r) => r.label).join('\n') : prompt.value?.kind ?? ''))
watch(() => (prompt.value?.kind === 'menu' ? `${prompt.value.cursor} ${identity.value}` : ''), keepCursorInView, { flush: 'post' })

function paneEl(): HTMLElement | null {
  return (root.value?.closest('.rich-view')?.parentElement as HTMLElement | null | undefined) ?? null
}

function takeKeyboard(): void {
  const el = root.value
  if (waitsForDialog(takeKeyboard, el)) return
  const pane = paneEl()
  const active = document.activeElement as HTMLElement | null
  if (!el || !pane) return
  // A menu read off an idle screen leaves the keyboard with what is being
  // written in this pane's input box (an input method's characters are in it).
  const composer = pane.querySelector<HTMLTextAreaElement>(COMPOSER_INPUT)
  if (!awaiting.value && active && active === composer && composer.value.trim()) return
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

/** A permission prompt in plain words (backend pane.prompt_card): what the
 *  agent wants, where to, and what it risks. Without one the menu shows as is. */
interface PermissionCard {
  action?: string
  destination?: string
  reason?: string
  /** The sentence under the title: the reason cleaned, or who wants what. */
  lead?: string
  warning?: { key?: string; tone?: string; text?: string } | null
  notes?: string[]
  title?: string
  allow_label?: string
  reject_label?: string
  /** Deletes or overwrites what can't be brought back. */
  destructive?: boolean
  /** The CLI's whole command block the card was written for, shown in full. */
  subject?: string
  /** The whole dialog the card read (header, command, description, question). */
  dialog?: string
}

/** Text compared without box lines, invisible characters or spacing (the
 *  screen rewraps it and frames it). */
const normalized = (text: string): string =>
  withoutInvisible(text)
    .split('\n')
    .map((line) => line.replace(/[\u2500-\u257f]/g, ' ').trim())
    .join(' ')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')

/** Text's non-empty lines, each normalized. */
const normalizedLines = (text: string): string[] => text.split('\n').map(normalized).filter(Boolean)

/** The dialog's own lines split by where the command block sits in it: the
 *  normalized subject is found in the normalized dialog, and every dialog line
 *  that overlaps that stretch (even partly) is the command, shown whole in the
 *  dialog's order; the rest (header, description, question) may fold. Null
 *  when the subject cannot be placed in the dialog — then no card is shown. */
function splitDialog(subject: string, dialog: string): { command: string[]; outside: string[] } | null {
  const needle = normalized(subject)
  if (!needle) return null
  const lines = dialog.split('\n')
  const spans: Array<{ line: string; start: number; end: number }> = []
  let joined = ''
  for (const line of lines) {
    const text = normalized(line)
    if (!text) continue
    if (joined) joined += ' '
    spans.push({ line, start: joined.length, end: joined.length + text.length })
    joined += text
  }
  // Every place the block occurs counts: better a line too many shown.
  const hits: Array<[number, number]> = []
  for (let at = joined.indexOf(needle); at >= 0; at = joined.indexOf(needle, at + 1)) {
    hits.push([at, at + needle.length])
  }
  if (!hits.length) return null
  const command: string[] = []
  const outside: string[] = []
  for (const span of spans) {
    if (hits.some(([at, stop]) => span.start < stop && span.end > at)) command.push(span.line.trimEnd())
    else outside.push(span.line)
  }
  return { command, outside }
}

/** Whether `card` was written for the prompt `p`: its command block can be
 *  placed in the dialog it read, and the lines above its menu are a run of
 *  whole lines of that dialog. */
function cardFits(card: PermissionCard | null, p: Prompt | null): card is PermissionCard {
  if (!card || p?.kind !== 'menu' || typeof card.subject !== 'string' || typeof card.dialog !== 'string') return false
  if (!splitDialog(card.subject, card.dialog)) return false
  const heading = normalizedLines(p.heading)
  const dialog = normalizedLines(card.dialog)
  if (!heading.length) return false
  for (let start = 0; start + heading.length <= dialog.length; start++) {
    if (heading.every((line, k) => dialog[start + k] === line)) return true
  }
  return false
}

/** A tool approval menu the way the chat relay tells one from a question
 *  (backend channels/relay.prompt_kind): its first row "Yes", or "Allow" for
 *  goose. Its first row allows once, its last refuses. */
const permissionMenu = computed(() => {
  const p = prompt.value
  if (!awaiting.value || p?.kind !== 'menu' || p.multi || p.rows.length < 2) return false
  const first = p.rows[0].label.trim().toLowerCase()
  return first.startsWith('yes') || (bridge?.agentKey.value === 'goose' && /^allow\b/.test(first))
})
const loadedCard = ref<PermissionCard | null>(null)
/** The text above the menu the card was asked for, normalized. */
const loadedHeading = ref('')
/** The prompt on screen is the very one the card was asked for. */
function samePrompt(p: Prompt | null): boolean {
  return p?.kind === 'menu' && !!loadedHeading.value && normalized(p.heading) === loadedHeading.value
}
/** The card, only while the prompt on screen is the one it was written for. */
const permissionCard = computed(() =>
  permissionMenu.value && samePrompt(prompt.value) && cardFits(loadedCard.value, prompt.value) ? loadedCard.value : null)
const moreOpen = ref(false)
const commandOpen = ref(false)
let cardAsk = 0

async function loadCard(): Promise<void> {
  const ask = ++cardAsk
  loadedCard.value = null
  loadedHeading.value = ''
  moreOpen.value = false
  commandOpen.value = false
  if (!permissionMenu.value || !send || !bridge) return
  let card: PermissionCard | null = null
  // The menu's own text, so the card is written for this prompt and no other.
  const subject = prompt.value?.kind === 'menu' ? prompt.value.heading : ''
  try {
    const resp = await send('pane.prompt_card', { pane_id: bridge.paneId, lang: String(locale.value), subject })
    const payload = resp.ok ? (resp.payload as { ok?: boolean; card?: PermissionCard | null } | null) : null
    card = payload?.ok && payload.card && typeof payload.card === 'object' && payload.card.title ? payload.card : null
  } catch {
    card = null
  }
  if (ask !== cardAsk || !permissionMenu.value) return
  loadedCard.value = card
  // A danger card opens with the whole dialog shown.
  commandOpen.value = card?.warning?.tone === 'danger'
  loadedHeading.value = card ? normalized(subject) : ''
}
/** The command lines (always shown whole) and the rest (behind "Show full
 *  command"), placed by position — see splitDialog. */
const dialogParts = computed(() => {
  const card = permissionCard.value
  const parts = card ? splitDialog(card.subject ?? '', card.dialog ?? '') : null
  return parts ?? { command: [] as string[], outside: [] as string[] }
})
const commandLines = computed(() => dialogParts.value.command)
const outsideLines = computed(() => dialogParts.value.outside)
watch(() => (permissionMenu.value ? identity.value : ''), () => void loadCard(), { immediate: true })

const lastRow = computed(() => (prompt.value?.kind === 'menu' ? prompt.value.rows.length - 1 : -1))
/** The rows the menu shows: all of them, or with the card only those behind
 *  "More options" (the first and last are its two buttons). */
const shownRows = computed(() => {
  const p = prompt.value
  if (p?.kind !== 'menu') return []
  const all = p.rows.map((row, i) => ({ row, i }))
  if (!permissionCard.value) return all
  return moreOpen.value ? all.slice(1, -1) : []
})
/** The rows between allow and reject (the permanent allows), behind "More options". */
const hasMoreRows = computed(() => prompt.value?.kind === 'menu' && prompt.value.rows.length > 2)
const cardWarning = computed(() => {
  const w = permissionCard.value?.warning
  return w?.text && (w.tone === 'danger' || w.tone === 'warn' || w.tone === 'info') ? { tone: w.tone, text: w.text } : null
})
const DESTINATION_LABELS: Record<string, string> = {
  command: 'pane.rich.prompt.destination-url',
  fetch: 'pane.rich.prompt.destination-url',
  edit: 'pane.rich.prompt.destination-file',
  tool: 'pane.rich.prompt.destination-service',
}
/** A danger warning on a step that can't be taken back: the allow button is red. */
const redAllow = computed(() => cardWarning.value?.tone === 'danger' && permissionCard.value?.destructive === true)
const destinationLabel = computed(() => {
  const key = DESTINATION_LABELS[permissionCard.value?.action ?? '']
  return key ? t(key) : ''
})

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
  // A button on the card answers only the prompt it was written for: read the
  // screen again, and on another prompt show the menu as it is instead.
  if (permissionCard.value) {
    read()
    if (!samePrompt(prompt.value) || !cardFits(loadedCard.value, prompt.value)) {
      void loadCard()
      return
    }
  }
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
    <div class="rpc-body">
    <template v-if="prompt.kind === 'menu'">
      <div v-if="permissionCard" class="rpc-permission" data-testid="rich-prompt-permission">
        <div class="rpc-question" data-testid="rich-prompt-question">{{ permissionCard.title }}</div>
        <p v-if="permissionCard.lead || permissionCard.reason" class="rpc-reason" data-testid="rich-prompt-lead">{{ permissionCard.lead || permissionCard.reason }}</p>
        <div v-if="permissionCard.destination" class="rpc-dest" data-testid="rich-prompt-destination">
          <span class="rpc-dest-key">{{ destinationLabel }}</span>
          <span class="rpc-dest-value">{{ permissionCard.destination }}</span>
        </div>
        <pre class="rpc-text rpc-command" data-testid="rich-prompt-command">{{ commandLines.length ? commandLines.join('\n') : permissionCard.subject }}</pre>
        <pre v-if="commandOpen && outsideLines.length" class="rpc-text" data-testid="rich-prompt-outside">{{ outsideLines.join('\n') }}</pre>
        <button
          v-if="outsideLines.length"
          type="button"
          class="rpc-more rpc-command-toggle"
          data-testid="rich-prompt-show-command"
          :aria-expanded="commandOpen"
          @click="commandOpen = !commandOpen"
        >{{ commandOpen ? $t('pane.rich.prompt.hide-full-command') : $t('pane.rich.prompt.show-full-command') }} <span aria-hidden="true">{{ commandOpen ? '▴' : '▾' }}</span></button>
        <div
          v-if="cardWarning"
          class="rpc-warning"
          :class="`rpc-warning-${cardWarning.tone}`"
          data-testid="rich-prompt-warning"
          :data-tone="cardWarning.tone"
        >
          <div v-if="cardWarning.tone === 'danger'" class="rpc-warning-title">{{ $t('pane.rich.prompt.security-warning') }}</div>
          <div>{{ cardWarning.text }}</div>
        </div>
        <p v-for="(note, n) in permissionCard.notes ?? []" :key="n" class="rpc-note">{{ note }}</p>
        <div class="rpc-decide">
          <button
            type="button"
            class="rpc-big primary"
            :class="{ danger: redAllow }"
            data-testid="rich-prompt-allow"
            @click="pick(0)"
          >{{ permissionCard.allow_label || prompt.rows[0].label }}</button>
          <button type="button" class="rpc-big" data-testid="rich-prompt-reject" @click="pick(lastRow)">
            {{ permissionCard.reject_label || prompt.rows[lastRow].label }}
          </button>
          <button
            v-if="hasMoreRows"
            type="button"
            class="rpc-more"
            data-testid="rich-prompt-more"
            :aria-expanded="moreOpen"
            @click="moreOpen = !moreOpen"
          >{{ $t('pane.rich.prompt.more-options') }} <span aria-hidden="true">{{ moreOpen ? '▴' : '▾' }}</span></button>
        </div>

        <div v-if="editing === 0 || editing === lastRow" class="rpc-text-row">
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
      </div>
      <pre v-if="prompt.heading && !permissionCard" class="rpc-text" data-testid="rich-prompt-heading">{{ prompt.heading }}</pre>
      <div v-if="shownRows.length" class="rpc-options" role="listbox">
        <template v-for="{ row, i } in shownRows" :key="i">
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
      <div v-if="underList" class="rpc-short" data-testid="rich-prompt-short">
        <RichScreenCard class="rpc-screen under-list" data-testid="rich-prompt-raw" @drawn="keepCursorInView" />
      </div>
      <RichScreenCard v-else class="rpc-screen" data-testid="rich-prompt-raw" @drawn="keepCursorInView" />
    </template>
    <p v-if="prompt.kind !== 'raw'" class="rpc-hint">{{ $t(awaiting ? 'pane.rich.prompt.hint' : 'pane.rich.prompt.hint-menu') }}</p>
    </div>
  </div>
</template>

<style scoped>
.rich-prompt-card {
  position: relative;
  /* Gives way to the input box in a short pane: the title stays, the rest scrolls. */
  display: flex;
  flex-direction: column;
  flex: 0 1 auto;
  min-height: 96px;
  box-sizing: border-box;
  width: 100%;
  max-width: 914px;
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
  flex: none;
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
/* The margin and the padding cancel out: room for the focus rings inside. */
.rpc-body {
  min-height: 0;
  overflow-y: auto;
  margin: -4px -6px;
  padding: 4px 6px;
}
/* The screen scrolls by itself. */
.kind-raw > .rpc-body {
  display: flex;
  flex-direction: column;
  overflow: visible;
}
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
  min-height: 0;
  max-height: 320px;
  overflow-y: auto;
  margin: 0;
  padding: 0;
  border: 0;
  background: none;
}
/* Laid out from its end, a scrolling box rests on its last rows however it
   came to be shown. */
.rpc-short {
  display: flex;
  flex-direction: column-reverse;
  min-height: 0;
  max-height: 190px;
  overflow-y: auto;
}
.rpc-screen.under-list {
  flex: none;
  max-height: none;
  overflow: visible;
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
.rpc-permission { display: flex; flex-direction: column; gap: 8px; margin-bottom: 8px; }
.rpc-question { font-size: var(--font-md, 15px); font-weight: 600; color: var(--text-bright); word-break: break-word; }
.rpc-reason, .rpc-note { margin: 0; font-size: var(--font-sm); line-height: 1.55; color: var(--text-primary); word-break: break-word; }
.rpc-note { color: var(--text-secondary); }
.rpc-dest {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 10px;
  padding: 8px 10px;
  border-radius: var(--radius-xs);
  background: var(--bg-muted);
  font-size: var(--font-xs);
}
.rpc-dest-key { color: var(--text-muted); }
.rpc-dest-value { font-family: var(--font-mono, ui-monospace, monospace); color: var(--text-primary); word-break: break-all; unicode-bidi: isolate; }
.rpc-warning {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 10px;
  border: 1px solid transparent;
  border-radius: var(--radius-xs);
  font-size: var(--font-xs);
}
.rpc-warning-danger { border-color: var(--danger-muted); background: var(--danger-subtle); color: var(--danger-fg); }
.rpc-warning-title { font-weight: 600; }
.rpc-warning-warn { border-color: var(--attention-muted); background: var(--attention-subtle); color: var(--attention-fg); }
/* Info is a plain grey line, no box. */
.rpc-warning-info { padding: 0; color: var(--text-muted); }
/* The buttons stay in sight while what they decide scrolls above them. */
.rpc-decide {
  position: sticky;
  bottom: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  background: color-mix(in srgb, var(--accent-fg) 3%, var(--bg-base));
}
.rpc-big {
  flex: 1 1 0;
  min-width: 0;
  padding: 8px 12px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-sm);
  background: var(--bg-muted);
  color: var(--text-bright);
  font-size: var(--font-sm);
  font-weight: 600;
  cursor: pointer;
}
.rpc-big.primary { border-color: var(--accent-emphasis); background: var(--accent-emphasis); color: var(--text-on-emphasis); }
.rpc-big:hover { filter: brightness(0.97); }
.rpc-more {
  flex: none;
  padding: 0;
  border: 0;
  background: none;
  color: var(--accent-fg);
  font-size: var(--font-xs);
  white-space: nowrap;
  cursor: pointer;
}
.rpc-more:hover { text-decoration: underline; }
.rpc-command-toggle { align-self: flex-start; }
.rpc-command {
  margin: 0;
  padding: 6px 10px;
  border-radius: var(--radius-xs);
  background: var(--bg-muted);
}
.rpc-big.primary.danger { border-color: var(--danger-emphasis); background: var(--danger-emphasis); }
.rpc-hint {
  margin: 0;
  font-size: var(--font-2xs);
  line-height: 1.5;
  color: var(--text-muted);
}
</style>
