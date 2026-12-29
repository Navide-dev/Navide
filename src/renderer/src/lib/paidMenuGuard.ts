/**
 * Before Navide types into a pane, and before each Enter: could what is on
 * screen be a menu that spends the user's money? `terminalPaidMenu` reads the
 * screen, the same file the plugin panel uses. This keeps, per pane, what was
 * left for the user: the text still in the box, so it is not typed twice, and
 * the screen it was left on, which is not tried again until it changes.
 */
import { screenShowsPaidMenu } from './paneAnswerKeys'
import { boxHolds, boxMayHold, boxTakesEnter, boxUnchanged, claudeBoxEmpty, claudeBoxOverflows, claudeTakesEnter, cursorOverBox, endsOnPaidMenu, enterCanSpend, pasteCanSpend } from './terminalPaidMenu'

/** What an AI dock asks before its paste, and with `sent` before its Enter. */
export function paidMenuHoldsKeys(screen: string, sent?: { text: string; before: string; agentKey: string }): boolean {
  return screenShowsPaidMenu(screen)
    || (sent ? enterCanSpend(screen, sent.text, sent.before, sent.agentKey) : pasteCanSpend(screen, '', false))
}

/** What an AI dock asks of a text it left in the box: whether it can still be
 *  there, and whether the user's Enter on this screen sent it. */
export const leftInBox = { mayHold: boxMayHold, takesEnter: boxTakesEnter }

/** How often an Enter that waits for its text looks. */
const LOOK_MS = 200

/** Pastes `text` into a CLI just started and submits it once it is seen in the
 *  box. `screens`: as createPaidMenuGuard takes them. 'left': it went in and no
 *  Enter was pressed, so it is the user's to send. */
export async function pasteThenEnter(term: { screens(): string[]; paste(text: string): boolean; enter(): boolean }, text: string, agentKey: string): Promise<'sent' | 'left' | 'not-pasted'> {
  const before = term.screens()[0] ?? ''
  const onMenu = (): boolean => term.screens().some((screen) => paidMenuHoldsKeys(screen))
  if (onMenu() || !term.paste(text)) return 'not-pasted'
  for (let looks = 0; looks <= 30; looks++) {
    await new Promise((r) => setTimeout(r, looks ? LOOK_MS : 300))
    if (!onMenu() && !paidMenuHoldsKeys(term.screens()[0] ?? '', { text, before, agentKey })) return term.enter() ? 'sent' : 'left'
  }
  return 'left'
}

/** `drawn`: the screen when the text was given up on; `tried`: the one its Enter was last tried on;
 *  `typedAt`: right before it was typed, 0 when that is not known. */
interface Left { text: string; before: string; screen: string; at: number; typedAt: number; drawn: string; tried: string }

/** `screens`: what a pane shows, first as it is, then taller when it is too low
 *  for a whole menu; `scrolled`: with more of what went over its top. `onLeft`: told once for a text, however often it is tried;
 *  `saying`: that is still up, and the user has not closed it; `onDone`: one was submitted since.
 *  `turnSince`: its CLI started a turn after that time; `keysSince`: the user pressed a key there after it;
 *  `takenBack`: its CLI ran before this window had it, so what is in its box can be anyone's;
 *  `quiet`: no turn runs in it and nothing is being typed there;
 *  `said`: what its last turns said and printed, by its CLI's own log. */
