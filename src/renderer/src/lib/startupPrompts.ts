/**
 * startupPrompts.ts
 *
 * What a new pane's CLI is stopped on before its first turn, and whether
 * Navide may answer it on its own. A kickoff that types the task into such a
 * prompt either answers it with the task's Enter or is swallowed by it, so
 * kickoffRequestedPane asks here first.
 *
 * Read off the RENDERED, whitespace-collapsed screen and anchored on the
 * dialog's live footer, so a transcript that merely quotes a prompt is never
 * taken for one.
 *
 * ALLOWLIST — the only prompts Navide answers by itself. Each names the exact
 * prompt, the condition on what it asks about, and why answering is the user's
 * own choice already:
 *
 * | rule | prompt | answered only when | why |
 * |---|---|---|---|
 * | `workspace-trust.own-workspace` | A CLI's workspace trust dialog at launch (Claude Code "Accessing workspace: <dir> … Yes, I trust this folder", Codex "Trust this folder?", "Do you trust the contents of this directory?"), answered on its trust option: Claude Code's is selected by reading where the cursor is and moving it there first (2.1.329 draws "No, exit" first with the cursor on it), never answered when the cursor cannot be read; Antigravity's ("Accessing workspace: <dir> … Do you trust the contents of this project?") with Enter only while the cursor is read on "Yes, I trust this folder", never moved; any other vendor's with Enter on its default (trust) option | the dialog names `<dir>` and it is exactly the pane's own workspace (`workspace`), the folder the user opened; not a parent, not a folder inside it | The user opened that workspace in Navide and asked for a pane in it; any other folder, or a dialog that names none, is theirs to judge. Vendors with a trust watcher of their own (`startupTrust`, Grok) are left to it. |
 * | `claude.add-dir.navide-skills-view` | Claude Code's "Adding a new directory: <dir> … This session hasn't worked here before" (No, exit / Yes, add it) | `<dir>` is one of the directories Navide itself handed this pane with `--add-dir` (the spawn reports them as `navide_dirs`) AND it is Navide's managed-skills view (`…/runtime/skills-views/claude`) | Navide built that folder out of the skills the user enabled for Claude and added it to the pane itself; "Yes, add it" holds for this session only and writes nothing. It is the folder the convenience feature claude.skills-trust pre-trusts; this covers a spawn where that record could not be written (lock held, feature off). |
 *
 * Apart from these, Enter goes only to an informational launch screen that
 * grants nothing (CONTINUE_NOTICES below, each matched whole for its vendor).
 *
 * Everything else is left to a person or to the caller's cli_answer_prompt:
 * any other folder (for an add-dir prompt the pane's workspace included — a
 * folder Claude asks to add is not the one the user opened), a prompt this
 * module does not know,
 * and any prompt whose text speaks of signing in, accounts, keys, billing,
 * deleting or permissions, whatever rule it might otherwise match.
 *
 * App.vue's dismissStartupDialog answers a workspace trust dialog through
 * decideStartupPrompt and answerStartupPrompt too, so the dialog has one
 * answerer, and Grok's folder trust stays with startupTrust.ts.
 */

import { AGENT_SPECS } from '@navide/plugin-shell'

import { readAccountMismatch } from './accountMismatch'

export const ADD_DIR_OPTIONS = ['No, exit', 'Yes, add it'] as const
export const CLAUDE_TRUST_YES = 'Yes, I trust this folder'

export interface StartupPrompt {
  /** Which known prompt this is. */
  kind: 'claude.add-dir' | 'workspace-trust' | 'claude.session-other-account'
  /** The folder it asks about, as drawn (a wrapped path rejoined). '' for a
   *  workspace trust dialog: which folder it names is decided against the
   *  workspace (namesFolder, claudeTrustNamesFolder), not read off the screen. */
  folder: string
  /** The prompt's text, whitespace-collapsed, folder included. */
  prompt: string
  options: string[]
  /** The option the cursor is on, or '' when none is marked. */
  cursorOn: string
  /** A trust dialog whose menu order is not fixed (Claude Code): it is
   *  answered only by reading the cursor and moving it, never by Enter alone. */
  readCursor?: boolean
  /** Enter only while the cursor is on the trust option; it is never moved. */
  fixedCursor?: boolean
  /** The rows between an Antigravity trust dialog's title and its question,
   *  title drawn as spaces: they have to be the folder, whole. '' for none. */
  folderRows?: string
  /** The rendered screen a workspace trust dialog was read off, row breaks
   *  kept, and the pane's width then (0 when not known): the folder it names
   *  is read off the rows exactly (namesFolder, claudeTrustNamesFolder). */
  screen?: string
  cols?: number
}

export type StartupPromptDecision =
  | {
      action: 'auto'
      rule: string
      /** Why this answer is safe, for the diagnostics record. */
      why: string
      /** The option the answer selects. */
      choose: string
    }
  | { action: 'block'; why: string }

