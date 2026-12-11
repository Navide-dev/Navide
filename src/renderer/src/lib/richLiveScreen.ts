/**
 * How the Formatted view's live screen strip presents the pane's screen —
 * the part a CLI's log never carries (spinners, slash-command output, TUI
 * menus such as /model, error screens).
 *
 * Today every screen is shown as its raw text. A presenter that recognizes a
 * screen (one vendor's model picker, an error box) can later turn it into a
 * structured view by registering here; the strip renders the kind it is given
 * and falls back to raw for any screen no presenter claims, so the raw text is
 * always the floor and nothing on screen is ever hidden.
 */

import { reactive } from 'vue'

export interface RawScreenView {
  kind: 'raw'
  text: string
}

/** A recognized screen. `text` is still the raw screen, for copy and fallback. */
export interface StructuredScreenView {
  kind: string
  text: string
  data?: unknown
}

export type LiveScreenView = RawScreenView | StructuredScreenView

/** Returns a view for a screen it recognizes, null for any other. */
export type LiveScreenPresenter = (screen: string, agentKey: string) => LiveScreenView | null

const presenters: LiveScreenPresenter[] = []

/** Add a presenter, tried before those added earlier; returns its removal. */
export function registerLiveScreenPresenter(presenter: LiveScreenPresenter): () => void {
  presenters.unshift(presenter)
  return () => {
    const at = presenters.indexOf(presenter)
    if (at >= 0) presenters.splice(at, 1)
  }
}

/** The screen without trailing spaces on each row or blank rows at either end. */
export function trimScreen(screen: string): string {
  return screen
    .split('\n')
    .map((row) => row.replace(/\s+$/, ''))
    .join('\n')
    .replace(/^\n+|\n+$/g, '')
}

/** The view for this screen: the first presenter that claims it, else raw. */
export function presentLiveScreen(screen: string, agentKey: string): LiveScreenView {
  const text = trimScreen(screen)
  for (const presenter of presenters) {
    try {
      const view = presenter(text, agentKey)
      if (view) return view
    } catch {
      /* a broken presenter never hides the screen: try the next, then raw */
    }
  }
  return { kind: 'raw', text }
}

// Panes whose screen another part of the dock already shows raw (the prompt
// card, when it cannot read a prompt's options), with how many claims each.
const shownElsewhere = reactive(new Map<string, number>())

/** Another dock part shows this pane's screen raw: the strip folds to its bar
 *  so the same text is not shown twice. Returns the release; call it once. */
export function claimLiveScreen(paneId: string): () => void {
  shownElsewhere.set(paneId, (shownElsewhere.get(paneId) ?? 0) + 1)
  let released = false
  return () => {
    if (released) return
    released = true
    const left = (shownElsewhere.get(paneId) ?? 1) - 1
    if (left > 0) shownElsewhere.set(paneId, left)
    else shownElsewhere.delete(paneId)
  }
}

/** Whether a claimLiveScreen for this pane is held (reactive). */
export function liveScreenShownElsewhere(paneId: string): boolean {
  return (shownElsewhere.get(paneId) ?? 0) > 0
}

/** Box-drawing frame characters, as CLIs draw their input box and panels. */
const FRAME = /[\u2500-\u257f]/g
/** The CLI's own input line ("> ", "❯ "). */
const INPUT_ROW = /^[>❯›](\s|$)/
/** The CLI's own footer rows: key hints and tips. */
const HINT_ROW = /^(esc to (cancel|exit)\b|\? for shortcuts|(└\s*)?tip:)/i
/** The CLI's spinner line ("✻ Thinking… (3s · esc to interrupt)"): the card
 *  shows its own elapsed time. */
const SPINNER_ROW = /^\S\s+\S[^(]*…\s*\(\d+s\b/

/** The screen without the frames a CLI draws around its panels and prompts:
 *  each row's own edge marks stripped, frame-only rows left blank. Rows keep
 *  their place, so the menu readers see the prompt's own text. */
export function unframeScreen(screen: string): string {
  return screen
    .split('\n')
    .map((row) => row.replace(/^\s*[│┃║]\s?/, '').replace(/\s?[│┃║]\s*$/, '').replace(/\s+$/, ''))
    .map((row) => (row.replace(FRAME, '').trim() ? row : ''))
    .join('\n')
}

/** The CLI's own empty input line ("> " with nothing typed). */
export const EMPTY_INPUT_ROW = /^\s*[>❯›]\s*$/

/** The latest `max` lines of a working CLI's screen for the progress card:
 *  above the CLI's own input area (the view has its own input box), without
 *  frame-only, blank, empty-input, key-hint, tip or spinner rows, a row's own frame edges stripped, and
 *  a status line's padding cut to two spaces. */
export function progressLines(screen: string, max: number): string[] {
  const rows = unframeScreen(screen).split('\n')
  const content = (text: string) =>
    !!text.trim() && !HINT_ROW.test(text.trim()) && !SPINNER_ROW.test(text.trim()) && !EMPTY_INPUT_ROW.test(text)
  // An input line with only footer rows under it is the CLI's input area; one
  // with output under it is a turn's echoed prompt.
  let end = rows.length
  for (let i = rows.length - 1; i >= 0; i--) {
    if (!INPUT_ROW.test(rows[i].trim())) continue
    if (!rows.slice(i + 1).some(content)) end = i
    break
  }
  return rows
    .slice(0, end)
    .filter(content)
    .map((text) => text.replace(/(\S) {3,}(?=\S)/g, '$1  '))
    .slice(-max)
}
