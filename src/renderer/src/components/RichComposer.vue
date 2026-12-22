<script setup lang="ts">
// The Formatted view's input box. Typing here is typing in the terminal: each
// key goes to the CLI through paneInputKey as the bytes the terminal sends for
// it, and the box keeps a local echo of the CLI's input line so the person
// sees what they wrote (lib/richComposerKeys.ts). Nothing here has a way to
// the CLI of its own.
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { CLI_CONTEXT_MIME, PANE_ID_MIME } from '@navide/terminal'
import { paneInputKey } from '../composables/usePaneInputBridge'
import { escapeDraggedPath, extractDropPaths, stabilizeDroppedPaths } from '../lib/drop'
import { isPlanDrag } from '../lib/planDrag'
import { extractClipboardImage } from '../platform/terminal/lib/clipboardImage'
import {
  caretMoveKeys,
  codePointIndex,
  composerKeyAction,
  readComposerBox,
  seedDraft,
} from '../lib/richComposerKeys'

const bridge = inject(paneInputKey, null)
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

/** ms after a CLI-decided key before its input line is read back. */
const RESYNC_DELAYS_MS = [120, 400]
const DROP_RESYNC_DELAYS_MS = [300, 1000, 2500]
const DRAFT_POLL_MS = 500
const LOCAL_QUIET_MS = 1000

const cpLen = (s: string): number => Array.from(s).length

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
  text.value = line
  cliCaret = cpLen(line)
  setCaret(line.length)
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
  send('\r')
  adopt('')
}

const canSend = computed(() => !!bridge && !closed.value && !!text.value.trim())
function sendNow(): void {
  if (!canSend.value) return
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
  e.preventDefault()
  e.stopPropagation()
  switch (action.kind) {
    case 'submit':
      if (Date.now() - composeEndedAt < 50) return
      submit()
      return
    case 'newline':
      takeSelection()
      bridge.typeNewline()
      lastLocalAt = Date.now()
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
  // Every other edit is applied by hand, so the CLI gets the same one; one the
  // CLI has no key for (drop, undo, autocorrect) is not made at all.
  e.preventDefault()
  if (!bridge || closed.value) return
  if (e.inputType === 'insertText' && e.data) {
    takeSelection()
    send(e.data)
    replaceLocal(e.data)
  } else if (e.inputType === 'deleteByCut') {
    takeSelection()
    replaceLocal('')
  }
}

function onCompositionStart(): void {
  composing = true
  // The composition replaces the selection: delete it in the CLI now.
  takeSelection()
  composeAt = cliCaret
}

function onCompositionEnd(e: CompositionEvent): void {
  composing = false
  composeEndedAt = Date.now()
  if (e.data) {
    send(e.data)
    cliCaret = composeAt + cpLen(e.data)
  }
}

/** Text that reaches the CLI through the terminal's paste path (⌘V,
 *  dropped paths, a saved screenshot's path), at the box's caret. */
function pasteText(pasted: string): void {
  if (!bridge || closed.value || !pasted) return
  takeSelection()
  if (!bridge.insertText(pasted)) return
  lastLocalAt = Date.now()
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
function pollDraft(): void {
  if (!bridge) return
  const draft = bridge.draftText()
  if (draft === lastDraft) return
  lastDraft = draft
  if (composing || Date.now() - lastLocalAt < LOCAL_QUIET_MS) return
  adopt(seedDraft(agentKey.value, bridge.readVisibleScreen(), draft))
}

onMounted(() => {
  if (!bridge) return
  // The line the person was writing in the terminal carries over.
  lastDraft = bridge.draftText()
  adopt(seedDraft(agentKey.value, bridge.readVisibleScreen(), lastDraft))
  poll = setInterval(pollDraft, DRAFT_POLL_MS)
  void nextTick(() => box.value?.focus())
})
onBeforeUnmount(() => clearInterval(poll))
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