const DOWN = '\x1b[B'
const BOX = /[─-╿]/g
const collapse = (screen: string): string => screen.replace(BOX, ' ').replace(/\s+/g, ' ').trim()
const noSpace = (path: string): string => path.replace(/\s+/g, '').replace(/\\/g, '/').replace(/(.)\/+$/, '$1')

// A narrow pane wraps the dialog's own text, mid-word too ("Yes, I trust this
// f" / "older"), and collapse() turns each break into a space, so a fixed
// phrase is matched with an optional space between any two of its characters.
const escapeRe = (text: string): string => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
const loose = (phrase: string): string => [...phrase.replace(/ /g, '')].map(escapeRe).join(' ?')
const squash = (text: string): string => text.replace(/\s+/g, '')
const FOOTER = loose('Enter to confirm · Esc to cancel').replace(/E/g, '[Ee]')

// Claude Code 2.1.329's dialog (verified against the installed binary and a
// live render). The body between the question and the menu differs with the
// window height, so it is skipped; the folder is everything between the title
// and the first sentence, which a wrapped path splits with a line break.
const CLAUDE_ADD_DIR = new RegExp(
  `${loose('Adding a new directory:')} (.+?) ${loose("This session hasn't worked here before.")} ?`
    + `${loose('Is this a directory you created or one you trust?')}(.{0,1200}?)`
    + ` ?(❯ ?)?${loose(ADD_DIR_OPTIONS[0])} ?(❯ ?)?${loose(ADD_DIR_OPTIONS[1])} ?${FOOTER}(.{0,200})$`,
)

// A CLI asking at launch whether to trust the folder it runs in. The menu and
// wording differ by vendor and version; the question does not.
const WORKSPACE_TRUST = ['Do you trust the contents', 'Trust the contents of this', 'Trust this folder']
  .map((phrase) => new RegExp(loose(phrase), 'i'))

// Where Claude Code's trust dialog starts: the folder it names is read from
// here on, so a path in the scrollback above it is never taken for it.
const CLAUDE_TRUST_TITLE = new RegExp(loose('Accessing workspace:'), 'g')

// Claude Code's trust menu, in either order: 2.1.329 draws "No, exit" first
// with the cursor on it and no numbers (cancelFirst, focus "cancel"); older
// builds drew "1. Yes, I trust this folder" first with the cursor on it.
const CLAUDE_TRUST_OPTIONS = [CLAUDE_TRUST_YES, 'No, exit']
const CLAUDE_TRUST_OPTION = `(${CLAUDE_TRUST_OPTIONS.map(loose).join('|')})`
// After a trust menu's footer: the CLI's own status line at most. A menu
// cursor, an agent's bullet or a tool result there is later output, so the
// dialog is scrollback.
const OUTPUT_MARKS = '❯›⏺⎿●'
const TRUST_TAIL = `[^${OUTPUT_MARKS}]{0,200}`
const CLAUDE_TRUST_MENU = new RegExp(
  `(❯ ?)?(?:\\d ?\\. ?)?${CLAUDE_TRUST_OPTION} ?(❯ ?)?(?:\\d ?\\. ?)?${CLAUDE_TRUST_OPTION} ?`
    + `(?:${FOOTER}(${TRUST_TAIL}))?$`,
)
// Any other vendor's trust menu (Codex: "› 1. Trust and continue / 2. Open
// restricted"): two to nine numbered rows, the cursor on one when it can be
// read, at the very bottom of the screen, a footer at most after them. Read
// row by row from the bottom (numberedTrustMenuAt), not as one pattern: a
// pattern with a repeated row inside backtracks exponentially on a long
// numbered list that is not a menu.
const OUTPUT_MARK = new RegExp(`[${OUTPUT_MARKS}]`)
const TRUST_MENU_END = new RegExp(`(?:${FOOTER}|${loose('Press enter to continue')})${TRUST_TAIL}$`)
const NUMBERED_ROW = new RegExp(`(?:[❯›>] ?)?\\d ?\\. ?(?=[^\\s${OUTPUT_MARKS}])`, 'g')
const NUMBERED_ROW_TEXT = 121
const NUMBERED_MENU_ROWS = 9
// How far above its menu the trust question may be: the dialog's own body.
const TRUST_QUESTION_REACH = 600
/** A menu option as read (a wrapped one has spaces in it), by its own name. */
const trustOption = (read: string): string => CLAUDE_TRUST_OPTIONS.find((o) => squash(o) === squash(read)) ?? read

const HOME = /^(?:\/Users\/[^/]+|\/home\/[^/]+|\/root|[A-Za-z]:[\\/]Users[\\/][^\\/]+)(?=$|[\\/])/

