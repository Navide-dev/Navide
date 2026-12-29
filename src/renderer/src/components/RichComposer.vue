<script setup lang="ts">
// The Formatted view's input box. What is written here stays here until it is
// sent: Enter or Send puts the whole of it in the CLI through the terminal's
// paste and presses Enter. The box is `live` instead while the CLI's own line
// holds the text — a command ("/"), a file ("@"), Tab's completion, a line
// begun in the terminal, dictation, a dropped plan: then each key goes to the
// CLI through paneInputKey as the bytes the terminal sends for it, and the box
// is a local echo of that line (lib/richComposerKeys.ts). Nothing here has a
// way to the CLI of its own.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { CLI_CONTEXT_MIME, PANE_ID_MIME } from '@navide/terminal'
import { i18n, useNotify } from '@navide/plugin-ui/foundation'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { escapeDraggedPath, extractDropPaths, stabilizeDroppedPaths } from '../lib/drop'
import { screenShowsLoginStep } from '../lib/claudeLoginStep'
import { menuIsScrolled, readMenu } from '../lib/paneAnswerKeys'
import { isPlanDrag } from '../lib/planDrag'
import { richPaneState, UNSURE } from '../lib/richPaneState'
import { unframeScreen } from '../lib/richLiveScreen'
import { boxHolds, endsOnPaidMenu } from '../lib/terminalPaidMenu'
import { waitsForDialog } from '../platform/terminal/lib/autoFocus'
import { extractClipboardImage } from '../platform/terminal/lib/clipboardImage'
import {
  caretMoveKeys,
  codePointIndex,
  composerKeyAction,
  readComposerBox,
  seedDraft,
} from '../lib/richComposerKeys'

const bridge = inject(paneInputKey, null)
const { toast } = useNotify()
const text = ref('')
const box = ref<HTMLTextAreaElement | null>(null)

const agentKey = computed(() => bridge?.agentKey.value ?? '')
const closed = computed(() => ['exited', 'error'].includes(bridge?.displayStatus.value ?? ''))

/** CLIs whose input line takes @ for a file and / for a command; aider has
 *  only the commands. Any other CLI's hint names neither. */
const FILES_AND_COMMANDS = new Set(['claude', 'codex', 'qwen', 'copilot', 'cursor', 'opencode', 'kilo', 'droid'])
const COMMANDS_ONLY = new Set(['aider'])
const placeholderKey = computed(() => {
  if (closed.value) return 'pane.rich.input.closed'
  if (FILES_AND_COMMANDS.has(agentKey.value)) return 'pane.rich.input.placeholder-files-commands'
  if (COMMANDS_ONLY.has(agentKey.value)) return 'pane.rich.input.placeholder-commands'
  return 'pane.rich.input.placeholder'
})

/** Where the CLI's cursor is in the line, in code points, as far as the keys
 *  sent so far moved it. The box's caret may move without a key reaching the
 *  CLI (a click, ←/→); the CLI's cursor is brought to it before the next edit. */
let cliCaret = 0
let composing = false
let composeAt = 0
/** compositionend time: the Enter that commits a composition must not submit. */
let composeEndedAt = 0
/** Last time this box sent anything, so the draft poll does not mistake the
 *  person's own typing for text arriving from elsewhere. */
let lastLocalAt = 0
let lastDraft = ''
/** The CLI's line holds the box's text, key by key. Until the line is sent or
 *  emptied. */
let live = false
/** The start of the held text already in the CLI's line: lines typed in one
 *  by one that stopped part way. A send then types only the rest. */
let inCli = ''
/** A send is on its way: the paste is not yet acked, or its Enter not pressed. */
let sending = false

/** ms after a CLI-decided key before its input line is read back. */
const RESYNC_DELAYS_MS = [120, 400]
const DROP_RESYNC_DELAYS_MS = [300, 1000, 2500]
const DRAFT_POLL_MS = 500
const LOCAL_QUIET_MS = 1000
/** Ctrl chords a text box edits with (macOS): with text held in the box they
 *  are the box's. Every other one is the CLI's, as in Terminal. */