export function createPaidMenuGuard(deps: {
  screens: (paneId: string) => string[]
  agentKey: (paneId: string) => string
  scrolled?: (paneId: string) => string
  onLeft: (paneId: string) => void
  saying?: (paneId: string) => boolean
  onDone?: (paneId: string) => void
  turnSince?: (paneId: string, at: number) => boolean
  keysSince?: (paneId: string, at: number) => boolean
  takenBack?: (paneId: string) => boolean
  quiet?: (paneId: string) => boolean
  said?: (paneId: string) => string[]
}) {
  const left = new Map<string, Left>()
  const told = new Map<string, string>()
  const shown = (paneId: string): string => deps.screens(paneId)[0] ?? ''
  // The log can come after the turn's end: the same screen is then tried once more.
  const heard = (paneId: string, screen: string): string => `${screen}\0${deps.said?.(paneId).join('').length ?? 0}`
  /** `text`: typed at `typedAt` while `before` was on screen and not submitted; nothing when it was not typed. */
  const leave = (paneId: string, text = '', before = '', typedAt = 0): void => {
    const was = left.get(paneId)
    left.set(paneId, { text: text || (was?.text ?? ''), before: text ? before : (was?.before ?? ''), screen: shown(paneId), at: text || !was ? Date.now() : was.at,
      // Held once more, it was not typed again.
      typedAt: text && was?.text !== text ? typedAt : (was?.typedAt ?? 0),
      drawn: text ? shown(paneId) : (was?.drawn ?? ''), tried: was?.tried ?? '' })
    if (was || (told.get(paneId) === text && deps.saying?.(paneId) !== false)) return
    told.set(paneId, text)
    deps.onLeft(paneId)
  }
  /** `text`, left in the box, is still there and the reply it was held for is over. */
  const settled = (paneId: string, text: string): boolean => {
    const was = left.get(paneId)
    if (!was?.text || was.text !== text || !deps.quiet?.(paneId)) return false
    return boxHolds(shown(paneId), text) || (!deps.turnSince?.(paneId, was.at) && boxUnchanged(shown(paneId), was.before, was.drawn))
      // A low pane shows only the end of it, told as for the first Enter. The user can have changed what is out of view.
      || (deps.agentKey(paneId) === 'claude' && !!deps.keysSince && !deps.keysSince(paneId, was.typedAt)
        // In a pane taken back it can have gone in behind words nobody here typed.
        && (!deps.takenBack?.(paneId) || claudeBoxEmpty(was.before)) && !enterIsTheirs(paneId, text, was.before))
  }
  const enterIsTheirs = (paneId: string, text: string, before = ''): boolean => {
    // Claude shows whose the keys are: only the box says it, whatever is said over it.
    if (deps.agentKey(paneId) === 'claude') return !claudeTakesEnter(shown(paneId), text, before, deps.scrolled?.(paneId) || deps.screens(paneId)[1])
    const calm = settled(paneId, text)
    return deps.screens(paneId).some((screen) => enterCanSpend(screen, text, before, deps.agentKey(paneId), calm, deps.said?.(paneId)))
  }
  return {
    leave,
    settled,
    /** `text` does not go in now, and the pane is left to the user. `pastes`: its CLI takes a paste whole. */
    typingIsTheirs(paneId: string, pastes: boolean, text = ''): boolean {
      const was = left.get(paneId)
      if (was && deps.quiet?.(paneId)) was.tried = heard(paneId, was.screen)
      // Not known what it is, and too long to be read: another text would go in behind it.
      if (!was?.text && deps.agentKey(paneId) === 'claude' && deps.takenBack?.(paneId) && claudeBoxOverflows(shown(paneId), deps.scrolled?.(paneId))) {
        leave(paneId)
        return true
      }
      if (was && settled(paneId, text) && !enterIsTheirs(paneId, text, was.before)) return false
      // What was left can still be there, in words of the CLI's own too.
      const still = (screen: string): boolean => !!was?.text && !boxHolds(screen, was.text)
        && boxMayHold(screen, { text: was.text, before: was.before, after: was.screen, emptied: deps.turnSince?.(paneId, was.at) ? was.screen : '' })
      if (!deps.screens(paneId).some((screen) => pasteCanSpend(screen, was?.text ?? '', pastes) || still(screen)) && !(deps.agentKey(paneId) === 'claude' && cursorOverBox(shown(paneId)))) return false
      leave(paneId)
      return true
    },
    /** `text`, typed while `before` was on screen, is the user's to submit. */
    enterIsTheirs,
    /** Looks until `text` is seen, for `ms` at most: a CLI can be slow to draw it. */
    async seen(paneId: string, text: string, before: string, ms: number, opts: { sleep: (ms: number) => Promise<unknown>; stop: () => boolean }): Promise<void> {
      for (let looks = 0; looks < ms / LOOK_MS && !opts.stop() && enterIsTheirs(paneId, text, before); looks++) await opts.sleep(LOOK_MS)
    },
    /** Keys that clear `text` out of the box do not go in now. */
    clearingIsTheirs: (paneId: string, text: string): boolean => deps.screens(paneId).some((screen) => endsOnPaidMenu(screen, text)),
    /** Nothing changed on screen since the pane was left to the user, and the
     *  text there cannot be submitted now that its CLI is quiet: tried once a screen
     *  and what is heard of its turn. */
    waits(paneId: string): boolean {
      const was = left.get(paneId)
      if (!was || was.screen !== shown(paneId)) return false
      return was.tried === heard(paneId, was.screen) || !settled(paneId, was.text) || enterIsTheirs(paneId, was.text, was.before)
    },
    /** The text left in the box, what was on screen before it, and whether the box still holds it. */
    leftText(paneId: string): { text: string; before: string; at: number; held: boolean } | null {
      const was = left.get(paneId)
      return was?.text ? { text: was.text, before: was.before, at: was.at, held: boxHolds(shown(paneId), was.text) } : null
    },
    /** What was left is no longer in the box. */
    gone: (paneId: string): void => { left.delete(paneId) },
    /** A text was submitted. */
    done: (paneId: string): void => {
      left.delete(paneId)
      if (told.delete(paneId)) deps.onDone?.(paneId)
    },
  }
}