// A path is read off the rendered rows exactly: every character, every space.
// A row break may fall inside it only where a terminal wrap put it, which is
// where its row is full to the pane's width (`cols`); a wrap adds or drops no
// character there. A break anywhere else, a continuation row that starts with
// padding (Claude Code's Ink draws one, and a dropped space there cannot be
// told from none), or a width that is not known, leaves the path unread —
// except Claude Code's trust dialog naming the pane's own launch folder, read
// by inkBlockNames.

/** The rendered rows, frame drawn as spaces, trailing blanks cut (as
 *  readScreenTail reads them), joined with '\n'. */
const screenRows = (screen: string): string =>
  screen.replace(/\r/g, '').split('\n').map((row) => row.replace(BOX, ' ').replace(/\s+$/, '')).join('\n')

/** The length of the row in `text` that ends at index `end`. */
const rowLength = (text: string, end: number): number => end - (text.lastIndexOf('\n', end - 1) + 1)

/** Whether every row break in text[start, end) ends a row full to `cols`, and
 *  the row after it goes on at its first column: a space there may be padding
 *  (Ink's) as well as the folder's own. */
function wrapsOnly(text: string, start: number, end: number, cols: number): boolean {
  for (let i = text.indexOf('\n', start); i !== -1 && i < end; i = text.indexOf('\n', i + 1)) {
    if (!cols || rowLength(text, i) !== cols || /\s/.test(text[i + 1] ?? '')) return false
  }
  return true
}

/** `folder` as a regex source, home drawn as `~` too: a row break may fall
 *  between any two characters (wrapsOnly then checks it). On Windows either
 *  slash is a separator; on POSIX only '/', a backslash being a name's own. */
function pathSpellings(target: string): string {
  const sep = /^[A-Za-z]:/.test(target) ? '[\\\\/]' : '/'
  const pattern = (path: string): string => [...path]
    .map((ch) => (ch === '/' || ch === '\\' ? sep : escapeRe(ch)))
    .join('\\n?')
  const spellings = [pattern(target)]
  const home = HOME.exec(target)
  if (home) spellings.push('~' + (target.length > home[0].length ? '\\n?' + pattern(target.slice(home[0].length)) : ''))
  return spellings.join('|')
}

const absolute = (folder: string): string => {
  const target = folder.trim().replace(/(.)[\\/]+$/, '$1')
  return /^(?:\/|[A-Za-z]:[\\/])/.test(target) ? target : ''
}

const PATH_PUNCT = `'")],;:?!`

/** Whether a path read up to `at` ends there for sure: the end of the screen,
 *  a space on the same row (not one before a separator), or a row break where
 *  its row is not full (no wrap), or a full row followed by a blank row or the
 *  end. A full row with more text below may go on there. */
function endsAt(text: string, at: number, cols: number): boolean {
  if (at >= text.length) return true
  if (text[at] === ' ' || text[at] === '\t') return !/^[ \t][\\/]/.test(text.slice(at, at + 2))
  if (text[at] === '\n') return (cols > 0 && rowLength(text, at) < cols) || /^\n(?:\n|$)/.test(text.slice(at, at + 2))
  return false
}

/** Whether the path read up to `end` is the whole path: punctuation ends it
 *  only before a sure end (a folder name may hold it: "wn,old"), a trailing
 *  separator only before the end of the screen or such punctuation. */
function pathEnds(text: string, end: number, cols: number): boolean {
  const ch = text[end] ?? ''
  if (ch === '/' || ch === '\\') {
    const next = text[end + 1] ?? ''
    return next === '' || (PATH_PUNCT.includes(next) && endsAt(text, end + 2, cols))
  }
  if (ch && PATH_PUNCT.includes(ch)) return endsAt(text, end + 1, cols)
  return endsAt(text, end, cols)
}

/** Whether `screen` (the rendered rows) names `folder` as a whole path: not a
 *  parent of it, not a folder inside it, not a longer name that starts with
 *  it, every space its own. `cols` is the pane's width: without it a path is
 *  read on one row only. */
export function namesFolder(screen: string, folder: string, cols = 0): boolean {
  const target = absolute(folder)
  if (!target) return false
  const text = screenRows(screen)
  for (const m of text.matchAll(new RegExp(`(?<=^|[\\s:'"(\\[])(?:${pathSpellings(target)})`, 'g'))) {
    const end = m.index + m[0].length
    if (wrapsOnly(text, m.index, end, cols) && pathEnds(text, end, cols)) return true
  }
  return false
}

const CLAUDE_TRUST_TITLE_ROW = /^\s*Accessing workspace:\s*$/

/** Claude Code's trust dialog at the bottom of `screen`, from its title row on;
 *  '' without the dialog or its title. The first such row: a folder can be named
 *  like the title, and what is above that name must not be left out. */