const BOX_EDIT_CHORDS = new Set(['a', 'e', 'k', 'u', 'w', 'h', 'f', 'n', 'p', 'd'])

const cpLen = (s: string): number => Array.from(s).length

/** What waits in the box, kept by the pane: the view goes away with a switch to
 *  Terminal, and with a restart of the pane. What the CLI's line holds is not. */
function keepDraft(): void {
  if (bridge) richPaneState.setDraft(bridge.paneId, live ? null : { text: text.value, inCli })
}

/** Whether a send is on its way; the pane is not restarted under it. */
function setSending(on: boolean, lines = ''): void {
  sending = on
  if (bridge) richPaneState.setSending(bridge.paneId, on, lines)
}

/** What a send that did not go leaves for the person to send again, before
 *  anything typed since. With the view gone, the next one shows it. */
function giveBack(held: string, typed = ''): void {
  if (!bridge) return
  const since = gone ? richPaneState.draft(bridge.paneId)?.text : text.value
  const all = since ? `${held}\n${since}` : held
  if (gone) {
    richPaneState.setDraft(bridge.paneId, { text: all, inCli: typed })
    return
  }
  text.value = all
  inCli = typed
  keepDraft()
}

function send(keys: string): void {
  if (!keys || !bridge) return
  bridge.typeKeys(keys)
  lastLocalAt = Date.now()
}

/** The selection as code-point offsets, plus its UTF-16 ends. */
function selection(): { s: number; e: number; s16: number; e16: number } {
  const el = box.value
  const s16 = el?.selectionStart ?? text.value.length
  const e16 = el?.selectionEnd ?? s16
  return { s: codePointIndex(text.value, s16), e: codePointIndex(text.value, e16), s16, e16 }
}

function moveCli(to: number): void {
  send(caretMoveKeys(cliCaret, to))
  cliCaret = to
}

/** Bring the CLI's cursor to the box's caret and, for a selection, delete
 *  the selected text there too: what an edit at the caret replaces. */
function takeSelection(): void {
  const { s, e } = selection()
  if (s !== e) {
    moveCli(e)
    for (let i = s; i < e; i++) send('\x7f')
    cliCaret = s
  } else {
    moveCli(s)
  }
}

function setCaret(utf16: number): void {
  void nextTick(() => box.value?.setSelectionRange(utf16, utf16))
}

/** The selection replaced by `str` in the box (the CLI side already done). */
function replaceLocal(str: string): void {
  const { s16, e16 } = selection()
  text.value = text.value.slice(0, s16) + str + text.value.slice(e16)
  cliCaret = codePointIndex(text.value, s16) + cpLen(str)
  setCaret(s16 + str.length)
}

/** The box set to what the CLI's line now holds, caret at its end. */
function adopt(line: string): void {
  inCli = ''
  text.value = line
  cliCaret = cpLen(line)
  live = !!line
  setCaret(line.length)
}

/** Whether the CLI has a menu or a prompt up, which a key would answer. */
function menuUp(typed = text.value): boolean {
  if (!bridge) return false
  if (bridge.displayStatus.value === 'awaiting' && bridge.awaitingKind?.value !== 'question') return true
  return enterAnswers(bridge.readVisibleScreen(), typed)
}

/** Whether `held` goes in line by line: the CLI would take a paste's line
 *  breaks for Enter. */
function byLine(held: string): boolean {
  return held.includes('\n') && bridge?.pastesLinesAsOne?.() === false
}

/** Text put in the CLI's line, unsent; false when nothing went in. */
function putIn(held: string): boolean {
  if (!bridge) return false
  if (!byLine(held)) return bridge.insertText(held)
  const lines = held.split('\n')
  const first = lines.findIndex(Boolean)
  // Asked with the first line that has text: a pane that takes no input now
  // must not be given the newlines alone.
  for (const [i, line] of lines.entries()) {
    if (i > first && i > 0) bridge.typeNewline()
    if (line && !bridge.insertText(line) && i === first) return false
  }
  return first >= 0
}

