/** A pane that starts, reattaches or is replaced takes the keyboard on its own.
 *  While a dialog covers the panes that would send the user's next key — an
 *  Enter meant for the dialog — into a CLI they cannot see, which may be sitting
 *  on a permission prompt. The claim waits until the dialog is gone instead. */

const COVERS = '[aria-modal="true"], .nv-modal-overlay, .stall-overlay, .exp-prompt-overlay, .welcome-overlay'
const RECHECK_MS = 100

/** v-show keeps a closed dialog in the document, hidden by an inline style. */
export function dialogCoversPanes(): boolean {
  return Array.from(document.querySelectorAll(COVERS)).some((el) => !el.closest('[style*="display: none"]'))
}

type Focus = () => void

let held: Focus | null = null
let yielded: { from: HTMLElement; pane: Focus | undefined } | null = null
const waiting: { take: () => void; el: Element }[] = []
let timer: ReturnType<typeof setInterval> | null = null
let selectedPane: () => Focus | undefined = () => undefined

/** Which pane gets the keyboard once the dialog closes: the one the user has
 *  selected, not whichever of several restarted panes came up last. */
export function setSelectedPaneFocus(get: () => Focus | undefined): void {
  selectedPane = get
}

/** `el`: where the terminal sits. One inside a dialog is part of it, not covered. */
export function claimAutoFocus(focus: Focus, el?: Element | null): void {
  if (el?.closest(COVERS) || !dialogCoversPanes()) { focus(); return }
  held = focus
  watchForClose()
}

/** For a card or box inside a pane that takes the keyboard as it appears: true
 *  while a dialog covers it, and `take` runs once that has closed, unless the
 *  keyboard is then outside `el`'s pane. */
export function waitsForDialog(take: () => void, el: Element | null): boolean {
  if (!el || !dialogCoversPanes()) return false
  waiting.push({ take, el })
  watchForClose()
  return true
}

/** For a dialog that has just opened over a pane being typed in: take the
 *  keyboard out of the pane, whatever in it has it, and give it back there once
 *  the dialog closes. */
export function yieldPaneFocus(): void {
  const from = document.activeElement
  if (!(from instanceof HTMLElement) || !from.closest('[data-pane-id]')) return
  from.blur()
  yielded = { from, pane: selectedPane() }
  claimAutoFocus(() => from.focus())
}

function watchForClose(): void {
  timer ??= setInterval(() => {
    if (dialogCoversPanes()) return
    clearInterval(timer!)
    timer = null
    giveBack()
    for (const { take, el } of waiting.splice(0)) {
      if (el.isConnected && (keyboardIsNowhere() || el.closest('[data-pane-id]')?.contains(document.activeElement))) take()
    }
  }, RECHECK_MS)
}

function giveBack(): void {
  const last = held
  const back = yielded
  held = yielded = null
  // The user, or the dialog as it closed, already put the keyboard somewhere.
  if (!last || !keyboardIsNowhere()) return
  const pane = selectedPane()
  if (back?.from.isConnected && back.pane === pane) back.from.focus()
  else (pane ?? last)()
}

function keyboardIsNowhere(): boolean {
  return !document.activeElement || document.activeElement === document.body
}