export function claudeTrustDialog(screen: string): string {
  if (readStartupPrompt('claude', screen)?.kind !== 'workspace-trust') return ''
  const rows = screen.split('\n')
  const title = rows.findIndex((row) => CLAUDE_TRUST_TITLE_ROW.test(row))
  return title < 0 ? '' : rows.slice(title).join('\n')
}

const CLAUDE_TRUST_BODY = new RegExp(loose('Quick safety check'), 'g')
const CLAUDE_TRUST_FOLDER = new RegExp(`^${loose('Accessing workspace:')} ?(?!${loose('Quick safety check')})\\S`)

/** Whether a folder's name can draw rows of its own on the dialog, or a rule
 *  across it: what shows is then no proof of which folder it is. */
export const drawsRows = (folder: string): boolean => /[\p{Cc}─-╿]/u.test(folder)

/** Whether `shown`, the lines a person away from the computer is shown, is all
 *  of the trust dialog on `screen`, a folder under its title. Not when the title
 *  or the body's first words are on `screen` twice: an earlier dialog's folder
 *  may be the one that shows. */
export function claudeTrustShowsFolder(shown: string, screen: string): boolean {
  const dialog = claudeTrustDialog(screen)
  return dialog !== '' && squash(dialog) === squash(shown)
    && [CLAUDE_TRUST_TITLE, CLAUDE_TRUST_BODY].every((words) => [...collapse(screen).matchAll(words)].length === 1)
    && CLAUDE_TRUST_FOLDER.test(readStartupPrompt('claude', shown)?.prompt ?? '')
}

/** Whether Claude Code's trust dialog on `screen` names exactly `folder`. The
 *  dialog draws its folder as a block of rows of its own, a blank row above
 *  (under the "Accessing workspace:" title) and below (over the body's "Quick
 *  safety check"); the whole block has to be the folder, read as namesFolder
 *  reads a path. The body found is the last one, so a folder whose name holds
 *  the phrase is read whole. */
export function claudeTrustNamesFolder(screen: string, folder: string, cols = 0): boolean {
  const target = absolute(folder)
  if (!target) return false
  const rows = screenRows(screen).split('\n')
  const blank = (i: number): boolean => i < 0 || i >= rows.length || !rows[i]
  let body = rows.length - 1
  while (body >= 0 && !(/^\s*Quick/.test(rows[body]) && squash(rows[body] + (rows[body + 1] ?? '')).startsWith('Quicksafetycheck'))) body--
  const last = body - 2
  if (body < 0 || !blank(body - 1) || blank(last)) return false
  let first = last
  while (!blank(first - 1)) first--
  let title = first - 2
  if (!blank(first - 1) || blank(title)) return false
  while (!blank(title - 1)) title--
  if (squash(rows.slice(title, first - 1).join('')) !== 'Accessingworkspace:') return false
  const block = rows.slice(first, last + 1).join('\n')
  const sep = /^[A-Za-z]:/.test(target) ? '[\\\\/]' : '/'
  if (new RegExp(`^ *(?:${pathSpellings(target)})(?:${sep})?$`).test(block) && wrapsOnly(block, 0, block.length, cols)) return true
  return inkBlockNames(rows.slice(first, last + 1), target)
}

/** Whether the folder block, as Claude Code's Ink draws a path too long for
 *  its row, is exactly `target`: broken anywhere, every continuation row
 *  indented by the dialog's own padding (the first row's, no more). The strict
 *  read above leaves this unread because on the screen alone that indent
 *  cannot be told from a space of the folder's own at the break.
 *
 *  `target` settles it: it is the pane's workspace, the folder Navide launched
 *  the CLI in, and the dialog names the folder the CLI runs in. So the only
 *  freedom here is whitespace AT a row break; every other character, every
 *  space inside a row, and the whole of the path (not a parent, not a folder
 *  inside it, not a longer name) must match. */
function inkBlockNames(rows: string[], target: string): boolean {
  const pad = /^ */.exec(rows[0])![0].length
  if (!pad || rows.length < 2) return false
  const indent = ' '.repeat(pad)
  if (rows.some((row) => !row.startsWith(indent) || /^\s/.test(row.slice(pad)))) return false
  const win = /^[A-Za-z]:/.test(target)
  const slashes = (s: string): string => (win ? s.replace(/\\/g, '/') : s)
  const chunks = rows.map((row) => slashes(row.slice(pad)))
  const home = HOME.exec(target)
  const spellings = home ? [target, `~${target.slice(home[0].length)}`] : [target]
  return spellings.some((spelling) => {
    let rest = slashes(spelling)
    for (let i = 0; i < chunks.length; i++) {
      if (i > 0) rest = rest.replace(/^\s+/, '')
      if (rest.startsWith(chunks[i])) {
        rest = rest.slice(chunks[i].length)
      } else if (i === chunks.length - 1 && chunks[i] === `${rest}/`) {
        rest = ''
      } else {
        return false
      }
    }
    return rest === ''
  })
}