/** The text typed in one line at a time after what the CLI's line already
 *  holds, each once the one before was written, with the CLI's newline chord
 *  between them. Stops at the first line not written — or once the pane
 *  closed, the view went away or a menu came up meanwhile — with nothing after
 *  it sent; `typed` is what the CLI's line then holds. */
async function linesWritten(rest: string, held: string): Promise<{ all: boolean; typed: string }> {
  let typed = held
  if (!bridge) return { all: false, typed }
  for (const [i, line] of rest.split('\n').entries()) {
    // A menu up now would take the next key: it is asked about before each.
    if (gone || closed.value || (typed && menuUp(typed))) return { all: false, typed }
    if (i > 0 && typed) {
      bridge.typeNewline()
      typed += '\n'
    }
    if (!line) continue
    // The paste path's submit waits for the line's acks; its Enter is always
    // declined, and being asked about it is how the acks are known.
    const acked = await new Promise<boolean>((resolve) => {
      let landed = false
      const went = bridge.insertText(line, {
        submit: true,
        canSubmit: () => ((landed = true), false),
        onSubmit: () => resolve(landed),
      })
      if (!went) resolve(false)
    })
    if (!acked) {
      // Acks that came late are no proof it is not there: the CLI's line says.
      const box = readBox()
      const bare = (s: string): string => s.replace(/\s+/g, '')
      if (box !== null && line.trim() && bare(box) === bare(typed + line)) typed += line
      else if (box === null || !line.trim() || bare(box) !== bare(typed)) typed = UNSURE
      return { all: false, typed }
    }
    typed += line
  }
  return { all: true, typed }
}

/** The box's text put in the CLI's line, so the next keys can go to it one by
 *  one. Never under a menu: its keys would answer the menu. */
function goLive(): boolean {
  if (live) return true
  // Part of the text already in the CLI's line: it is sent with Enter.
  if (!bridge || sending || inCli || menuUp()) return false
  if (text.value && !putIn(text.value)) return false
  lastLocalAt = Date.now()
  cliCaret = cpLen(text.value)
  live = true
  keepDraft()
  return true
}

/** What the person is told when the box holds a key back: where to answer
 *  what the CLI has up — the card, or Terminal for a sign-in code. */
function sayHeld(screen: string): void {
  const key = agentKey.value === 'claude' && screenShowsLoginStep(screen)
    ? 'pane.rich.input.sign-in-in-terminal'
    : screen.trim() ? 'pane.rich.input.answer-on-card' : 'paneMenu.why.reclaim-draft'
  toast(i18n.global.t(key), { type: 'info' })
}

/** Held back with a word: a key that would go to a menu the CLI has up. */
function heldByMenu(): boolean {
  if (!menuUp()) return false
  sayHeld(bridge?.readVisibleScreen() ?? '')
  return true
}

function readBox(): string | null {
  if (!bridge) return null
  return readComposerBox(agentKey.value, bridge.readVisibleScreen())
}

/** After a key only the CLI knows the effect of (history, completion, Esc,
 *  Ctrl chords): take its line back from the screen once it changed. A CLI
 *  whose box cannot be read keeps the local echo. */
function resyncAfter(before: string | null, delays = RESYNC_DELAYS_MS): void {
  if (before === null) return
  for (const ms of delays) {
    setTimeout(() => {
      const now = readBox()
      if (!live && text.value) return
      if (now !== null && now !== before && now !== text.value) adopt(now)
    }, ms)
  }
}

/** Removes the code points between two offsets, in the box only. */
function deleteLocal(from: number, to: number): void {
  const chars = Array.from(text.value)
  const start = Math.max(0, Math.min(from, to))
  const end = Math.min(chars.length, Math.max(from, to))
  chars.splice(start, end - start)
  text.value = chars.join('')
  cliCaret = start
  if (!text.value) live = false
  setCaret(chars.slice(0, start).join('').length)
}

/** The box's half of a line-edit key the CLI was just sent. */
function mirrorDelete(keys: string, at: number): void {
  const before = Array.from(text.value).slice(0, at).join('')
  if (keys === '\x7f') deleteLocal(at - 1, at)
  else if (keys === '\x1b[3~') deleteLocal(at, at + 1)
  else if (keys === '\x15') deleteLocal(at - cpLen(before.slice(before.lastIndexOf('\n') + 1)), at)
  else if (keys === '\x17') deleteLocal(at - cpLen(before.match(/\s*\S+\s*$/)?.[0] ?? before.match(/\s+$/)?.[0] ?? ''), at)
}

