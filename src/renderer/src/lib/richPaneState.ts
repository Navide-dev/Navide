/**
 * What a pane's Formatted view holds that has to outlive its components: which
 * view the pane shows, and what is written in the box and not sent. Kept by
 * pane id; a pane that takes another's place takes this over (App.vue
 * spawnPane), and it is dropped when the pane is closed.
 *
 * Only text that waits in the box is here. What the CLI's own line holds is the
 * terminal's, which keeps it itself: one text is never in both.
 *
 * Another window of the same CLI (a reload, a pane moved to its own window)
 * gets it from the backend, which keeps a copy with the terminal.
 *
 * Memory only, in both: the text may be anything the person typed, so it is
 * never written to a file or a log, and never leaves this machine.
 */
import { shallowReactive } from 'vue'

export interface BoxDraft {
  text: string
  /** The start of it already in the CLI's line, from a send that stopped part
   *  way (RichComposer's inCli). */
  inCli: string
}

/** `inCli` when it cannot be told what the CLI's line holds: no start of any
 *  text, so the next send is held. */
export const UNSURE = '\0'

const formatted = new Set<string>()
const drafts = new Map<string, BoxDraft>()
/** The sends on their way, with the text each is putting in line by line. */
const sending = new Map<string, string>()
/** When the person last wrote in the box. Not a key at the terminal: the CLI's
 *  own line is as empty as before, and must still read so. */
const writtenAt = new Map<string, number>()
/** Which panes have a draft. Apart from the texts, so that a keystroke does not
 *  recompute what only asks whether there is one. */
const holding = shallowReactive(new Set<string>())
const changed = new Map<string, () => void>()

function setDraft(paneId: string, draft: BoxDraft | null): void {
  if (draft?.text) {
    drafts.set(paneId, draft)
    holding.add(paneId)
  } else {
    drafts.delete(paneId)
    holding.delete(paneId)
  }
  changed.get(paneId)?.()
}

export const richPaneState = {
  showsFormatted: (paneId: string): boolean => formatted.has(paneId),
  setFormatted(paneId: string, on: boolean): void {
    if (on) formatted.add(paneId)
    else formatted.delete(paneId)
    changed.get(paneId)?.()
  },
  /** The pane's own view hears of every change, until it goes away. A pane that
   *  is closed or replaced is none: what it held went with its CLI. */
  onChange(paneId: string, hear: () => void): () => void {
    changed.set(paneId, hear)
    return () => {
      if (changed.get(paneId) === hear) changed.delete(paneId)
    }
  },

  draft: (paneId: string): BoxDraft | null => drafts.get(paneId) ?? null,
  setDraft,
  /** Whether text the person wrote waits in the box (blank lines are not). */
  holdsDraft: (paneId: string): boolean => holding.has(paneId) && !!drafts.get(paneId)?.text.trim(),
  /** Part of the box's text is in the CLI's line as well. */
  partInCli: (paneId: string): boolean => !!drafts.get(paneId)?.inCli,

  /** A send is on its way into the CLI's line: neither place has all of it.
   *  `lines`: the text, when it goes in line by line. */
  setSending(paneId: string, on: boolean, lines = ''): void {
    if (on) sending.set(paneId, lines)
    else sending.delete(paneId)
    changed.get(paneId)?.()
  },
  /** What another window is to find in the box if this one goes away now. Of a
   *  text going in line by line, all: its last lines are nowhere else yet. */
  forNextWindow(paneId: string): BoxDraft | null {
    const draft = drafts.get(paneId) ?? null
    const lines = sending.get(paneId)
    return lines ? { text: draft ? `${lines}\n${draft.text}` : lines, inCli: UNSURE } : draft
  },

  noteWriting: (paneId: string): void => void writtenAt.set(paneId, Date.now()),
  writtenAt: (paneId: string): number => writtenAt.get(paneId) ?? 0,
  /** The person is at the box: a send on its way, or a key within `withinMs`. */
  writing: (paneId: string, withinMs: number): boolean => sending.has(paneId) || Date.now() - (writtenAt.get(paneId) ?? 0) < withinMs,

  /** `newId` takes the place of `oldId`, on a CLI of its own whose line is
   *  empty: a text that was partly in the old one's is whole in the box. */
  move(oldId: string, newId: string): void {
    if (oldId === newId) return
    if (formatted.has(oldId)) formatted.add(newId)
    const draft = drafts.get(oldId)
    if (draft) setDraft(newId, { text: draft.text, inCli: '' })
    this.forget(oldId)
  },
  forget(paneId: string): void {
    changed.delete(paneId)
    formatted.delete(paneId)
    sending.delete(paneId)
    writtenAt.delete(paneId)
    setDraft(paneId, null)
  },
}