// Whatever an allowlist rule says, these are a person's call.
const SENSITIVE = /\b(?:sign(?:ed)?[ -]?in|log[ -]?in|logout|api[ -]?key|token|account|billing|payment|purchase|subscri\w*|upgrade|credits?|delete|remove|uninstall|overwrite|bypass|dangerously|permissions?)\b/i

/** Where the numbered menu at the very bottom of `text` (collapsed) starts,
 *  or -1. One pass over the text: the footer is cut off, then rows are taken
 *  from the last one up while each is a menu row. */
function numberedTrustMenuAt(text: string): number {
  const end = TRUST_MENU_END.exec(text)
  const body = (end ? text.slice(0, end.index) : text).trimEnd()
  const rows = [...body.matchAll(NUMBERED_ROW)]
  let from = body.length
  let start = -1
  let count = 0
  for (let i = rows.length - 1; i >= 0 && count < NUMBERED_MENU_ROWS; i--) {
    const at = rows[i].index ?? 0
    const row = body.slice(at + rows[i][0].length, from).trimEnd()
    if (!row || row.length > NUMBERED_ROW_TEXT || OUTPUT_MARK.test(row)) break
    start = from = at
    count++
  }
  return count >= 2 ? start : -1
}

/** Whether `text` (collapsed) ends in a folder-trust menu with its question at
 *  most TRUST_QUESTION_REACH before it. */
function trustMenuAtBottom(agentKey: string, text: string): boolean {
  const claude = agentKey === 'claude' ? CLAUDE_TRUST_MENU.exec(text) : null
  const menu = claude ? { index: claude.index } : { index: numberedTrustMenuAt(text) }
  if (menu.index < 0) return false
  const asked = Math.max(...WORKSPACE_TRUST.map((re) => {
    const all = [...text.matchAll(new RegExp(re.source, 'gi'))]
    return all.length ? (all[all.length - 1].index ?? -1) : -1
  }))
  return asked >= 0 && asked >= menu.index - TRUST_QUESTION_REACH
}

// Antigravity's trust dialog: an unnumbered menu whose cursor is ">".
const AGY_TITLE = /^\s*Accessing workspace:/i
const AGY_QUESTION = /^\s*Do you trust the contents/i
const AGY_OPTION = /^\s*([>❯›]?)\s*(?:\d\.\s*)?(Yes, I trust this folder|No, exit)$/
const AGY_HINT = /^\s*(?:[↑↓]|enter\b|esc\b|press\b|use\b)[^>❯›⏺⎿●]*$/i
// Its model, at the right end of the last row: "auto · Gemini Neon · high".
const AGY_STATUS = /^\s+[^·>❯›⏺⎿●]+(?: · [^·>❯›⏺⎿●]+)+$/
/** What that row never says: then it is not the model's, and the dialog not one Navide knows. */
const AGY_NOT_STATUS = /\b(?:pay|paid|purchas|buy|upgrad|quota|limit|credit|billing|subscri|charge|trial)|[$€£¥]|付款|付費|付费|購買|购买|升級|升级|額度|额度|訂閱|订阅/i
const AGY_DIALOG_ROWS = 16

/** Antigravity's folder trust dialog at the bottom of `screen`, or null:
 *  its two options in either order, a key hint at most after them and the
 *  model's row under that, the question above and the title above that. Read
 *  row by row; a row a narrow pane broke is not read, and the dialog is then
 *  not one Navide knows. */
function readAntigravityTrust(screen: string, cols: number): StartupPrompt | null {
  const rows = screenRows(screen).trimEnd().split('\n')
  let last = rows.length - 1
  if (AGY_STATUS.test(rows[last]) && !AGY_NOT_STATUS.test(rows[last])) {
    const hint = rows.findLastIndex((row, i) => i < last && !!row)
    if (AGY_HINT.test(rows[hint] ?? '')) last = hint
  }
  while (last > 0 && (!rows[last] || AGY_HINT.test(rows[last]))) last--
  const menu = [AGY_OPTION.exec(rows[last - 1] ?? ''), AGY_OPTION.exec(rows[last])]
  if (!menu[0] || !menu[1] || menu[0][2] === menu[1][2]) return null
  const above = (re: RegExp, from: number): number => {
    for (let i = from; i >= 0 && i > last - AGY_DIALOG_ROWS; i--) if (re.test(rows[i])) return i
    return -1
  }
  const question = above(AGY_QUESTION, last - 2)
  if (question < 0) return null
  const title = above(AGY_TITLE, question - 1)
  const folder = title < 0 ? [] : rows.slice(title, question)
  if (folder.length) folder[0] = folder[0].replace(AGY_TITLE, (read) => ' '.repeat(read.length)).trimEnd()
  while (folder.length && !folder[0]) folder.shift()
  while (folder.length && !folder[folder.length - 1]) folder.pop()
  const marked = menu.filter((row) => row![1])
  return {
    kind: 'workspace-trust',
    folder: '',
    prompt: collapse(rows.slice(title < 0 ? question : title).join('\n')),
    options: menu.map((row) => row![2]),
    cursorOn: marked.length === 1 ? marked[0]![2] : '',
    readCursor: true,
    fixedCursor: true,
    folderRows: folder.join('\n'),
    screen,
    cols,
  }
}