/** Enter, from the key or the Send button. */
function submit(): void {
  if (!bridge || sending) return
  const held = text.value
  if (live || !held) {
    send('\r')
    adopt('')
    return
  }
  if (byLine(held) || inCli) {
    // Its start already in the CLI's line, from a send that stopped: only the
    // rest is typed. Changed in the box since, the two no longer match.
    const before = inCli
    if (before && !held.startsWith(before)) {
      toast(i18n.global.t('pane.rich.input.partly-sent'), { type: 'info' })
      return
    }
    setSending(true, held)
    adopt('')
    void linesWritten(held.slice(before.length), before).then(({ all, typed }) => {
      setSending(false)
      lastLocalAt = Date.now()
      if (all && typed && !menuUp(typed)) {
        bridge.typeKeys('\r')
        return
      }
      // Typed since, the box keeps it after the text, which stays the
      // person's to send; what the CLI's line holds of it is not sent again.
      if (all && !text.value && !gone) {
        adopt(held)
        return
      }
      giveBack(held, typed)
    })
    return
  }
  // The whole text as one paste, then Enter: a line break in it is not one.
  setSending(true)
  let landed = false
  adopt('')
  const went = bridge.insertText(held, {
    submit: true,
    // A menu that came up since: the Enter would answer it.
    canSubmit: () => {
      landed = true
      return !menuUp(held)
    },
    onSubmit: (sent) => {
      setSending(false)
      lastLocalAt = Date.now()
      if (sent) return
      // Not sent, the text is the person's to send again: from the CLI's line
      // if the paste got there, else from the box. With more typed since, the
      // box keeps both.
      const inLine = landed || boxHolds(bridge.readVisibleScreen(), held)
      // With the view gone, what is in the CLI's line is the terminal's.
      if (inLine && (gone || !text.value)) {
        if (!gone) adopt(held)
      } else giveBack(held)
    },
  })
  if (!went) {
    // Nothing went in: the text is still the box's.
    setSending(false)
    giveBack(held)
    return
  }
  lastLocalAt = Date.now()
}

/** Whether the Send button's Enter could do something else than send the text:
 *  pick a menu's row or answer a sign-in step. Unread, it could. */
function enterIsNotSend(screen: string): boolean {
  return !screen.trim() || enterAnswers(screen)
}

/** Whether Enter would answer what the screen shows: a paid menu, a menu's
 *  row, a sign-in step. The Enter key with text in the box asks this too. */
function enterAnswers(screen: string, typed = text.value): boolean {
  return endsOnPaidMenu(screen, typed) || onMenuRow(screen, typed)
    || (agentKey.value === 'claude' && screenShowsLoginStep(screen))
}

/** A numbered menu with the cursor on a row, which can be up while the status
 *  still reads idle (/model). Not a list in a reply (no cursor), nor one the
 *  user typed in the box. */
function onMenuRow(screen: string, typed: string): boolean {
  const lines = unframeScreen(screen).split('\n')
  const { options, cursor } = readMenu(lines.join('\n'))
  // Its first rows scrolled out of view, Claude Code's menu reads as no options.
  if (agentKey.value === 'claude' && menuIsScrolled(screen, screen)) return true
  if (options.length < 2 || cursor < 0 || boxHolds(screen, typed)) return false
  // A reply under the rows, and no line of a menu's keys: a numbered message
  // the user sent, in the conversation. A menu may mark a line under its rows
  // too ("● High effort ←/→ to adjust"), and its keys are named there, in
  // whatever words ("esc cancel", "↵ choose", "↓ 1 more"). A menu takes the
  // input box's place, so its keys come before any rule: under a rule is the
  // CLI's input box and its own footer ("shift+tab to cycle · ← for agents").
  const from = lines.findLastIndex((line) => /^\s*(?:[❯›>]\s*)?\d+[.)]\s/.test(line)) + 1
  const rule = screen.split('\n').findIndex((line, at) => at >= from && /^\s*[─━═]{3}/.test(line))
  const under = lines.slice(from, rule < 0 ? undefined : rule)
  const marked = (line: string): boolean => /^\s*[⏺●•]\s/.test(line)
  // A reply names keys in its own words ("⏺ Done: blue → wide."): its lines,
  // from the mark to the next empty line, are not read for a menu's keys.
  // Nor is the line a working CLI writes over its input ("esc to interrupt").
  let reply = false
  const apart = under.filter((line) => !(reply = !!line.trim() && (reply || marked(line))) && !/\binterrupt\b/i.test(line))
  return !under.some(marked) || apart.some((line) => /\b(?:enter|return|esc|tab)\b|[↑↓←→↵⇆]/i.test(line))
}

// Waiting on a question asked in the text of a reply, the answer is a message.
const canSend = computed(() => !!bridge && !closed.value && !!text.value.trim()
  && (bridge.displayStatus.value !== 'awaiting' || bridge.awaitingKind?.value === 'question'))
function sendNow(): void {
  if (!bridge || !canSend.value) return
  const screen = bridge.readVisibleScreen()
  if (enterIsNotSend(screen)) {
    sayHeld(screen)
    return
  }
  submit()
  box.value?.focus()
}

function onKeydown(e: KeyboardEvent): void {
  if (!bridge || closed.value) return
  const el = box.value
  const v = text.value
  const s16 = el?.selectionStart ?? v.length
  const e16 = el?.selectionEnd ?? s16
  const action = composerKeyAction(e, {
    isAgentPane: !!agentKey.value && agentKey.value !== 'terminal',
    onFirstLine: !v.slice(0, s16).includes('\n'),
    onLastLine: !v.slice(e16).includes('\n'),
    ctrlVPastes: /^win/i.test(navigator.platform || ''),
  })
  if (action.kind === 'native') return
  if (!v) live = false
  // Held text is the box's own: its deletes, ↑/↓ between its lines, and the
  // line-edit chords (⌃A, ⌃E, ⌃K…) a text box has.
  const holds = !live && !!v
  // Its edit chords are the box's too; every other Ctrl chord (⌃C, ⌃O, ⌃R…)
  // is the CLI's, as in Terminal, and the box keeps its text.
  const edits = holds && e.ctrlKey && BOX_EDIT_CHORDS.has(e.key.toLowerCase())
  if (holds && (action.kind === 'delete' || edits || (action.kind === 'forward' && ['ArrowUp', 'ArrowDown'].includes(e.key)))) return
  e.preventDefault()
  e.stopPropagation()
  switch (action.kind) {
    case 'submit':
      if (Date.now() - composeEndedAt < 50) return
      if (text.value.trim() && menuUp()) {
        sayHeld(bridge.readVisibleScreen())
        return
      }
      submit()
      return
    case 'newline':
      if (live) {
        if (heldByMenu()) return
        takeSelection()
        bridge.typeNewline()
        lastLocalAt = Date.now()
      }
      replaceLocal('\n')
      return
    case 'delete': {
      const { s, e: end } = selection()
      if (s !== end) {
        // A selection: deleting it is the whole edit, as in any text box.
        takeSelection()
        replaceLocal('')
        return
      }
      moveCli(s)
      send(action.keys)
      mirrorDelete(action.keys, s)
      return
    }
    case 'forward': {
      // Tab completes what the CLI's line holds: the text goes there first.
      if (holds && e.key === 'Tab' && !e.shiftKey && !goLive()) return
      if (!live && text.value) {
        // Esc, ⇧Tab, a Ctrl chord not the box's: the CLI's, whatever it holds.
        send(action.keys)
        return
      }
      moveCli(selection().s)
      const before = readBox()
      send(action.keys)
      resyncAfter(before)
      return
    }
  }
}