/** Whether `rows` (folderRows) are exactly `folder`: nothing before or after
 *  it, broken only where the terminal or the dialog wraps a path. */
function folderRowsName(rows: string, folder: string, cols = 0): boolean {
  const target = absolute(folder)
  if (!target || !rows) return false
  const sep = /^[A-Za-z]:/.test(target) ? '[\\\\/]' : '/'
  if (new RegExp(`^ *(?:${pathSpellings(target)})(?:${sep})?$`).test(rows) && wrapsOnly(rows, 0, rows.length, cols)) return true
  return inkBlockNames(rows.split('\n'), target)
}

/** The known startup prompt live on this pane's screen, or null. */
export function readStartupPrompt(agentKey: string, screen: string, cols = 0): StartupPrompt | null {
  const text = collapse(screen)
  // A resumed session that another login started (lib/accountMismatch.ts):
  // left to the account-mismatch handling, never answered here.
  const mismatch = readAccountMismatch(agentKey, screen)
  if (mismatch) {
    return { kind: 'claude.session-other-account', folder: '', prompt: text, options: mismatch.options, cursorOn: mismatch.cursorOn }
  }
  const agy = agentKey === 'antigravity' ? readAntigravityTrust(screen, cols) : null
  if (agy) return agy
  const m = agentKey === 'claude' ? CLAUDE_ADD_DIR.exec(text) : null
  if (!m) {
    if (!WORKSPACE_TRUST.some((re) => re.test(text))) return null
    if (AGENT_SPECS.find((spec) => spec.agentKey === agentKey)?.startupTrust) return null
    // Only a trust menu at the bottom of the screen, with the question just
    // above it (or in its rows), is the dialog: the phrase in a tool's output
    // or a reply, or a dialog that later output follows, is not.
    if (!trustMenuAtBottom(agentKey, text)) return null
    if (agentKey !== 'claude') {
      return { kind: 'workspace-trust', folder: '', prompt: text, options: [], cursorOn: '', screen, cols }
    }
    // Which option the cursor is on, read off the menu; '' when it cannot be.
    const menu = CLAUDE_TRUST_MENU.exec(text)
    const read = menu ? [trustOption(menu[2]), trustOption(menu[4])] : []
    const options = read.length && read[0] !== read[1] ? read : []
    const cursorOn = options.length ? (menu![1] ? options[0] : menu![3] ? options[1] : '') : ''
    // The dialog from its last title on; without the title on screen it names
    // no folder, and is left to a person.
    const title = [...text.matchAll(CLAUDE_TRUST_TITLE)].pop()
    const prompt = title ? text.slice(title.index) : ''
    return { kind: 'workspace-trust', folder: '', prompt, options, cursorOn, readCursor: true, screen, cols }
  }
  // The tail after the footer is the CLI's own status line at most; a long
  // tail is a later screen, so this dialog is scrollback.
  const cursorOn = m[3] ? ADD_DIR_OPTIONS[0] : m[4] ? ADD_DIR_OPTIONS[1] : ''
  const prompt = collapse(m[0].slice(0, m[0].length - m[5].length))
  return { kind: 'claude.add-dir', folder: m[1], prompt, options: [...ADD_DIR_OPTIONS], cursorOn }
}

// Launch screens that only inform: Enter there grants, signs in or selects
// nothing, it only goes on. Each is matched whole, for its own vendor, with
// its footer at the bottom of the screen; "continue" anywhere else is not one
// of these (Codex's sign-in screen says "Press enter to continue" too, and
// Enter there starts a sign-in).
const CONTINUE_NOTICES: ReadonlyArray<{ agentKey: string; rule: string; re: RegExp }> = [
  {
    // Codex: "Codex detected a damaged local database, moved it into a backup
    // folder, and will continue startup with a fresh database. … Continuing
    // startup with a fresh local database... Press Enter to continue."
    agentKey: 'codex',
    rule: 'codex.fresh-database-notice',
    re: new RegExp(
      `${loose('Codex detected a damaged local database')}.{0,600}?${loose('Press Enter to continue')} ?\\.?(.{0,200})$`,
      'i',
    ),
  },
]

/** The informational launch screen live on this pane's screen that Enter
 *  only dismisses (CONTINUE_NOTICES), by its rule name; '' when there is
 *  none. Anything else is never answered with a bare Enter. */
export function readContinueNotice(agentKey: string, screen: string): string {
  const text = collapse(screen)
  return CONTINUE_NOTICES.find((notice) => notice.agentKey === agentKey && notice.re.test(text))?.rule ?? ''
}