function onBeforeInput(e: InputEvent): void {
  if (composing || e.isComposing) return
  if (e.inputType === 'insertFromPaste' || e.inputType === 'insertCompositionText') return
  if (!text.value) live = false
  // A command's "/", a shell line's "!" and a file's "@" are the CLI's to
  // take, as typed.
  const opens = e.inputType === 'insertText' && ((['/', '!'].includes(e.data ?? '') && !text.value) || e.data === '@')
  if (!live && !(opens && bridge && !closed.value && goLive())) return
  // Live, every edit is applied by hand, so the CLI gets the same one; one the
  // CLI has no key for (drop, undo, autocorrect) is not made at all.
  e.preventDefault()
  if (!bridge || closed.value) return
  if (heldByMenu()) return
  if (e.inputType === 'insertText' && e.data) {
    takeSelection()
    send(e.data)
    replaceLocal(e.data)
  } else if (e.inputType === 'deleteByCut') {
    takeSelection()
    replaceLocal('')
  }
}

/** Written in the box and not sent to the CLI. */
function onInput(): void {
  if (!live && bridge) richPaneState.noteWriting(bridge.paneId)
}

function onCompositionStart(): void {
  composing = true
  if (!live) return
  // The composition replaces the selection: delete it in the CLI now.
  takeSelection()
  composeAt = cliCaret
}

function onCompositionEnd(e: CompositionEvent): void {
  composing = false
  composeEndedAt = Date.now()
  if (!live || !e.data) return
  if (heldByMenu()) {
    // Not sent, so not kept: the box is the CLI's line.
    const data = e.data
    void nextTick(() => deleteLocal(composeAt, composeAt + cpLen(data)))
    return
  }
  send(e.data)
  cliCaret = composeAt + cpLen(e.data)
}

/** Text that reaches the CLI through the terminal's paste path (⌘V,
 *  dropped paths, a saved screenshot's path), at the box's caret. */
function pasteText(pasted: string): void {
  if (!bridge || closed.value || !pasted) return
  if (live) {
    if (heldByMenu()) return
    takeSelection()
    if (!bridge.insertText(pasted)) return
    lastLocalAt = Date.now()
  }
  replaceLocal(pasted)
}

function onPaste(e: ClipboardEvent): void {
  e.preventDefault()
  if (!bridge || closed.value) return
  const pasted = (e.clipboardData?.getData('text/plain') ?? '').replace(/\r\n?/g, '\n')
  if (pasted) {
    pasteText(pasted)
    return
  }
  // A screenshot is pixels with no text: written out and its path pasted,
  // unquoted, as the terminal's ⌘V does (lib/clipboardImage.ts).
  const image = extractClipboardImage(e.clipboardData)
  if (!image) return
  void bridge.saveClipboardImage(image).then((path) => {
    if (path) pasteText(path)
  })
}

/** A drop anywhere on the Formatted view. Files go in as the terminal pastes
 *  them (escaped paths, separated by spaces); a plan or a CLI pane goes to the
 *  terminal's own drop handler, and the box reads the line back after it. */
function drop(e: DragEvent): void {
  if (!bridge || closed.value) return
  const types = e.dataTransfer?.types ?? []
  if (isPlanDrag(types) || types.includes(CLI_CONTEXT_MIME) || types.includes(PANE_ID_MIME)) {
    // The terminal types it into the CLI's line: the box's text goes there first.
    if (!goLive()) return
    moveCli(selection().s)
    const before = readBox()
    // App resolves a plan's path or a pane's output before typing it.
    void bridge.drop(e).then(() => resyncAfter(before, DROP_RESYNC_DELAYS_MS))
    return
  }
  // Read now: the DataTransfer is unreadable once this handler awaits.
  const dropped = extractDropPaths(e)
  if (!dropped.length) return
  void stabilizeDroppedPaths(dropped).then((paths) => pasteText(paths.map(escapeDraggedPath).join(' ')))
}

defineExpose({ drop, canSend, sendNow })