/** Whether Navide answers `prompt` by itself (see the allowlist above).
 *  `navideDirs` are the directories the spawn handed this pane itself;
 *  `workspace` is the pane's own workspace, the folder the user opened. */
export function decideStartupPrompt(
  prompt: StartupPrompt,
  ctx: { navideDirs: readonly string[]; workspace?: string },
): StartupPromptDecision {
  if (prompt.kind === 'workspace-trust') {
    // Its own boilerplate speaks of permissions, so the SENSITIVE words are
    // not a reason here; the folder is.
    const workspace = ctx.workspace ?? ''
    const names = prompt.folderRows !== undefined
      ? folderRowsName(prompt.folderRows, workspace, prompt.cols)
      : prompt.readCursor
        ? claudeTrustNamesFolder(prompt.screen ?? '', workspace, prompt.cols)
        : namesFolder(prompt.screen ?? prompt.prompt, workspace, prompt.cols)
    if (!workspace || !names) {
      return {
        action: 'block',
        why: workspace
          ? `the trust dialog does not name this pane's workspace ${workspace}`
          : 'the pane has no workspace to compare the trust dialog with',
      }
    }
    // Enter alone could land on "No, exit": without a cursor on the screen, or
    // a menu without the trust option, nothing is pressed.
    if (prompt.readCursor && (!prompt.cursorOn || !prompt.options.includes(CLAUDE_TRUST_YES))) {
      return { action: 'block', why: 'the cursor on the trust dialog\'s menu could not be read' }
    }
    if (prompt.fixedCursor && prompt.cursorOn !== CLAUDE_TRUST_YES) {
      return { action: 'block', why: 'the cursor is not on the trust option' }
    }
    return {
      action: 'auto',
      rule: 'workspace-trust.own-workspace',
      why: `the trust dialog names ${workspace}, the workspace the user opened this pane in`,
      choose: prompt.readCursor ? CLAUDE_TRUST_YES : '',
    }
  }
  if (prompt.kind === 'claude.session-other-account') {
    return { action: 'block', why: 'the session belongs to another account' }
  }
  const folder = noSpace(prompt.folder)
  const text = prompt.prompt.split(prompt.folder).join(' ')
  if (SENSITIVE.test(text)) {
    return { action: 'block', why: 'the prompt speaks of accounts, keys, billing, deleting or permissions' }
  }
  if (prompt.kind === 'claude.add-dir') {
    const handed = ctx.navideDirs.some((dir) => noSpace(dir) === folder)
    if (!handed) {
      return { action: 'block', why: `Claude asks to add ${prompt.folder}, which Navide did not hand this pane` }
    }
    if (!/\/runtime\/skills-views\/claude$/.test(folder)) {
      return { action: 'block', why: `${prompt.folder} is not Navide's managed-skills view` }
    }
    return {
      action: 'auto',
      rule: 'claude.add-dir.navide-skills-view',
      why: `${prompt.folder} is Navide's own managed-skills view, added to this pane by Navide; `
        + '"Yes, add it" holds for this session only',
      choose: ADD_DIR_OPTIONS[1],
    }
  }
  return { action: 'block', why: 'Navide has no rule for this prompt' }
}

export interface AnswerStartupPromptDeps {
  readScreen: () => string
  /** False when the keys could not be written. */
  send: (keys: string) => Promise<boolean>
  sleep: (ms: number) => Promise<void>
  /** Claude's dialog ignores keys for a moment after it appears and after the
   *  last key, so each key waits this long. */
  settleMs: number
  /** Asked before a workspace trust dialog is answered; false leaves it to a person. */
  mayTrust?: () => Promise<boolean>
}

/** Select `decision.choose` on `prompt` and confirm it, re-reading the screen
 *  before every key: the cursor has to be on the chosen option, and the same
 *  dialog still up, before Enter goes in. True when the dialog went away. */
export async function answerStartupPrompt(
  agentKey: string,
  prompt: StartupPrompt,
  choose: string,
  deps: AnswerStartupPromptDeps,
): Promise<boolean> {
  const same = (now: StartupPrompt | null): now is StartupPrompt =>
    now !== null && now.kind === prompt.kind && noSpace(now.folder) === noSpace(prompt.folder)
  await deps.sleep(deps.settleMs)
  let now = readStartupPrompt(agentKey, deps.readScreen())
  // Gone before any key: it was answered already, by whoever got there first.
  if (now === null) return true
  if (!same(now)) return false
  if (prompt.kind === 'workspace-trust' && deps.mayTrust) {
    if (!(await deps.mayTrust())) return false
    now = readStartupPrompt(agentKey, deps.readScreen())
    if (now === null) return true
    if (!same(now)) return false
  }
  // A trust dialog with a fixed default (trust) is answered with Enter alone;
  // one whose cursor has to be read (Claude Code) is moved like any menu.
  if (prompt.kind === 'workspace-trust' && !choose) now = { ...now, cursorOn: choose }
  for (let moves = 0; now.cursorOn !== choose; moves++) {
    if (now.fixedCursor || moves >= now.options.length || !now.cursorOn) return false
    if (!(await deps.send(DOWN))) return false
    await deps.sleep(deps.settleMs)
    now = readStartupPrompt(agentKey, deps.readScreen())
    if (!same(now)) return false
  }
  if (!(await deps.send('\r'))) return false
  for (let waited = 0; waited < 10; waited++) {
    await deps.sleep(deps.settleMs)
    if (readStartupPrompt(agentKey, deps.readScreen()) === null) return true
  }
  return false
}