// Text that reaches the CLI's line from elsewhere while this view is open —
// dictation types into the terminal — shows up here too.
let poll: ReturnType<typeof setInterval> | undefined
/** The view is gone: a send under way stops. */
let gone = false
function pollDraft(): void {
  if (!bridge) return
  // Given back by a send of the view before this one.
  if (!text.value && !sending && takeKept()) return
  const draft = bridge.draftText()
  if (draft === lastDraft) return
  lastDraft = draft
  if (composing || sending || inCli || Date.now() - lastLocalAt < LOCAL_QUIET_MS) return
  const line = seedDraft(agentKey.value, bridge.readVisibleScreen(), draft)
  if (!live && text.value && line) {
    // Dictated while the box held text: the held text follows it in the CLI's
    // line, and the box shows that line.
    const held = text.value
    if (menuUp()) {
      lastDraft = '' // Asked again once it is gone: sent now, the text would go after a line not shown.
      return
    }
    if (!putIn(held)) return
    lastLocalAt = Date.now()
    adopt(line + held)
    return
  }
  if (!live && text.value) return
  adopt(line)
}

/** The text that was in the box when the view last went away. A line written in
 *  the terminal since comes before it, as one dictated under a held text does. */
function takeKept(): boolean {
  const kept = bridge && !text.value && !live && !sending ? richPaneState.draft(bridge.paneId) : null
  if (!kept) return false
  text.value = kept.text
  inCli = kept.inCli
  setCaret(kept.text.length)
  lastDraft = inCli ? bridge!.draftText() : ''
  if (!inCli) pollDraft()
  return true
}

function takeKeyboard(): void {
  if (!waitsForDialog(takeKeyboard, box.value)) box.value?.focus()
}

onMounted(() => {
  if (!bridge) return
  if (!takeKept()) {
    // The line the person was writing in the terminal carries over.
    lastDraft = bridge.draftText()
    adopt(seedDraft(agentKey.value, bridge.readVisibleScreen(), lastDraft))
  }
  poll = setInterval(pollDraft, DRAFT_POLL_MS)
  if (bridge.takesKeyboard?.() !== false) void nextTick(takeKeyboard)
})
// The box emptied while part of a text is in the CLI's line: the box follows
// that line again, as it does whenever the CLI's line holds text.
watch(text, (v) => {
  keepDraft()
  if (v || !inCli) return
  inCli = ''
  const line = readBox()
  if (line) {
    adopt(line)
    return
  }
  // Not read now: the next poll takes the line, and the note says where it is.
  lastDraft = '\0'
  toast(i18n.global.t('pane.rich.input.partly-sent'), { type: 'info' })
})
onBeforeUnmount(() => {
  gone = true
  clearInterval(poll)
})
</script>

<template>
  <div v-if="bridge" class="rich-composer" data-testid="rich-composer">
    <textarea
      ref="box"
      v-model="text"
      class="rich-composer-input"
      data-testid="rich-composer-input"
      rows="1"
      spellcheck="false"
      autocomplete="off"
      :disabled="closed"
      :aria-label="$t('pane.rich.input.label')"
      :placeholder="$t(placeholderKey)"
      @keydown="onKeydown"
      @beforeinput="onBeforeInput"
      @input="onInput"
      @compositionstart="onCompositionStart"
      @compositionend="onCompositionEnd"
      @paste="onPaste"
    ></textarea>
  </div>
</template>

<style scoped>
.rich-composer {
  padding: 12px 0 4px;
  background: var(--bg-base);
}
.rich-composer-input {
  display: block;
  box-sizing: border-box;
  width: 100%;
  max-width: 880px;
  margin: 0 auto;
  /* Room at the bottom for the model chip, which sits inside the box. */
  min-height: 84px;
  max-height: 40vh;
  field-sizing: content;
  resize: none;
  padding: 10px 14px 38px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-tile);
  background: var(--bg-elevated);
  box-shadow: 0 1px 2px color-mix(in srgb, var(--text-primary) 5%, transparent);
  color: var(--text-primary);
  font: inherit;
  font-size: var(--font-md);
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  outline: none;
}
.rich-composer-input:focus {
  border-color: var(--brand-indigo);
  box-shadow: 0 0 0 3px color-mix(in srgb, var(--brand-indigo) 14%, transparent);
}
.rich-composer-input:disabled { opacity: 0.6; cursor: not-allowed; }
.rich-composer-input::placeholder { color: var(--text-secondary); }
</style>