/** One prompt the watch met, for the diagnostics record (ui_diagnostics). */
export interface StartupPromptRecord {
  answered: boolean
  rule: string
  folder: string
  why: string
}

export interface StartupPromptWatchDeps {
  agentKey: string
  readScreen: () => string
  /** The folders the spawn handed this pane itself (`navide_dirs`). */
  navideDirs: () => readonly string[]
  /** The pane's own workspace, the folder the user opened it in. */
  workspace?: () => string
  /** The pane reads as awaiting (the vendor's own prompt detection). */
  awaiting: () => boolean
  /** The pane is at its prompt: nothing left to watch for. */
  ready: () => boolean
  alive: () => boolean
  send: (keys: string) => Promise<boolean>
  sleep: (ms: number) => Promise<void>
  now: () => number
  settleMs: number
  mayTrust?: () => Promise<boolean>
  timeoutMs: number
  /** The pane's width in columns: a wrapped folder is read only with it. */
  cols?: () => number
  record: (entry: StartupPromptRecord) => void
}

export type StartupPromptWatch =
  | { outcome: 'clear' }
  | { outcome: 'blocked'; why: string; prompt: StartupPrompt | null }

/** Up to this many allowlisted prompts are answered in one launch; a CLI that
 *  keeps asking is left to a person. */
const MAX_AUTO_ANSWERS = 3

/** Before a new pane's task is typed: answer the allowlisted prompts it
 *  stops on, and report the first one that is not, so the task is held
 *  instead of typed into it. 'clear' when the pane reached its prompt, died,
 *  or nothing showed up in time — the kickoff then goes on as before. */
export async function settleStartupPrompts(deps: StartupPromptWatchDeps): Promise<StartupPromptWatch> {
  const deadline = deps.now() + deps.timeoutMs
  let answered = 0
  while (deps.now() < deadline && deps.alive()) {
    const prompt = readStartupPrompt(deps.agentKey, deps.readScreen(), deps.cols?.() ?? 0)
    if (prompt) {
      const decision = decideStartupPrompt(prompt, { navideDirs: deps.navideDirs(), workspace: deps.workspace?.() ?? '' })
      if (decision.action === 'block') {
        deps.record({ answered: false, rule: '', folder: prompt.folder, why: decision.why })
        return { outcome: 'blocked', why: decision.why, prompt }
      }
      if (answered >= MAX_AUTO_ANSWERS) {
        const why = `the CLI asked again after ${answered} answers`
        deps.record({ answered: false, rule: decision.rule, folder: prompt.folder, why })
        return { outcome: 'blocked', why, prompt }
      }
      const done = await answerStartupPrompt(deps.agentKey, prompt, decision.choose, deps)
      answered++
      deps.record({ answered: done, rule: decision.rule, folder: prompt.folder, why: decision.why })
      if (!done) {
        return { outcome: 'blocked', why: `"${decision.choose}" did not take on the dialog`, prompt }
      }
      continue
    }
    if (deps.awaiting()) {
      const why = 'the pane is waiting on a prompt Navide has no rule for'
      deps.record({ answered: false, rule: '', folder: '', why })
      return { outcome: 'blocked', why, prompt: null }
    }
    if (deps.ready()) return { outcome: 'clear' }
    await deps.sleep(250)
  }
  return { outcome: 'clear' }
}

/** After a blocked launch: wait for whoever answers the prompt (the user, or
 *  a caller's cli_answer_prompt). True once neither a known prompt nor an
 *  awaiting state is left; false when the pane died or `timeoutMs` passed. */
export async function waitStartupPromptGone(
  deps: Pick<StartupPromptWatchDeps, 'agentKey' | 'readScreen' | 'awaiting' | 'alive' | 'sleep' | 'now'>,
  timeoutMs: number,
): Promise<boolean> {
  const deadline = deps.now() + timeoutMs
  while (deps.now() < deadline) {
    if (!deps.alive()) return false
    if (!readStartupPrompt(deps.agentKey, deps.readScreen()) && !deps.awaiting()) return true
    await deps.sleep(500)
  }
  return false
}
