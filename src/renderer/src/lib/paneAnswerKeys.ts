/**
 * Answer a pane's permission prompt or option menu with the vendor's own
 * keystrokes — for the chat-channel permission relay (`ui.pane.sendKeys`).
 *
 * Only fixed key sequences ever leave this module; nothing the remote sender
 * typed is forwarded. Every answer also needs evidence on screen: a numbered
 * menu whose options match what the answer is about to press. A vendor with no
 * mapping is refused rather than guessed at.
 *
 * Mappings (from the dialogs the awaiting patterns in agents/*.ts match):
 * - claude, codex: numbered select menus ("1. Yes …", "3. No, and tell … (esc)").
 *   A digit selects that option; Esc is the menu's "No" choice.
 * - aider: a line prompt "(Y)es/(N)o … [Yes]:" answered with y/n + Enter.
 *   It has no option menus.
 * - grok: its folder-trust prompt ("Yes, proceed y / No, quit n") takes the
 *   hotkey alone, no Enter. "No, quit" exits the CLI — that is the prompt's
 *   own No. It has no other prompt Navide can see. Its "Yes" is refused:
 *   Grok keeps the folder trusted for good, so it is a permanent allow.
 * - antigravity: its ask_question list ("> 1. …", "3. Write-in...") moves
 *   with the arrows and takes Enter. The write-in row opens a text box and is
 *   left to the computer.
 * - copilot, qwen: numbered approval boxes ("❯ 1. Yes", "› 1. Yes, allow
 *   once") moved with the arrows and taken with Enter; Esc is their "No".
 * - opencode, kilo: a row of three choices without numbers ("Allow once
 *   Allow always   Reject"), the selected one shown only by its colour.
 *   "allow" arrows from the highlighted choice (read by the caller) to
 *   "Allow once", checking the highlight before each key, then Enter; Esc is
 *   Reject. Enter on "Allow always" would only open its own confirmation.
 * - goose: its tool approval is a cliclack select without numbers
 *   ("● Allow (Allow the tool call once)", "○ Always Allow", "○ Deny",
 *   "○ Cancel"). The
 *   arrows move ● and Enter picks; "allow" is the one-time row only.
 * - cursor: an unnumbered approval menu, "→" on the selected row, each option
 *   naming its own key ("Run (once) (y)", "Skip & tell the agent what to do
 *   instead (esc or n)"). The key named is pressed; allowlisting (tab) and
 *   "Run Everything" (shift+tab) are permanent allows.
 * - muse: a numbered approval box under a "⟩" cursor whose options name their
 *   keys ("1. Allow this stage once (y)", "2. Abort the entire command (esc)"):
 *   the key named is pressed, as for cursor.
 * - pi: its project-trust menu at launch, unnumbered under a "→" cursor with
 *   no keys of its own: the arrows move to the option, Enter selects; Esc
 *   cancels, which trusts nothing and stores nothing. "Trust" and "Trust
 *   parent folder" are stored for good; "(this session only)" is this run's.
 * - droid: a boxed menu ("Yes, allow" / "Yes, and always allow …" / "No,
 *   cancel") with no numbers and no character keys, the selected row drawn
 *   only in bold: the arrows from the bold row to the one asked for, the bold
 *   row read again before each key, then Enter; Esc cancels. Without exactly
 *   one bold row, only the refusal is sent.
 * - kimi: a numbered approval panel ("▶ 1. Approve once" … "3. Reject",
 *   "4. Reject with feedback"): the digit, Esc for a refusal; "Approve for this
 *   session" is a permanent allow. Its question dialog is answered a page at
 *   a time: a row's digit (which moves on to the next page), "Other"'s digit,
 *   the text and Enter, a multi-select page's digits for the boxes that
 *   differ and Tab to leave it, and the Submit tab's "1" or "2". Never Esc,
 *   which would throw every answer away.
 * - mcode: a boxed approval menu, "› 1 Allow for this conversation", "2 Always
 *   allow matching actions", "3 Deny and guide MCode": the digit, Esc for the
 *   refusal. Both allows hold past this prompt; it has no allow-once.
 *
 * - claude's AskUserQuestion box also takes free text and multi-select answers
 *   (Claude Code 2.1.304's components): its "Other" row ("Type something.")
 *   is a text box the cursor has to be on, so the arrows move there, the text
 *   is typed and Enter submits. A multi-select menu boxes every row ("[ ]",
 *   "[✔]"); a digit toggles that box unless the cursor is on the text row (the
 *   digit would be typed there), and Down from the last row reaches the
 *   Submit / Next button, which Enter presses. Each step is written on its own
 *   (`steps`), so the CLI never reads text and Enter as one paste.
 *
 * - claude's "Adding a new directory" dialog at launch (lib/startupPrompts.ts)
 *   draws "No, exit / Yes, add it" without numbers and takes no hotkey: the
 *   arrows move the cursor and Enter confirms. "allow" (or option 2) moves to
 *   "Yes, add it" only for a folder the spawn handed the pane itself (the
 *   allowlist in startupPrompts.ts): adding any other folder trusts it for the
 *   session and is refused here. "deny" (option 1) is Esc, the dialog's own
 *   "No, exit", which ends the CLI.
 * - claude's folder-trust dialog at launch ("No, exit" / "Yes, I trust this
 *   folder", in either order, numbered or not) is read by its rows' words, not
 *   their position: "No, exit" is Esc. Yes is the user's own answer only
 *   (`byUser`), since the folder stays trusted.
 *
 * Free text is the only input the remote sender shapes, and it is typed into
 * the text box the question offered, as one line with no control characters.
 *
 * A permanent-allow option ("don't ask again", "always allow", "for this
 * session" …) is pressed from here only with `allowPermanent`: the chat relay
 * sets it for the user's own answer in a private chat; an agent's never does.
 */


import { readAccountMismatch } from './accountMismatch'
import { matchAwaitingInput } from './cliAwaitingInput'
import { claudePickerLabel } from './liveModelSwitch'
import { isPaidOption, paidMenuRows } from './paidOption'
import { inputBoxRows, unframeScreen } from './richLiveScreen'
import { ADD_DIR_OPTIONS, CLAUDE_TRUST_YES, claudeTrustDialog, claudeTrustShowsFolder, decideStartupPrompt, drawsRows, readStartupPrompt, type StartupPrompt } from './startupPrompts'
import { AGENT_SPECS } from '../platform/plugin-shell/agents'
import type { OptionScope } from '../platform/plugin-shell/agents/types'
export type PaneAnswer =
  | { kind: 'permission'; choice: 'allow' | 'deny' }
  | { kind: 'question'; option: number; text?: string }
  | { kind: 'multi'; options: number[]; text?: string }
  /** mcode only: clear what was left typed behind its "Other…" row (`option`). */
  | { kind: 'clear-draft'; option: number }

/** What a step needs on screen before it goes in: `boldRow`, the boxed menu
 *  row drawn bold (droid's cursor), or `ticked`, the boxes ticked on mcode's
 *  multi-select page (0-based, ascending), besides the same menu; or `screen`, the
 *  screen a row opened, in its place: matched (whitespace collapsed) on the
 *  last SCREEN_CHECK_LINES lines, with the menu it came from (`gone`) no
 *  longer there, and with `empty` its input row ("> ") empty too: text left
 *  there stops the answer with 'draft-present' after the `back` key. */
export type StepCheck =
  | { boldRow: number }
  | { screen: RegExp; gone: RegExp; empty?: { back: string } }
  | { ticked: number[] }

export type AnswerKeys =
  /** `selected`: for opencode/kilo's choice row, the highlighted choice
   *  (CHOICE_ROW_LABELS) each step expects before it goes in. */
  | { ok: true; keys: string; steps?: string[]; selected?: number[]; checks?: (StepCheck | null)[] }
  | { ok: false; error: string; errorCode?: 'prompt-changed' | 'other-alone' | 'computer-only' }

const MENU_VENDORS = new Set(['claude', 'codex'])
// Vendors whose menus take free text and multi-select answers (see above).
const TEXT_MENU_VENDORS = new Set(['claude'])
const LINE_PROMPT_VENDORS = new Set(['aider'])
const HOTKEY_VENDORS = new Set(['grok'])
// Vendors whose numbered menus are answered by moving the cursor and pressing
// Enter; Esc is their "No".
const CURSOR_MENU_VENDORS = new Set(['antigravity', 'copilot', 'qwen'])
// Vendors whose permission prompt is a row of choices without numbers or a
// text cursor ("Allow once   Allow always   Reject"): "allow" moves the
// highlight to "Allow once" and presses Enter; Esc is its Reject.
const CHOICE_ROW_VENDORS = new Set(['opencode', 'kilo'])
/** opencode/kilo's choices, left to right; which one is highlighted is read
 *  from the screen's colours (platform/terminal/lib/selectedChoice). */
export const CHOICE_ROW_LABELS = ['Allow once', 'Allow always', 'Reject'] as const
const RIGHT = '\x1b[C'
const LEFT = '\x1b[D'

/** Whether `agentKey` answers on a choice row, whose highlight the caller reads. */
export function isChoiceRowVendor(agentKey: string | undefined): boolean {
  return CHOICE_ROW_VENDORS.has(agentKey ?? '')
}
const CHOICE_ROW = /┃ Allow once Allow always Reject (?:┃|ctrl\+f|⇆)/
// Vendors whose approval is an unnumbered cliclack select ("● Allow", "○ Deny").
const SELECT_VENDORS = new Set(['goose'])
// Vendors whose "allow" is always permanent. Keep in sync with
// PERMANENT_ALLOW_AGENTS in backend/agent_team_backend/channels/relay.py.
const PERMANENT_ALLOW_VENDORS = new Set(['grok'])
// Vendors whose menu names each option's own key after its label ("Run (once)
// (y)", "Skip … (esc or n)"): an answer presses that key, never a guessed digit.
const HINTED_MENU_VENDORS = new Set(['cursor', 'muse'])
// Vendors whose menu draws no numbers and marks the selected row with "→".
const ARROW_ROW_VENDORS = new Set(['cursor', 'pi'])
// Of those, the ones whose options name no key: the arrows move from the "→"
// row to the one asked for and Enter selects it.
const ARROW_MENU_VENDORS = new Set(['pi'])
// Vendors whose menu sits in a box and marks the selected row only by drawing
// it bold (droid): the terminal's cells say which row that is (boldMenuRow).
const BOXED_ROW_VENDORS = new Set(['droid'])
// Vendors whose numbered menu takes the digits, with no "Yes"/"No" wording to
// go by: "allow" is option 1 and a refusing option is answered with Esc, the
// menu's own refusal (a digit there may open a box for a reason).
const NUMBERED_MENU_VENDORS = new Set(['kimi', 'mcode'])
// Vendors with kimi's question dialog, read by parseQuestionTabs.
const QUESTION_TAB_VENDORS = new Set(['kimi'])
// Every vendor answered by one of the menu readers above.
const SCREEN_PROMPT_VENDORS = new Set(['cursor', 'muse', 'droid', 'kimi', 'mcode', 'pi'])
// Vendors whose numbered rows carry no dot ("› 1 Allow …"), inside a box.
const BARE_NUMBER_VENDORS = new Set(['mcode'])
// Copilot's folder-trust box: its "Yes" trusts the folder, only the user's to
// give, as Grok's. Keep in sync with _COPILOT_FOLDER_TRUST_RE in
// backend/agent_team_backend/channels/relay.py.
// Read with the box frame and line breaks collapsed to one space (as
// accountMismatch reads its dialog): a narrow pane wraps the question across
// the frame, and the title alone says what it is.
const COPILOT_FOLDER_TRUST = /do\s+you\s+trust\s+the\s+files\s+in\s+this\s+folder|confirm\s+folder\s+trust/i
const BOX_FRAME = /[─-╿▔]/g

const ESC = '\x1b'
const UP = '\x1b[A'
const DOWN = '\x1b[B'
// A box frame ("│ ❯ 1. Yes … │", copilot and qwen) is not part of the row.
// "↓": more rows are out of view below it (Claude Code in a short pane). An "↑"
// row is left out: row 1 is out of view then, and an older list's would take its place.
const MENU_LINE = /^\s*(?:│\s*)?(?:[❯›>▶⟩↓]\s*)?(\d)\.\s+(.+?)\s*(?:│\s*)?$/
const CURSOR_LINE = /^\s*(?:│\s*)?[❯›>▶⟩]/
const MENU_HEADING_LINES = 3
// Keep in sync with _MULTI_SELECT_RE and _FREE_TEXT_RE in backend/agent_team_backend/channels/relay.py.
const CHECKBOX = /^\s*(?:\[[^\]]?\]|[☐☑☒□■◻◼✓✔✗])/
const CHECKED = /^\s*(?:\[[^\s\]]\]|[☑☒■◼✓✔✗])/
const FREE_TEXT = /^\s*(?:type something|type here|something else|other\b|write-in\b|自行輸入|自由輸入|其他)/i
// Keep in sync with _PERMANENT_ALLOW_RE in backend/agent_team_backend/channels/relay.py.
const PERMANENT_ALLOW = new RegExp(
  [
    "\\bdon['’]?t ask (?:me )?again\\b",
    '\\bdo not ask (?:me )?again\\b',
    '\\balways\\b',
    '\\b(?:this|the) session\\b',
    '\\bauto[- ]?accept',
    // "Yes, and switch to auto mode": auto mode then approves every later prompt.
    '\\bauto mode\\b',
    '\\ballow all\\b',
    '\\bpermanent',
    // copilot's folder trust: "Yes, and remember this folder for future sessions".
    '\\bremember (?:this|the) folder\\b',
    '不再詢問|不再询问|一律允許|一律允许|自動核准|自动批准|總是允許|总是允许|始終允許|始终允许',
    '本次工作階段|此工作階段|本次会话|此会话',
    '今後|以降|常に許可|次回から|このセッション',
  ].join('|'),
  'i'
)

/** True when the menu on screen is claude's AskUserQuestion, not an approval:
 *  only that one has a row for an answer of one's own. */
export function asksQuestionMenu(screen: string): boolean {
  return parseMenuOptions(screen).some((option) => /^(?:\[.\]\s*)?(?:Type something\b|Chat about this$)/.test(option.trim()))
}

/** asksQuestionMenu with no part of an answer in it: no row is ticked, and the
 *  row for the user's own words still shows its placeholder. */
export function asksUntouchedQuestion(screen: string): boolean {
  const options = parseMenuOptions(screen)
  return options.some((option) => /^(?:\[.\]\s*)?Type something\b/.test(option.trim())) && !options.some((option) => CHECKED.test(option))
}

/** True for an option that allows more than this one prompt. */
export function isPermanentAllow(option: string): boolean {
  return PERMANENT_ALLOW.test(option)
}

/** The scope the vendor's spec gives each option (AgentSpec.optionScopes), row
 *  for row; null for a row it gives none, and for every row when it has no
 *  classifier or its answer does not line up with `options`. */
export function optionScopesFor(agentKey: string | undefined, options: readonly string[]): (OptionScope | null)[] {
  let scopes: unknown
  try {
    scopes = AGENT_SPECS.find((s) => s.agentKey === agentKey)?.optionScopes?.(options)
  } catch {
    scopes = undefined
  }
  if (!Array.isArray(scopes) || scopes.length !== options.length) return options.map(() => null)
  return scopes.map((s) => (s === 'permanent' || s === 'once' ? s : null))
}

/** Whether a row allows more than this one prompt: the vendor's own scope
 *  when it gives one, else the wording. */
function permanentRow(scope: OptionScope | null | undefined, option: string): boolean {
  // Either the CLI's own mark or the row's wording saying it lasts is enough.
  return scope === 'permanent' || isPermanentAllow(option)
}

/** Numbered options at the bottom of the screen: the last run 1, 2, 3 … */
export function parseMenuOptions(screen: string): string[] {
  // A vendor's own menu shape first, while its prompt is on screen: a numbered
  // list higher up in the conversation is not that menu.
  const shaped = vendorShapedMenu(screen)
  if (shaped.length) return shaped
  const classic = classicMenu(screen)
  if (classic.length) return classic
  // goose's approval is a select with no numbers: its rows, top to bottom.
  return readSelect(screen).rows
}

// Copied into menuShown() in platform/terminal/composables/useTerminal.ts: change both.
const MENU_CURSOR_ROW = /^\s*(?:│\s*)?[❯›>▶⟩→]/

/** The line under a menu that says which keys work it. */
const MENU_KEYS = /(?:[↑↓↵]|\b(?:enter|return|esc)\b).{0,40}?(?:確認|确认|確定|确定|選|选|択|決定|移動|移动|取消|キャンセル|선택|확인|이동|취소|confirm|s[eé]lec|valid[ae]r|bestätig|auswähl|abbrech|выб[ио]?р|подтверд|отмен|chọn|xác nhận|hủy)|(?:[↑↓↵]|\b(?:enter|return|arrows?)\b).{0,40}?\b(?:navigate|move|select|choose|confirm|continue|open|submit)\b|\besc\b(?: to)? (?:close|cancel|dismiss|exit|skip|(?:go )?back)\b/i
/** An input box, or what an agent says: the menu above it is over. */
const AFTER_MENU = /^\s*(?:[╭╰]─{8,}|(?:│\s*)?[❯›>](?:\s|$)|[┃⏺✻])/
/** The keys of an input box, which looks like a cursor and a row when it has no frame. */
const INPUT_KEYS = /\b(?:send|new ?line|history|shortcuts)\b/i
/** A row by its number, past nine too, where MENU_LINE stops: no key answers those. */
const NUMBERED_ROW = /^\s*(?:│\s*)?(?:[❯›>▶⟩→↑↓]\s*)?(\d+)\.\s+(.+?)\s*(?:│\s*)?$/

/** The first key a line names, and what comes before it in its own part of the line. */
const FIRST_KEY = /^(.*?)(?:[↑↓↵]|\b(?:enter|return|esc|arrows?)\b)/i
/** A sentence that mentions keys, where a menu's own line is a list of them. */
function tellsOfKeys(line: string): boolean {
  const before = FIRST_KEY.exec(line)?.[1].split(/[·•|:?]|\s{2,}/).at(-1) ?? ''
  const words = (s: string): number => s.match(/\p{L}+/gu)?.length ?? 0
  return (words(before) > 3 && !/^\s*(?:select|choose|pick|use|type|press)\b/i.test(before)) || /\b(?:you|users?|can|will|should|could|may|might|must|when|if|it|they|we)\b/i.test(before)
    || (words(line) > 20 && !/·|\s{2,}/.test(line))
    || /[\p{L}\d]{2}[.。]\s+(?!(?:press|hit|use|tap|enter|return|esc|tab|space)\b|[↑↓←→↵⏎])\S/iu.test(line)
}

/** The line that names a menu's keys, or the first of the two a narrow pane
 *  folds it into (`folded`); at -1 when there is none. Under a cursor any line
 *  that names keys will do (`loose`) when none reads as a list of them. */
function menuKeysAt(lines: string[], loose = false): { at: number; folded: boolean } {
  const namesMenuKeys = (line: string): boolean => MENU_KEYS.test(line) && (loose || !tellsOfKeys(line))
  const words = lines.map((l) => l.replace(/│/g, ' ').trim())
  const joined = (i: number): string => `${words[i]} ${words[i + 1] ?? ''}`
  const at = words.findLastIndex((l, i) => l !== '' && (namesMenuKeys(l) || (!MENU_KEYS.test(l) && !MENU_KEYS.test(words[i + 1] ?? '') && namesMenuKeys(joined(i)))))
  return { at, folded: at >= 0 && !namesMenuKeys(words[at]) }
}

/** A line of a text, where a status line is a few words or parts set apart. */
function readsAsText(line: string): boolean {
  const l = line.trim()
  const words = l.split(/\s+/).length
  return /[.!?。！？]$/.test(l) ? words > 3 || /[぀-鿿가-힯]{6}/.test(l) : words > 8 && !/[·•|]|\s{2,}/.test(l)
}

/** The screen without the status lines a CLI draws under a live menu's keys
 *  (model, mode, a plugin's note, a rule on top of them): what is left ends on
 *  the menu. Two rules are the frame of an input box, and a text means the
 *  menu is over: any line of one when no cursor marks a row, else two,
 *  past the few lines that can be notices. */
function withoutStatusLines(screen: string, cursorless: boolean): string {
  const lines = screen.split('\n')
  let { at, folded } = menuKeysAt(lines)
  // The keys of a menu are under its cursor: a list of them higher up is an older one's.
  const loose = cursorless ? { at, folded } : menuKeysAt(lines, true)
  if (lines.slice(at + 1, Math.max(loose.at, 0)).some((l) => MENU_CURSOR_ROW.test(l))) ({ at, folded } = loose)
  const below = lines.slice(at + (folded ? 2 : 1)).filter((l) => l.trim())
  const text = cursorless || !lines.slice(0, at).some((l) => MENU_CURSOR_ROW.test(l)) ? 1 : 2
  const live = at >= 0 && below.length <= STATUS_LINES_MAX && !below.some((l) => AFTER_MENU.test(l))
    && below.filter((l) => PROMPT_RULE.test(l)).length < 2 && ((text === 2 && below.length <= CURSOR_NOTES_MAX) || below.filter(readsAsText).length < text)
  return live ? [...lines.slice(0, at), folded ? `${lines[at]} ${lines[at + 1].replace(/│/g, ' ').trim()}` : lines[at]].join('\n') : screen
}
const STATUS_LINES_MAX = 10
/** Lines under a menu with a cursor that are taken for notices, however long each is. */
const CURSOR_NOTES_MAX = 5
/** The most lines between a menu's last row and its keys: what that row says of itself. */
const ROW_NOTE_LINES = 4

const MORE_ABOVE = /^\s*(?:│\s*)?↑/

/** The last run 1, 2, 3 … on screen, however long it is. */
function numberedRows(screen: string): string[] {
  let run: string[] = []
  for (const line of screen.split('\n')) {
    const m = NUMBERED_ROW.exec(line)
    // Row 1 is out of view above an "↑" row: what was read so far is an older list.
    if (m && MORE_ABOVE.test(line)) run = []
    else if (m && Number(m[1]) === 1) run = [m[2]]
    else if (m && Number(m[1]) === run.length + 1) run.push(m[2])
  }
  return run
}

/** The rows of an unnumbered menu: the lowest cursor's and those above and
 *  below it, no less indented, or past a blank line lined up with its words.
 *  [] for a lone one or an input box. */
function cursorRows(screen: string): string[] {
  const lines = screen.split('\n').map((l) => l.replace(/│/g, ' ').trimEnd())
  const at = lines.findLastIndex((l) => MENU_CURSOR_ROW.test(l))
  if (at < 0) return []
  if (PROMPT_RULE.test(lines[at - 1] ?? '') || PROMPT_RULE.test(lines[at + 1] ?? '')) return []
  // A numbered list above an input box with no frame is not the box's.
  const listed = NUMBERED_ROW.test(lines[at] ?? '')
  const isRow = (l: string | undefined): boolean => !!l && l.search(/\S/) >= lines[at].search(/\S/) && (listed || !NUMBERED_ROW.test(l))
  const words = lines[at].search(/[^\s❯›>▶⟩→]/)
  // The last line is the CLI's own, not a row.
  const last = lines.findLastIndex((l) => l !== '')
  const next = (from: number, step: 1 | -1): number => {
    if (isRow(lines[from + step])) return from + step
    const past = lines[from + 2 * step]
    return lines[from + step] === '' && from + 2 * step !== last && isRow(past) && past.search(/\S/) === words ? from + 2 * step : from
  }
  let [start, end] = [at, at]
  for (let to = next(start, -1); to !== start; to = next(start, -1)) start = to
  for (let to = next(end, 1); to !== end; to = next(end, 1)) end = to
  return end > start ? lines.slice(start, end + 1).filter(Boolean).map((l) => l.replace(/^[\s❯›>▶⟩→↑↓]+(?:\d+\.\s+)?/, '')) : []
}

const MENU_KEY_HINT = /[↑↓].*\b(?:navigate|select|move)\b|\benter\b.*\b(?:select|confirm|continue)\b|\besc\b.*\b(?:close|cancel|exit|go back)\b/i
const MENU_HINT_LINES = 6

/** Whether a menu may be up, numbered or not: rows around the lowest cursor, or
 *  a menu's key hint near the bottom, whatever status line is under it. Wider
 *  than the readers above, so only for holding back, never for answering. */
export function screenShowsCursorMenu(screen: string): boolean {
  return cursorRows(screen).length > 0
    || screen.split('\n').filter((l) => l.trim()).slice(-MENU_HINT_LINES).some((l) => MENU_KEY_HINT.test(l))
}

/** Whether the live thing at the bottom of the screen is a menu with a row that
 *  spends the user's money (lib/paidOption): the lowest cursor on screen is on
 *  one of its rows, not in an input box below it, or, on a menu that draws none,
 *  a key hint ends the screen, status lines aside. The same words higher up
 *  are only text. */
export function screenShowsPaidMenu(drawn: string): boolean {
  // The lines left out can be a menu too: the screen counts as drawn as well.
  // Bounded, as it is read again and again and a line can be of any length.
  const screen = drawn.split('\n').slice(-SCREEN_LINES_MAX).map((l) => l.slice(0, SCREEN_COLS_MAX)).join('\n')
  return [false, true].some((cursorless) => endsOnPaidMenu(screen, cursorless, true) || endsOnPaidMenu(withoutStatusLines(screen, cursorless), cursorless, false))
}

const SCREEN_LINES_MAX = 200
const SCREEN_COLS_MAX = 500

/** `cursorless`: a numbered menu under every cursor on screen, so none of them is its own.
 *  `whole`: nothing was taken off the screen, so its last line names the keys however it puts them. */
function endsOnPaidMenu(screen: string, cursorless: boolean, whole: boolean): boolean {
  const lines = screen.split('\n').map((l) => l.replace(/│/g, ' ').trimEnd()).filter((l) => l.trim())
  let options = parseMenuOptions(screen)
  const all = numberedRows(screen)
  if (all.length > options.length && options.every((o, i) => o === all[i])) options = all
  const lastCursor = lines.findLastIndex((l) => MENU_CURSOR_ROW.test(l))
  const last = lines.at(-1) ?? ''
  const namesKeys = /\benter\b|\besc\b(?! (?:to )?interrupt)|↵|↑(?!\s*\d)/i.test(last) && !INPUT_KEYS.test(last)
  if (cursorless && (lastCursor < 0 || (!(whole && namesKeys) && menuKeysAt(lines, whole).at < lines.length - 1)
    || lastCursor >= lines.findLastIndex((l) => NUMBERED_ROW.exec(l)?.[1] === '1'))) return false
  const cursorAt = cursorless ? -1 : lastCursor
  const cursor = lines[cursorAt]
  const keyHint = (MENU_KEYS.test(last) || namesKeys) && (!!cursor || whole || !tellsOfKeys(last))
  const numbered = !cursor || options.some((o) => cursor.includes(o))
  if (!numbered) options = keyHint ? cursorRows(screen) : []
  if (!options.length || (!cursor && !keyHint)) return false
  // Told by its keys, not by a cursor on a numbered row: they come right under it.
  if ((!cursor || !numbered) && lines.length - 2 - lines.findLastIndex((l) => l.includes(options.at(-1)!)) > ROW_NOTE_LINES) return false
  // The question: the three lines above the first row. Without numbers it can
  // sit right on the rows and be read as one, so all down to the cursor count.
  const label = (l: string): string => l.replace(/^[^\p{L}\p{N}]*(?:1[.)\]]?\s+[^\p{L}\p{N}]*)?/u, '')
  const row = lines.findLastIndex((l) => /^[^\p{L}\p{N}]*1[.)\]]\s/u.test(l) || label(l) === label(options[0]))
  const first = row < 0 ? Math.max(cursorAt, 0) : row
  const question = lines.slice(Math.max(0, first - (row < 0 ? options.length : 0) - MENU_HEADING_LINES), numbered ? first : cursorAt).map((l) => l.trim()).join('\n')
  const below = (option: string): string => lines[lines.findLastIndex((l) => l.includes(option)) + 1] ?? ''
  return paidMenuRows(question, options.map((o) => [o, NUMBERED_ROW.test(below(o)) ? '' : below(o).trim()])).length > 0
}

const NAMES_PAYING = new RegExp([
  /[$€£¥￥]\s?\d|\b\d+(?:[.,]\d+)?\s?(?:usd|eur|gbp|twd|jpy)\b/,
  /\bpay(?:s|ing|ments?)?\b|\bpurchas(?:e|es|ing)\b|\bbilling\b|\bbuy(?:ing)?\b|\bsubscri(?:be|bing|ptions?)\b|\bcheckout\b|\btrial\b/,
  /\badd (?:(?:a|your|another|new|credit|debit|payment|bank) )*card\b|\b(?:choose|select|pick|change) (?:(?:a|your|another|the|new) )*(?:plan|subscription)\b|\bhow much\b[^\n]*\badd\b/,
  /付款|付費|付费|購買|购买|訂閱|订阅|試用|试用|信用卡|支払|購入|결제|구매|구독/,
].map((sign) => sign.source).join('|'), 'i')
/** An approval that asks to pay, in the line that asks: its command and the files it names are not read. */
const ASKS_TO_PAY = /(?:^|[\s(])(?:pay(?:ing|ments?)?|purchas(?:e|es|ing)|buy(?:ing)?|subscri(?:be|bing|ptions?)|upgrade to|trial|charge)(?=[\s?？,]|$)|(?:^|\s)[$€£¥]\d|付款|付費|付费|購買|购买|訂閱|订阅/i
/** A row of an approval that names what it lets through: a command or a path, not a price. */
const ROW_NAMES_A_TOOL = /\b(?:don['’]?t|do not) ask\b|\b(?:always|allow)\b|`|(?:^|[\s("'])(?:~|\.{1,2})?[\\/]\w/i
const BOX_SIDES = /^\s*[│┃║|]|[│┃║|]\s*$/g
const RULE_LINE = /^[\s\p{P}\p{S}]*[─━═╌┄-]{3}[\s\p{P}\p{S}]*$/u

/** The line of a row: the one of that text; else, wherever a vendor puts it, one with the text in it. */
function rowAt(lines: readonly string[], option: string): number {
  const label = (l: string): string => l.replace(/^[^\p{L}\p{N}]*(?:\d+[.)\]]?\s+[^\p{L}\p{N}]*)?/u, '')
  return [
    (l: string) => label(l) === label(option), (l: string) => l.includes(option),
  ].reduce((found, is) => (found >= 0 ? found : lines.findLastIndex((l) => !!l.trim() && is(l))), -1)
}

/** Whether anything on screen names a price or paying. */
export const namesPaying = (screen: string): boolean => [NAMES_PAYING, ASKS_TO_PAY].some((words) => words.test(screen.replace(/\s+/g, ' ')))

/** Whether a menu speaks of paying, in its own question or rows, whatever it is that
 *  pays. The question is what stands right above the rows, up to a blank line or, where
 *  a rule or a box starts it, up to that; the talk further up is no part of it.
 *  `approval`: it is drawn as an approval box, of which only the line right above
 *  the rows counts, when it asks, and the rows that name no command or path. */
export function menuSpeaksOfPaying(screen: string, options: readonly string[], approval = false): boolean {
  if (!options.length) return false
  const lines = screen.split('\n').map((l) => l.replace(BOX_SIDES, '').trimEnd())
  const at = (option: string): number => rowAt(lines, option)
  const first = at(options[0])
  if (first < 0) return NAMES_PAYING.test(options.join('\n'))
  let from = first
  while (from > 0 && !lines[from - 1].trim()) from--
  const rule = lines.findLastIndex((l, i) => i < from - 1 && i >= first - 12 && RULE_LINE.test(l))
  if (rule >= 0) from = rule + 1
  else while (from > 0 && lines[from - 1].trim()) from--
  if (approval) {
    if (options.some((o) => ASKS_TO_PAY.test(o) && !ROW_NAMES_A_TOOL.test(o))) return true
    const asked = lines.slice(from, first).findLast((l) => l.trim()) ?? ''
    return /[?？]\s*$/.test(asked) && ASKS_TO_PAY.test(asked)
  }
  const last = Math.max(first, at(options[options.length - 1]))
  // What a row says of itself can stand on the line below it; the key hint and a status line do not count.
  const under = lines[last + 1] ?? ''
  const own = [...lines.slice(from, last + 1), ...(MENU_KEY_HINT.test(under) || !/^\s{2}/.test(under) ? [] : [under]), ...options]
  return own.some((l) => NAMES_PAYING.test(l)) || NAMES_PAYING.test(own.join(' ').replace(/\s+/g, ' '))
}

const PRICE = /[$€£¥￥]\s?\d|\d\s?(?:usd|eur|gbp|twd|jpy)\b|\d\s?元/i
/** Beside a paid row only: too common in an approval or a menu of its own (ASKS_TO_PAY). */
const ASKS_TO_PAY_TOO = /\bupgrad(?:e|ing)\b|\b(?:charged|billed|paid|subscribed)\b|\badd (?:\d[\d,]* )?(?:more )?(?:funds|credits?)\b|升級|升级|加值|儲值|储值|充值/i
const IS_CHARGED = /\b(?:be|get) (?:charged|billed)\b|\bcharge you/i
const QUESTION_MARK = /\?(?=[\s)\]*"'”’]|$)|？/
/** Asks what to do, not whether to: what was spent so far may stand above it. */
const OPEN_QUESTION = /^\W*(?:what|how|which)\b|什麼|什么|怎麼|怎么|如何/i

/** Whether the question above a menu's rows asks to pay: the nearest words with a
 *  question in them, on however many lines, when their last question speaks of paying
 *  or a price or a charge stands with them. Of a question to say yes to, the words
 *  before and after it count too. A "Select an option:" or a rule may stand below it. */
function asksToPay(above: readonly string[]): boolean {
  const parts = above.map((l) => (RULE_LINE.test(l) ? '' : l)).join('\n').split(/\n\s*\n/).map((part) => part.replace(/\s+/g, ' ').trim()).filter(Boolean)
  const at = parts.findLastIndex((part) => QUESTION_MARK.test(part))
  if (at < 0) return false
  // No sentence ends at "$20.50", "example.com", "Inc. now" or "? (y/n)".
  const asked = parts[at].split(/(?<=[.!?])\s+(?![a-z(])|(?<=[。！？])/).findLast((sentence) => QUESTION_MARK.test(sentence)) ?? parts[at]
  const told = OPEN_QUESTION.test(asked) ? parts[at] : parts.slice(Math.max(0, at - 1), at + 2).join(' ')
  return PRICE.test(told) || IS_CHARGED.test(told) || [NAMES_PAYING, ASKS_TO_PAY, ASKS_TO_PAY_TOO].some((sign) => sign.test(asked))
}

/** Whether a row that is not known to spend money speaks of paying, in the row or
 *  in what stands under it, or answers a question that asks to pay. */
export function otherRowsSpeakOfPaying(screen: string, options: readonly string[]): boolean {
  const lines = screen.split('\n').map((l) => l.replace(BOX_SIDES, '').trimEnd())
  const starts = options.map((option) => rowAt(lines, option))
  // A first row that is not found is looked for by the next: never taken for no question.
  const first = starts.find((at) => at >= 0) ?? lines.length
  if (asksToPay(lines.slice(Math.max(0, first - 12), first))) return true
  return options.some((option, i) => {
    if (isPaidOption(option)) return false
    const row = [option]
    for (let at = starts[i] + 1; starts[i] >= 0 && /^\s{2}/.test(lines[at] ?? '') && !starts.includes(at) && !MENU_KEY_HINT.test(lines[at]); at++) row.push(lines[at])
    return NAMES_PAYING.test(row.join(' ').replace(/\s+/g, ' '))
  })
}

/** claude's and codex's menus: the last numbered run, or Claude's unnumbered
 *  "Adding a new directory" dialog. */
function classicMenu(screen: string): string[] {
  const options = parseMenu(screen).options
  return options.length ? options : (readStartupPrompt('claude', screen)?.options ?? [])
}

/** The rows of an arrow, boxed, bare-number or question-tab menu on screen,
 *  [] for none. */
function vendorShapedMenu(screen: string): string[] {
  for (const read of [
    () => parseQuestionTabs(screen)?.options ?? [],
    () => parseArrowMenu(screen).options,
    () => parseBoxedMenu(screen),
    () => parseMcodeMulti(screen)?.options ?? [],
    () => parseBareNumberMenu(screen),
  ]) {
    const options = read()
    if (options.length) return options
  }
  return []
}

/** The menu an answer to `agentKey` is worked out on: that vendor's own reader
 *  only, never another vendor's shape. */
function vendorMenu(agentKey: string, screen: string): string[] {
  if (ARROW_ROW_VENDORS.has(agentKey)) return parseArrowMenu(screen).options
  if (BOXED_ROW_VENDORS.has(agentKey)) return parseBoxedMenu(screen)
  const multi = agentKey === 'mcode' ? parseMcodeMulti(screen) : null
  if (multi) return multi.options
  if (BARE_NUMBER_VENDORS.has(agentKey)) return parseBareNumberMenu(screen)
  const page = QUESTION_TAB_VENDORS.has(agentKey) ? parseQuestionTabs(screen) : null
  if (page) return page.options
  if (HINTED_MENU_VENDORS.has(agentKey) || NUMBERED_MENU_VENDORS.has(agentKey)) return parseMenu(screen).options
  return classicMenu(screen)
}

const BARE_NUMBER_ROW = /^(?:›\s*)?(\d)\s+(\S.*?)$/

/** The last run 1, 2, 3 … of BARE_NUMBER_VENDORS rows, their box sides cut off;
 *  the hint a row draws under the cursor is skipped. */
function parseBareNumberMenu(screen: string): string[] {
  if (!vendorPromptOnScreen(BARE_NUMBER_VENDORS, screen)) return []
  let run: string[] = []
  let best: string[] = []
  for (const line of screen.split('\n')) {
    const m = BARE_NUMBER_ROW.exec(line.trim().replace(/^│|│$/g, '').trim())
    if (!m) continue
    const n = Number(m[1])
    if (n === 1) run = [m[2]]
    else if (n === run.length + 1) run.push(m[2])
    else continue
    best = run
  }
  return best.length >= 2 ? [...best] : []
}

/** Whether one of `vendors`' prompts is on screen. */
const vendorPromptOnScreen = (vendors: Set<string>, screen: string): boolean => {
  const flat = screen.replace(/\s+/g, ' ')
  return AGENT_SPECS.some((s) => vendors.has(s.agentKey) && !!s.awaitingInput?.pattern.test(flat))
}

// mcode 0.4.12's multi-select Ask page, from its launcher chunk: rows
// "→ ● 1  label" ("○" unticked, "→" the cursor) and an "o  Other…" row, in a
// box over "↑↓ move · Space toggle · Enter send" ("next" before the last step).
const MCODE_MULTI_FOOTER = /↑↓ move · Space toggle · Enter (?:send|next)\b/
const MCODE_MULTI_ROW = /^(?:→\s+)?([●○])\s+(\d)\s+(\S.*?)$/
const MCODE_MULTI_OTHER = /^(?:→\s+)?o\s+Other…$/
const MCODE_PROMPT_LINE = /◆ Approval required|↑\/↓ choose · Enter confirm|↑↓ move · 1-\d+ select/

/** The mcode multi-select page at the bottom of the screen, or null: its rows
 *  as "[✓] label" / "[ ] label" (the shape the chat relay reads as a
 *  multi-select menu), then "[ ] Other…" when it draws one (the relay's
 *  free-text row), and the ticked ones.
 *  A page with rows scrolled out of view ("… n more below") is not read, nor
 *  one under another mcode prompt. */
export function parseMcodeMulti(screen: string): { options: string[]; ticked: number[]; other: boolean } | null {
  const lines = screen.split('\n')
  let at = lines.length - 1
  while (at >= 0 && !MCODE_MULTI_FOOTER.test(lines[at])) at--
  if (at < 0 || lines.slice(at + 1).some((l) => MCODE_PROMPT_LINE.test(l))) return null
  const rows: { tick: boolean; n: number; label: string }[] = []
  let top = false
  let other = false
  for (let i = at - 1; i >= 0; i--) {
    const line = lines[i].trim()
    if (line.startsWith('╭')) {
      top = true
      break
    }
    const row = line.replace(/^│|│$/g, '').trim()
    if (/^… \d+ more (?:above|below)$/.test(row)) return null
    if (MCODE_MULTI_OTHER.test(row)) {
      other = true
      continue
    }
    const m = MCODE_MULTI_ROW.exec(row)
    if (m) rows.unshift({ tick: m[1] === '●', n: Number(m[2]), label: m[3] })
  }
  if (!top || !rows.length || rows.some((r, i) => r.n !== i + 1)) return null
  return {
    options: [...rows.map((r) => `${r.tick ? '[✓]' : '[ ]'} ${r.label}`), ...(other ? ['[ ] Other…'] : [])],
    ticked: rows.flatMap((r, i) => (r.tick ? [i] : [])),
    other,
  }
}

/** Between the toggles on mcode's multi-select page: the same rows and the
 *  same prompt around them, the boxes and the cursor aside. */
function sameMcodeMulti(before: string, screen: string): boolean {
  const now = parseMcodeMulti(screen)
  const was = parseMcodeMulti(before)
  if (!now || !was) return false
  const label = (o: string) => squash(o.replace(CHECKBOX, ''))
  const prompt = (text: string) => squash(awaitingPromptText(text).replace(/→ /g, '  ').replace(/[●○](?= \d )/g, '○'))
  return (
    now.options.length === was.options.length &&
    was.options.every((o, i) => label(o) === label(now.options[i])) &&
    prompt(before) === prompt(screen)
  )
}

/** The rows of the last box drawn above a BOXED_ROW_VENDORS menu's help line
 *  ("↑↓ navigate · Enter select"), a row wrapped onto the next one rejoined. */
function parseBoxedMenu(screen: string): string[] {
  if (!vendorPromptOnScreen(BOXED_ROW_VENDORS, screen)) return []
  const lines = screen.split('\n')
  let at = lines.length - 1
  while (at >= 0 && !/↑↓ navigate · Enter select/.test(lines[at])) at--
  while (at >= 0 && !lines[at].trimStart().startsWith('╰')) at--
  const options: string[] = []
  for (let i = at - 1; i >= 0 && lines[i].trimStart().startsWith('│'); i--) {
    const row = lines[i].trim().replace(/^│|│$/g, '').trim()
    if (!row) continue
    if (!/^[A-Z]/.test(row) && options.length) options[0] = `${row} ${options[0]}`
    else options.unshift(row)
  }
  return options.length >= 2 && options.length <= 9 ? options : []
}

/** One page of kimi's question dialog: its tab bar (which question, and which
 *  are answered), its question (or the Submit tab's title), its rows (a
 *  multi-select page's with their "[✓]" / "[ ]" box) and the "→" row. */
interface QuestionTabs {
  tabs: string
  question: string
  options: string[]
  cursor: number
  multi: boolean
  submit: boolean
}

const QUESTION_HINT = /^\s*(?:↑↓ select\s+1(?:-\d)?\s+\/\s+↵ (choose|toggle)|type answer\s+↵ save|↑↓ select\s+1\/2 choose\s+↵ confirm)\b/
// kimi's approval panel: its "▶ n." cursor row or its help line.
const APPROVAL_PANEL_LINE = /^\s*▶ \d\. |↑\/↓ select · [\d/]+ choose · ↵ confirm/
const QUESTION_ROW = /^\s*(?:→\s+)?\[(\d)\]\s+(\S.*?)\s*$/
const QUESTION_BOX = /^\s*(\[[✓ ]\])\s+(\S.*?)\s*$/

/** The last page of a QUESTION_TAB_VENDORS question dialog on screen: the
 *  " question" line under a rule, the tab bar, the question, the rows down to
 *  the page's help line and the rule closing it. Null for anything else, and
 *  when an approval panel is drawn below it. */
function parseQuestionTabs(screen: string): QuestionTabs | null {
  if (!vendorPromptOnScreen(QUESTION_TAB_VENDORS, screen)) return null
  const lines = screen.split('\n')
  let hint = lines.length - 1
  while (hint >= 0 && !QUESTION_HINT.test(lines[hint])) hint--
  if (hint < 0 || !/^─+$/.test(lines[hint + 1]?.trim() ?? '')) return null
  // A page left higher up is not the prompt when kimi's approval panel is
  // drawn under it: the lowest prompt on screen is the live one.
  if (lines.slice(hint + 1).some((l) => APPROVAL_PANEL_LINE.test(l))) return null
  let top = hint
  while (top > 0 && !(lines[top].trim() === 'question' && /^─+$/.test(lines[top - 1].trim()))) top--
  if (top <= 0) return null
  const body = lines.slice(top + 1, hint).filter((l) => l.trim())
  const [tabs, question] = [body[0], body[1]]
  if (!tabs || !question) return null
  const submit = /1\/2 choose/.test(lines[hint])
  const options: string[] = []
  let cursor = -1
  let multi = false
  for (const line of body.slice(2)) {
    const box = QUESTION_BOX.exec(line)
    const row = box ? null : QUESTION_ROW.exec(line)
    if (box) {
      multi = true
      options.push(`${box[1]} ${box[2]}`)
    } else if (row && Number(row[1]) === options.length + 1) {
      if (line.trimStart().startsWith('→')) cursor = options.length
      options.push(row[2])
    }
  }
  if (options.length < 2 || options.length > 9 || (!multi && cursor < 0)) return null
  return { tabs: squash(tabs), question: squash(question), options, cursor, multi, submit }
}

/** A QUESTION_TAB_VENDORS page, answered from a chat. A row's digit picks it
 *  and the dialog moves on; "Other" takes its digit, the text, Enter; a
 *  multi-select page takes the digits of the boxes that differ, then Tab to
 *  the next page; the Submit tab takes "1" (Submit) or "2" (Cancel). Esc is
 *  never pressed: it would throw every answer given so far away. */
function questionTabKeys(agentKey: string, page: QuestionTabs, answer: PaneAnswer, allowPermanent = false): AnswerKeys {
  const { options } = page
  const digit = (i: number) => String(i + 1)
  const inRange = (n: number) => Number.isInteger(n) && n >= 1 && n <= options.length
  if (answer.kind === 'permission') {
    if (page.multi || page.submit) return { ok: false, error: 'this page takes an option, not allow or deny' }
    const at = options.findIndex((o) => (answer.choice === 'allow' ? /^yes\b/i : /^no\b/i).test(o))
    if (at < 0) return { ok: false, error: `no ${answer.choice === 'allow' ? '"Yes"' : '"No"'} row on the menu` }
    return { ok: true, keys: digit(at) }
  }
  if (answer.kind === 'question') {
    if (page.multi) return { ok: false, error: 'this page takes the boxes to tick' }
    if (!inRange(answer.option)) return { ok: false, error: `option ${answer.option} is not on the menu (1–${options.length})` }
    const n = answer.option - 1
    if (!allowPermanent && allowsPermanently(agentKey, options, n)) return { ok: false, error: `option ${n + 1} allows permanently` }
    if (!isFreeText(options[n]) || page.submit) {
      if (answer.text !== undefined) return { ok: false, error: `option ${n + 1} takes no text` }
      return { ok: true, keys: digit(n) }
    }
    const typed = answer.text === undefined ? '' : typedText(answer.text)
    if (!typed) return { ok: false, error: `option ${n + 1} takes text` }
    return steps([digit(n), typed, '\r'])
  }
  if (answer.kind !== 'multi') return { ok: false, error: 'this page takes an option' }
  if (!page.multi) return { ok: false, error: 'this page takes one option' }
  const want = new Set(answer.options)
  if (!want.size) return { ok: false, error: 'no option picked' }
  for (const n of want) {
    if (!inRange(n)) return { ok: false, error: `option ${n} is not a box on the menu` }
    if (!allowPermanent && allowsPermanently(agentKey, options, n - 1)) return { ok: false, error: `option ${n} allows permanently` }
  }
  const free = options.findIndex((o) => isFreeText(o))
  const typed = answer.text === undefined ? '' : typedText(answer.text)
  if (answer.text !== undefined && !typed) return { ok: false, error: 'the text is empty' }
  if (typed ? free < 0 || !want.has(free + 1) : free >= 0 && want.has(free + 1)) {
    return { ok: false, error: 'free text goes with the "Other" row, and only there' }
  }
  const keys: string[] = []
  options.forEach((o, i) => {
    const ticked = o.startsWith('[✓]')
    if (i === free && typed) keys.push(...(ticked ? [digit(i), digit(i)] : [digit(i)]), typed, '\r')
    else if (want.has(i + 1) !== ticked) keys.push(digit(i))
  })
  return steps([...keys, '\t'])
}

/** Between the steps of a QUESTION_TAB_VENDORS answer: the same question on
 *  the same tab (the tab bar unchanged), with the same rows; only the boxes
 *  and the "Other" row's text may differ. */
function sameQuestionTab(was: QuestionTabs, now: QuestionTabs | null): boolean {
  const label = (o: string) => squash(o.replace(CHECKBOX, ''))
  return (
    !!now &&
    now.tabs === was.tabs &&
    now.question === was.question &&
    now.submit === was.submit &&
    now.multi === was.multi &&
    now.options.length === was.options.length &&
    was.options.every((o, i) => isFreeText(o) || label(o) === label(now.options[i]))
  )
}

const ARROW_ROW = /^( *)→ (\S.*?)\s*$/

/** An unnumbered menu with "→" on the selected row and the other rows indented
 *  under its label: the last such run on screen, and the cursor's row in it.
 *  Read only while an ARROW_ROW_VENDORS prompt is on screen, so an arrow in
 *  ordinary output is never taken for a menu. */
function parseArrowMenu(screen: string): { options: string[]; cursor: number } {
  const none = { options: [], cursor: -1 }
  if (!vendorPromptOnScreen(ARROW_ROW_VENDORS, screen)) return none
  const lines = screen.split('\n')
  let at = lines.length - 1
  while (at >= 0 && !ARROW_ROW.test(lines[at])) at--
  if (at < 0) return none
  const m = ARROW_ROW.exec(lines[at])!
  const pad = ' '.repeat(m[1].length + 2)
  const isRow = (line: string | undefined) => !!line && line.startsWith(pad) && /\S/.test(line[pad.length] ?? '')
  let start = at
  while (isRow(lines[start - 1])) start--
  let end = at
  while (isRow(lines[end + 1])) end++
  const options = lines.slice(start, end + 1).map((l, i) => (start + i === at ? m[2] : l.trim()))
  return options.length >= 2 && options.length <= 9 ? { options, cursor: at - start } : none
}

/** Whether option `n` (0-based) lets later prompts through too: the CLI's
 *  own marking or its wording, whichever says so (optionScopesFor). Such a
 *  row is pressed only with `allowPermanent`, the user's own answer from a
 *  private chat. */
function allowsPermanently(agentKey: string, options: readonly string[], n: number): boolean {
  return permanentRow(optionScopesFor(agentKey, options)[n], options[n])
}

const HINT = /\(([^()]+)\)\s*$/
// The only keys an answer from here presses off an option's hint: tab and
// shift+tab (cursor's allowlist and Run Everything) and any other key are
// never sent, whatever the screen says.
const HINT_KEYS: Record<string, string> = { y: 'y', n: 'n', esc: '\x1b' }
const DENY_OPTION = /^(?:no|skip|abort|reject|deny|decline|cancel)\b/i

/** The key an option names after its label ("(y)", "(esc or n)": the first). */
function hintKey(option: string): string | null {
  const key = HINT.exec(option)?.[1].split(/\s+or\s+/)[0].trim().toLowerCase() ?? ''
  return HINT_KEYS[key] ?? null
}

/** An ARROW_MENU_VENDORS menu: the arrows from the "→" row to the one asked
 *  for, then Enter; "deny" is Esc, the menu's own cancel. */
function arrowMenuKeys(agentKey: string, screen: string, answer: PaneAnswer, allowPermanent = false): AnswerKeys {
  if (answer.kind === 'multi' || (answer.kind === 'question' && answer.text !== undefined)) {
    return { ok: false, error: `unsupported for ${agentKey}` }
  }
  const { options, cursor } = parseArrowMenu(screen)
  if (!options.length) return { ok: false, error: 'no option menu on screen' }
  if (answer.kind === 'permission' && answer.choice === 'deny') return { ok: true, keys: ESC }
  const n = answer.kind === 'permission' ? 0 : answer.option - 1
  if (!Number.isInteger(n) || n < 0 || n >= options.length) {
    return { ok: false, error: `option ${n + 1} is not on the menu (1–${options.length})` }
  }
  if (!allowPermanent && allowsPermanently(agentKey, options, n)) {
    return { ok: false, error: n === 0 ? 'the first option allows permanently' : `option ${n + 1} allows permanently` }
  }
  return steps([...moves(cursor, n), '\r'])
}

// NUMBERED_MENU_VENDORS rows whose digit opens a screen of their own that
// Enter then confirms, with no text typed (read from each CLI's source): kimi
// 0.39.0's "Reject with feedback" opens a feedback line (Enter rejects);
// mcode 0.4.12's "Always allow matching actions" opens "◆ Save permission
// rule" (Enter saves and allows) and "Deny and guide MCode" "× Deny action"
// (Enter denies).
// Enter goes in only once that screen is up.
const FOLLOW_UP_ROWS: { vendor: string; row: RegExp; screen: RegExp; gone: RegExp }[] = [
  {
    vendor: 'kimi',
    row: /^Reject with feedback$/,
    screen: /▶ \d\. Reject with feedback\b.{0,400}?Type feedback · ↵ submit/,
    gone: /↑\/↓ select · [\d/]+ choose · ↵ confirm/,
  },
  {
    vendor: 'mcode',
    row: /^Always allow matching actions$/,
    screen: /◆ Save permission rule\b.{0,1200}?Enter save and allow · Esc go back/,
    gone: /◆ Approval required|↑\/↓ choose · Enter confirm/,
  },
  {
    vendor: 'mcode',
    row: /^Deny and guide MCode$/,
    screen: /╭─ × Deny action\b.{0,1200}?Enter deny · Esc go back/,
    gone: /◆ Approval required|↑\/↓ choose · Enter confirm/,
  },
]

/** A NUMBERED_MENU_VENDORS menu: a question's option is its digit, whatever
 *  it says (and Enter once the screen a FOLLOW_UP_ROWS row opens is up); a
 *  permission refusal is Esc, the menu's own refusal. */
function numberedMenuKeys(agentKey: string, screen: string, answer: PaneAnswer, allowPermanent = false): AnswerKeys {
  if (agentKey === 'mcode') {
    const multi = parseMcodeMulti(screen)
    if (answer.kind === 'clear-draft') return mcodeClearDraftKeys(screen, multi, answer.option)
    if (multi || answer.kind === 'multi') return mcodeMultiKeys(multi, answer)
    if (answer.kind === 'question') {
      const options = vendorMenu(agentKey, screen)
      const n = answer.option - 1
      const isOther = Number.isInteger(n) && n >= 0 && n < options.length && n <= 8 && FREE_TEXT.test(options[n])
      if (isOther) return answer.text === undefined ? OTHER_NEEDS_TEXT : typedOther(String(n + 1), answer.text)
      if (answer.text !== undefined) return { ok: false, error: 'only the "Other…" row takes text' }
    }
  }
  if (answer.kind === 'multi' || (answer.kind === 'question' && answer.text !== undefined)) {
    return { ok: false, error: `unsupported for ${agentKey}` }
  }
  const options = vendorMenu(agentKey, screen)
  if (!options.length) return { ok: false, error: 'no option menu on screen' }
  if (answer.kind === 'permission' && answer.choice === 'deny') return { ok: true, keys: ESC }
  const n = answer.kind === 'permission' ? 0 : answer.option - 1
  if (!Number.isInteger(n) || n < 0 || n >= options.length || n > 8) {
    return { ok: false, error: `option ${n + 1} is not on the menu (1–${options.length})` }
  }
  if (answer.kind === 'permission' && DENY_OPTION.test(options[n])) {
    return { ok: false, error: 'the first option is not an allow' }
  }
  if (!allowPermanent && allowsPermanently(agentKey, options, n)) {
    return { ok: false, error: n === 0 ? 'the first option allows permanently' : `option ${n + 1} allows permanently` }
  }
  const follow = FOLLOW_UP_ROWS.find((f) => f.vendor === agentKey && f.row.test(options[n]))
  if (follow) return steps([String(n + 1), '\r'], [null, { screen: follow.screen, gone: follow.gone }])
  return { ok: true, keys: String(n + 1) }
}

/** mcode's multi-select page: the digit of each box that differs from the
 *  answer (a digit toggles its box), then Enter. Each key goes in only once
 *  the boxes show as the keys before it left them: Enter with no box ticked
 *  would send the cursor's row alone. */
function mcodeMultiKeys(page: { options: string[]; ticked: number[]; other: boolean } | null, answer: PaneAnswer): AnswerKeys {
  if (!page) return { ok: false, error: 'this page takes one option' }
  if (answer.kind !== 'multi') return { ok: false, error: 'this page takes the boxes to tick' }
  const count = page.options.length - (page.other ? 1 : 0)
  // "Other…" answers alone: mcode sends its text, not the boxes with it.
  if (page.other && answer.options.includes(count + 1)) {
    if (answer.text === undefined) return OTHER_NEEDS_TEXT
    if (answer.options.length !== 1) {
      return { ok: false, error: 'mcode takes its "Other…" answer on its own', errorCode: 'other-alone' }
    }
    return typedOther('o', answer.text)
  }
  if (answer.text !== undefined) return { ok: false, error: 'only the "Other…" row takes text' }
  const want = [...answer.options].sort((a, b) => a - b)
  if (!want.length || want.some((o, i) => !Number.isInteger(o) || o < 1 || o > count || o === want[i - 1])) {
    return { ok: false, error: `options must be different rows of the menu (1–${count})` }
  }
  const target = new Set(want.map((o) => o - 1))
  let now = new Set(page.ticked)
  const keys: string[] = []
  const checks: (StepCheck | null)[] = [null]
  for (let i = 0; i < count; i++) {
    if (now.has(i) === target.has(i)) continue
    now = new Set(now)
    if (now.has(i)) now.delete(i)
    else now.add(i)
    keys.push(String(i + 1))
    checks.push({ ticked: [...now].sort((a, b) => a - b) })
  }
  return steps([...keys, '\r'], checks.slice(0, keys.length + 1))
}

// mcode's typing screen, which "Other…" opens: its help line under the box's
// rule, with the menu it came from gone.
const MCODE_TYPING: StepCheck = {
  // "Esc back" only: with "Esc cancel" (no menu behind it) Esc asks to drop
  // the whole question.
  screen: /├─+┤ │ Type your answer · Enter (?:send|next) · Esc back\b/,
  gone: /↑↓ move · (?:1-\d+ select|Space toggle)\b/,
}
const OTHER_NEEDS_TEXT: AnswerKeys = { ok: false, error: 'the "Other…" row takes the text to type' }

/** `key` (the "Other…" row's digit, or "o"), then the text pasted once mcode's
 *  typing screen is up, then Enter while it still is. One line only: a line
 *  break or another control character could press a key of its own. */
function typedOther(key: string, text: string): AnswerKeys {
  const line = text.trim()
  if (!line || /[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(text)) {
    return { ok: false, error: 'the answer must be one line of text' }
  }
  return steps([key, `\x1b[200~${line}\x1b[201~`, '\r'], [null, { ...MCODE_TYPING, empty: { back: ESC } }, MCODE_TYPING])
}

/** "/cancel <id>" from a chat: the "Other…" row's key opens the typing
 *  screen, Ctrl+E and Ctrl+U (mcode's line end and delete to line start)
 *  clear it, and Esc goes back to the menu only once the input row is seen
 *  empty. */
function mcodeClearDraftKeys(
  screen: string,
  multi: { options: string[]; other: boolean } | null,
  option: number,
): AnswerKeys {
  let key = ''
  if (multi) key = multi.other && option === multi.options.length ? 'o' : ''
  else {
    const options = vendorMenu('mcode', screen)
    const n = option - 1
    key = Number.isInteger(n) && n >= 0 && n < options.length && n <= 8 && FREE_TEXT.test(options[n]) ? String(option) : ''
  }
  if (!key) return { ok: false, error: `option ${option} is not the "Other…" row` }
  return steps([key, '\x05', '\x15', ESC], [null, MCODE_TYPING, MCODE_TYPING, { ...MCODE_TYPING, empty: { back: ESC } }])
}

/** The text in mcode's typing screen's input row, '' when it is empty, null
 *  when it cannot be read. mcode 0.4.12 draws that input with no prompt mark
 *  (prompt ""), as the box's last row, right above the "├─┤" rule over the
 *  help line. */
function mcodeTypedText(screen: string): string | null {
  const lines = screen.split('\n')
  let at = lines.length - 1
  while (at >= 0 && !/Type your answer · Enter (?:send|next)\b/.test(lines[at])) at--
  if (at < 2 || !/^├─+┤$/.test(lines[at - 1].trim())) return null
  const row = lines[at - 2].trim()
  return /^│.*│$/.test(row) ? row.slice(1, -1).trim() : null
}

/** A BOXED_ROW_VENDORS menu: the arrows from the bold row (`boldRow`) to the
 *  one asked for, each later key only while the bold row is where the last
 *  arrow put it, then Enter; "deny" is Esc, the menu's own cancel. With no
 *  bold row known, no key goes in but a refusal the user chose. */
function boldRowKeys(
  agentKey: string,
  screen: string,
  answer: PaneAnswer,
  boldRow: number | null | undefined,
  allowPermanent = false,
): AnswerKeys {
  if (answer.kind === 'multi' || (answer.kind === 'question' && answer.text !== undefined)) {
    return { ok: false, error: `unsupported for ${agentKey}` }
  }
  const options = vendorMenu(agentKey, screen)
  if (!options.length) return { ok: false, error: 'no option menu on screen' }
  if (answer.kind === 'permission' && answer.choice === 'deny') return { ok: true, keys: ESC }
  const n = answer.kind === 'permission' ? 0 : answer.option - 1
  if (!Number.isInteger(n) || n < 0 || n >= options.length) {
    return { ok: false, error: `option ${n + 1} is not on the menu (1–${options.length})` }
  }
  if (!allowPermanent && allowsPermanently(agentKey, options, n)) {
    return { ok: false, error: n === 0 ? 'the first option allows permanently' : `option ${n + 1} allows permanently` }
  }
  if (typeof boldRow !== 'number' || boldRow < 0 || boldRow >= options.length) {
    return { ok: false, error: 'the screen cannot be read safely; nothing was answered' }
  }
  if (boldRow === n) return { ok: true, keys: '\r' }
  const arrows = moves(boldRow, n)
  const step = n > boldRow ? 1 : -1
  return steps(
    [...arrows, '\r'],
    [null, ...arrows.map((_, i) => ({ boldRow: boldRow + step * (i + 1) }))],
  )
}

/** The one BOXED_ROW_VENDORS menu row drawn bold on screen, as an index into
 *  the menu `screen` shows; null when none or more than one is. `rows` are
 *  the terminal's styled rows (font-weight:bold marks a bold run). */
export function boldMenuRow(
  screen: string,
  rows: readonly { runs: readonly { text: string; style: string }[] }[],
): number | null {
  const options = parseBoxedMenu(screen).map(squash)
  if (!options.length) return null
  const bold = new Set<number>()
  for (const row of rows) {
    const text = row.runs.map((r) => r.text).join('').trim()
    if (!text.startsWith('│')) continue
    if (!row.runs.some((r) => /font-weight:\s*bold/.test(r.style) && /\p{L}/u.test(r.text.replace(/│/g, '')))) continue
    const inner = squash(text.replace(/^│|│$/g, ''))
    options.forEach((o, i) => {
      if (inner && (o === inner || o.startsWith(`${inner} `) || o.endsWith(` ${inner}`))) bold.add(i)
    })
  }
  return bold.size === 1 ? [...bold][0] : null
}

/** Whether `agentKey`'s menu cursor is read off the terminal's bold cells. */
export function readsBoldCursor(agentKey: string): boolean {
  return BOXED_ROW_VENDORS.has(agentKey)
}

/** A HINTED_MENU_VENDORS menu: "allow" is the first option, "deny" the first
 *  that refuses, and each answer presses the key its option names. */
function hintedMenuKeys(agentKey: string, screen: string, answer: PaneAnswer, allowPermanent = false): AnswerKeys {
  if (answer.kind === 'multi' || (answer.kind === 'question' && answer.text !== undefined)) {
    return { ok: false, error: `unsupported for ${agentKey}` }
  }
  const options = vendorMenu(agentKey, screen)
  if (!options.length) return { ok: false, error: 'no option menu on screen' }
  const press = (n: number): AnswerKeys => {
    if (!allowPermanent && allowsPermanently(agentKey, options, n)) {
      return { ok: false, error: n === 0 ? 'the first option allows permanently' : `option ${n + 1} allows permanently` }
    }
    const key = hintKey(options[n])
    return key ? { ok: true, keys: key } : { ok: false, error: `option ${n + 1} names no key` }
  }
  if (answer.kind === 'permission') {
    if (answer.choice === 'allow') {
      return hintKey(options[0]) === 'y' ? press(0) : { ok: false, error: 'the first option is not an allow' }
    }
    const deny = options.findIndex((o) => DENY_OPTION.test(o))
    return deny < 0 ? { ok: false, error: 'the menu has no "No" option' } : press(deny)
  }
  const n = answer.option
  if (!Number.isInteger(n) || n < 1 || n > options.length) {
    return { ok: false, error: `option ${n} is not on the menu (1–${options.length})` }
  }
  return press(n - 1)
}

/** The last numbered run and the index of the row the cursor is on (-1: none). */
function parseMenu(screen: string): { options: string[]; cursor: number; heading: string } {
  const lines = screen.split('\n')
  let run: string[] = []
  let runCursor = -1
  let runStart = 0
  let best: string[] = []
  let cursor = -1
  let start = 0
  for (const [at, line] of lines.entries()) {
    // Row 1 is out of view above an "↑" row: what was read so far is an older list.
    if (MORE_ABOVE.test(line) && NUMBERED_ROW.test(line)) [run, best, cursor] = [[], [], -1]
    const m = MENU_LINE.exec(line)
    if (!m) continue
    const n = Number(m[1])
    if (n === 1) {
      run = [m[2]]
      runCursor = -1
      runStart = at
    } else if (n === run.length + 1) {
      run.push(m[2])
    } else {
      continue
    }
    if (CURSOR_LINE.test(line)) runCursor = run.length - 1
    best = run
    cursor = runCursor
    start = runStart
  }
  // The question above the menu: its nearest non-empty lines, without the
  // marks the tab header flips as the box's questions are answered.
  const heading = lines
    .slice(0, best.length ? start : 0)
    .filter((l) => l.trim())
    .slice(-MENU_HEADING_LINES)
    .map((l) => squash(l.replace(/[☐☑☒✓✔]/g, '')))
    .join('\n')
  return { options: [...best], cursor, heading }
}

const isFreeText = (option: string) => FREE_TEXT.test(option.replace(CHECKBOX, ''))

/** The menu at the bottom of the screen, as the answers above read it, for a
 *  person answering it in the Formatted view (components/RichPromptCard.vue):
 *  each option with whether it is a box, ticked, or the free-text row, and the
 *  row the cursor is on (-1: none). */
export function readMenu(screen: string): {
  options: { label: string; box: boolean; checked: boolean; freeText: boolean }[]
  cursor: number
  heading: string
} {
  const { options, cursor, heading } = parseMenu(screen)
  return {
    options: options.map((o) => ({
      label: CHECKBOX.test(o) ? o.replace(CHECKBOX, '').trim() : o,
      box: CHECKBOX.test(o),
      checked: CHECKED.test(o),
      freeText: isFreeText(o),
    })),
    cursor,
    heading,
  }
}

/** "↑ 3 more", "↓ 1 more": how many rows of a menu are out of view. */
const MORE_ROWS = /^\s*[↑↓]\s*\d+\s+more\b/

/** Whether the numbered rows at the bottom of the screen are a menu the CLI has
 *  open with rows scrolled out of view (Claude Code's model picker in a pane
 *  too short for it), for a pane whose status names no box: how many rows are
 *  out of view is written right above the rows in view or right under them,
 *  and the menu took the input box's place. With row 1 out of view `readMenu`
 *  reads no options and `menuIsOpen` no menu; the cursor's row may be out of
 *  view too. `screen` is the visible screen, frame rows included. */
export function menuIsScrolled(tail: string, screen: string): boolean {
  const lines = unframeScreen(tail).split('\n')
  const at = lines.findLastIndex((line) => NUMBERED_ROW.test(line))
  if (at < 0 || inputBoxRows(screen.split('\n')).size) return false
  // A row's own note is written under it, further in than its number.
  const indent = (line: string): number => line.search(/\S/)
  const number = lines[at].search(/\d/)
  const ofMenu = (line: string): boolean => !line.trim() || NUMBERED_ROW.test(line) || indent(line) > number
  const above = lines.slice(0, at).findLast((line) => !ofMenu(line))
  const below = lines.slice(at + 1).find((line) => !ofMenu(line))
  return [above, below].some((line) => !!line && MORE_ROWS.test(line))
}

/** Whether the numbered rows at the bottom of the screen are a menu the CLI has
 *  open, for a pane whose status names no box (/model reads as idle): its
 *  cursor is on one of them, no cursor is drawn below that, and it took the
 *  input box's place. A list in a reply has no cursor; one the user sent has
 *  the input line, or another menu's cursor, under it.
 *  `screen` is the visible screen, frame rows included. */
export function menuIsOpen(tail: string, screen: string): boolean {
  const shown = unframeScreen(tail)
  const { options, cursor } = readMenu(shown)
  const lowest = shown.split('\n').findLast((line) => CURSOR_LINE.test(line)) ?? ''
  return options.length > 1 && cursor >= 0 && MENU_LINE.test(lowest) && inputBoxRows(screen.split('\n')).size === 0
}

// Vendors that never ask with a numbered list: a row of choices, a select, a
// line taking y/n, a hotkey, a box whose row is bold, arrows on a "→" row.
const UNNUMBERED_PROMPT_VENDORS = new Set([
  ...CHOICE_ROW_VENDORS, ...SELECT_VENDORS, ...LINE_PROMPT_VENDORS, ...HOTKEY_VENDORS, ...BOXED_ROW_VENDORS, ...ARROW_ROW_VENDORS,
])
// The mark a CLI draws on the row its cursor is on, in or out of a box.
const ROW_MARK = /^\s*(?:[│┃║]\s*)?[❯›>▶⟩→❭▸]/
/** Whether the numbered rows `readMenu` finds on a waiting pane's screen are
 *  what `agentKey` asks with, not a list left in the conversation above the
 *  box it does ask with. That box is another one when the vendor never draws
 *  numbers, when one of the shaped menus is on screen, or when under the list
 *  sit rows of boxes, a marked row `readMenu` does not read ("▸ 1. Allow"), a
 *  marked row among options or, the list having no cursor, more text past an
 *  empty line. With the CLI's own input box up (`screen`, the
 *  frames still on it) there is no such box: it asked in words, and the list
 *  is still what it offers. */
export function menuIsAsked(agentKey: string, tail: string, screen: string): boolean {
  if (!readMenu(tail).options.length) return false
  if (vendorShapedMenu(tail).length) return false
  const lines = tail.split('\n')
  const first = lines.findLastIndex((line) => MENU_LINE.exec(line)?.[1] === '1')
  const last = lines.findLastIndex((line) => MENU_LINE.test(line))
  const under = (test: (line: string, at: number) => boolean): boolean => lines.some((line, at) => at > first && !MENU_LINE.test(line) && test(line, at))
  if (under((line) => ROW_MARK.test(line) && /^[^\p{L}\d]*\d[.)\]]?\s/u.test(line))) return false
  if (inputBoxRows(screen.split('\n')).size) return true
  if (UNNUMBERED_PROMPT_VENDORS.has(agentKey)) return false
  // A menu whose first row is marked with a dot is read from its second row,
  // onto the end of the list above it.
  if (under((line) => /^\s*(?:[│┃║]\s*)?[●◉•]\s*\d[.)]?\s/.test(line))) return false
  // No cursor on the list, and past an empty line under it more is written:
  // a prompt of some other shape (rows marked by colour, a code to paste, a
  // line taking y/n).
  const gap = lines.findIndex((line, at) => at > last && !line.trim())
  if (readMenu(tail).cursor < 0 && gap >= 0 && lines.slice(gap).some((line) => line.trim())) return false
  const option = (line: string | undefined): boolean => !!line?.trim() && !RULE_LINE.test(line) && !ROW_MARK.test(line)
  return !under((line, at) => at > last && (CHECKBOX.test(line) || (ROW_MARK.test(line) && (option(lines[at - 1]) || option(lines[at + 1])))))
}

// Bidi controls and zero-width characters. Keep in sync with _INVISIBLE_RE in
// backend/agent_team_backend/channels/relay.py.
const INVISIBLE = /[\u061c\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/g

/** Text without bidi controls and zero-width characters, for showing a
 *  prompt's words as they read (a label can't be made to look like another). */
export function withoutInvisible(text: string): string {
  return text.replace(INVISIBLE, '')
}

/** Free text as it is typed into a pane: one line (U+2028 / U+2029 too), no
 *  control or invisible characters. Never shortened: the pane gets all of it. */
export function typedText(text: string): string {
  return text
    .replace(INVISIBLE, '')
    // eslint-disable-next-line no-control-regex
    .replace(/[\x00-\x1f\x7f-\x9f\u2028\u2029]/g, ' ')
    .split(/\s+/)
    .filter(Boolean)
    .join(' ')
}

/** Arrow presses that move the cursor from row `from` to row `to`. */
export function moves(from: number, to: number): string[] {
  return Array<string>(Math.abs(to - from)).fill(to > from ? DOWN : UP)
}

/** Between the steps of an answer: the pane still waits on the question and
 *  menu the steps were worked out for (`before`, the screen they were read
 *  from). Only box marks, the cursor and the "Other" row's text may change;
 *  anything else (answered at the keyboard, the box's next question even with
 *  the same options, the idle input box) stops the rest, so typed text and
 *  Enter never land outside the box. */
export function stillOnMenu(before: string, displayStatus: string | undefined, screen: string): boolean {
  if (displayStatus !== 'awaiting') return false
  const page = parseQuestionTabs(before)
  if (page) return sameQuestionTab(page, parseQuestionTabs(screen))
  if (parseMcodeMulti(before)) return sameMcodeMulti(before, screen)
  // A vendor-shaped menu (arrow, boxed or bare-number rows) has no numbered run
  // for the check below, which would then pass on any screen: the same rows
  // and the same prompt around them, the "→" mark aside, are required instead.
  // Both checks hold where both apply, so a numbered list elsewhere on screen
  // cannot stand in for the box, nor a quoted box for the numbered menu.
  const shaped = vendorShapedMenu(before)
  if (shaped.length) {
    const prompt = (text: string) => squash(awaitingPromptText(text).replace(/→ /g, '  '))
    const now = vendorShapedMenu(screen)
    if (!(now.length === shaped.length && shaped.every((o, i) => squash(o) === squash(now[i])) && prompt(before) === prompt(screen))) {
      return false
    }
  }
  const was = parseMenu(before)
  // goose's select has no numbers, so the numbered reader sees nothing on it.
  if (!was.options.length && readSelect(before).rows.length) return stillOnSelect(before, screen)
  const now = parseMenu(screen)
  const label = (o: string) => squash(o.replace(CHECKBOX, ''))
  return (
    now.heading === was.heading &&
    now.options.length === was.options.length &&
    was.options.every((o, i) => isFreeText(o) || label(o) === label(now.options[i]))
  )
}

// How many more step gaps a `screen` check waits for that screen to come up,
// and how many lines at the bottom it reads.
const SCREEN_CHECK_TRIES = 25
const SCREEN_CHECK_LINES = 14

/** Writes an answer's steps in order, `gapMs` apart. Every step after the first
 *  (each typed text and each Enter included) goes in only while `stillOnMenu`
 *  holds for the screen `read` returns then; otherwise it stops with
 *  'prompt-changed' and nothing more is written ('draft-present' for text
 *  left in mcode's typing box, after the step check's `back` key). */
export async function writeAnswerSteps<R extends { ok: boolean }>(opts: {
  steps: string[]
  /** The screen the steps were worked out from. */
  menu: string
  read: () => { displayStatus: string | undefined; screen: string }
  write: (data: string) => Promise<R>
  gapMs: number
  /** The check between steps; `stillOnMenu` unless given. */
  stillOn?: (before: string, displayStatus: string | undefined, screen: string) => boolean
  /** Checked right before step `index` goes in, the first included (the
   *  highlight on opencode/kilo's choice row); false stops the rest. */
  checkStep?: (index: number) => boolean
  /** Each step's own check (AnswerKeys.checks), made as well. */
  checks?: (StepCheck | null)[]
  /** The bold menu row now, for a `boldRow` check. */
  readBoldRow?: () => number | null
}): Promise<R | 'prompt-changed' | 'draft-present'> {
  const stillOn = opts.stillOn ?? stillOnMenu
  const [first, ...rest] = opts.steps
  if (opts.checkStep && !opts.checkStep(0)) return 'prompt-changed'
  let resp = await opts.write(first)
  for (const [i, data] of rest.entries()) {
    if (!resp.ok) break
    await new Promise((resolve) => setTimeout(resolve, opts.gapMs))
    const { displayStatus, screen } = opts.read()
    if (opts.checkStep && !opts.checkStep(i + 1)) return 'prompt-changed'
    const check = opts.checks?.[i + 1]
    if (check && 'screen' in check) {
      // The screen a row opens may take a few redraws to come up; it is the
      // bottom of the screen, and the menu it came from is gone.
      const up = (text: string) => {
        const tail = text.split('\n').slice(-SCREEN_CHECK_LINES).join(' ').replace(/\s+/g, ' ')
        return check.screen.test(tail) && !check.gone.test(tail)
      }
      let last = screen
      let seen = up(last)
      for (let t = 0; !seen && t < SCREEN_CHECK_TRIES; t++) {
        await new Promise((resolve) => setTimeout(resolve, opts.gapMs))
        last = opts.read().screen
        seen = up(last)
      }
      if (!seen) return 'prompt-changed'
      if (check.empty) {
        const typed = mcodeTypedText(last)
        if (typed !== '') {
          await opts.write(check.empty.back)
          return typed === null ? 'prompt-changed' : 'draft-present'
        }
      }
    } else if (check && 'ticked' in check) {
      // A toggle may take a redraw to show; the page must stay the same one.
      const shows = (r: { displayStatus: string | undefined; screen: string }) => {
        const t = stillOn(opts.menu, r.displayStatus, r.screen) ? parseMcodeMulti(r.screen)?.ticked : undefined
        return !!t && t.length === check.ticked.length && t.every((x, k) => x === check.ticked[k])
      }
      let seen = shows({ displayStatus, screen })
      for (let t = 0; !seen && t < SCREEN_CHECK_TRIES; t++) {
        await new Promise((resolve) => setTimeout(resolve, opts.gapMs))
        seen = shows(opts.read())
      }
      if (!seen) return 'prompt-changed'
    } else {
      if (!stillOn(opts.menu, displayStatus, screen)) return 'prompt-changed'
      if (check && opts.readBoldRow?.() !== check.boldRow) return 'prompt-changed'
    }
    resp = await opts.write(data)
  }
  return resp
}

// claude's /model picker (Claude Code 2.1.322). Its footer reads "Enter to
// set as default · s to use this session only · Esc to cancel": Enter (and a
// digit, which acts as Enter) saves the pick as the default for new sessions,
// while `s` switches only the running session. Only `s` is ever pressed.
const MODEL_PICKER_TITLE = /\bSelect model\b/
const MODEL_PICKER_SESSION_ONLY = /\bs to use this session only\b/

/** A picker row's name column: the text before its first double space (the
 *  Default row's description names a model too), without the current tick. */
function pickerName(option: string): string {
  return squash(option.split(/\s{2,}/)[0].replace(/[✔✓]/g, '')).toLowerCase()
}

/** True while claude's /model picker is on screen. */
export function onModelPicker(screen: string): boolean {
  return MODEL_PICKER_TITLE.test(screen) && parseMenu(screen).options.length > 0
}

// Claude Code's input prompt: a "❯" row with a full-width rule directly above
// and below it (an older boxed prompt draws the rules with ╭ ╰ and the row
// with │). First-run screens have no such frame: the text-style picker's
// dashed ╌ lines enclose a code preview, not the cursor row.
// Copied into menuShown() in platform/terminal/composables/useTerminal.ts: change both.
export const PROMPT_RULE = /^\s*[╭╰]?─{8,}/
export const PROMPT_ROW = /^\s*(?:│\s*)?[❯>](?:\s|$)/

/** True when the screen shows Claude Code's input prompt, ready for typing. */
export function atClaudeInputPrompt(screen: string): boolean {
  const lines = screen.split('\n')
  return lines.some((line, at) =>
    PROMPT_ROW.test(line) && PROMPT_RULE.test(lines[at - 1] ?? '') && PROMPT_RULE.test(lines[at + 1] ?? ''))
}

/** True when a menu cursor row (❯ outside the prompt frame) is on screen —
 *  numbered or not, like the first-run text-style picker. */
export function onCursorMenu(screen: string): boolean {
  const lines = screen.split('\n')
  return lines.some((line, at) =>
    CURSOR_LINE.test(line) && !PROMPT_RULE.test(lines[at - 1] ?? '') && !PROMPT_RULE.test(lines[at + 1] ?? ''))
}

/** Between the picker's keys: still the same picker, with the same rows.
 *  Reads the screen alone, since the picker is not an awaiting prompt. */
export function stillOnModelPicker(before: string, _displayStatus: string | undefined, screen: string): boolean {
  if (!MODEL_PICKER_TITLE.test(screen)) return false
  const was = parseMenu(before).options.map(pickerName)
  const now = parseMenu(screen).options.map(pickerName)
  return now.length === was.length && was.every((n, i) => n === now[i])
}

/** The keys that move the picker's cursor to the row named `label` and press
 *  `s`. A bare family ("Opus") takes the one row of that family on the list.
 *  Null when the picker, its `s` key, its cursor or the row (one under "More
 *  models" included) is not on screen. Never a digit and never Enter. */
export function modelPickerKeys(screen: string, label: string): string[] | null {
  if (!MODEL_PICKER_TITLE.test(screen) || !MODEL_PICKER_SESSION_ONLY.test(screen)) return null
  const { options, cursor } = parseMenu(screen)
  if (cursor < 0) return null
  const names = options.map(pickerName)
  const hits = names.flatMap((n, i) => (namesModel(n, label) ? [i] : []))
  if (!hits.length) return null
  // A bare family can show twice: a pane running a model outside the main
  // list gets a row of its own (Claude Code 2.1.337). The alias means the
  // newest one, as `--model opus` does.
  const newest = hits.reduce((a, b) => (newerVersion(names[b], names[a]) ? b : a))
  if (hits.length > 1 && /\d/.test(label)) return null
  return [...moves(cursor, newest), 's']
}

/** Text that says a model draws on extra usage or credits. */
export const marksExtraUsage = (text: string): boolean => /(?<!\b(?:no|without) )\b(?:extra usage|usage credits?|credits)\b/i.test(squash(text))

/** The picker marks the row `model` names so: that one is the user's to pick, at
 *  the computer. A "[1m]" id is the "1M context" row, a bare family its newest
 *  not named 1M, the row modelPickerKeys picks (its text may still say 1M),
 *  and the date on an id is left out. A model with no row of its own counts when
 *  the picker marks any, as it may be one of those. */
export function modelCostsExtra(picker: string, model: string): boolean {
  const label = claudePickerLabel(model.replace(/(?:[-@]\d{8})?(?:\[1m\])?\s*$/i, ''))
  // Each row with what a narrow pane wrapped under it.
  const rows = picker.split(/\n(?=[^\w\n]*\d\.\s)/).slice(1).map((r) => r.split(/\n\s*(?:\n|▸)/)[0])
    .map((row) => ({ row, name: pickerName(row.split('\n')[0].replace(/^\W*\d\.\s+/, '')) }))
  const oneM = /\[1m\]\s*$/i.test(model)
  const own = rows.filter(({ name }) => label && namesModel(name.replace(/ (?:\(1m|with 1m|·).*$/, ''), label))
    .filter(({ row, name }) => name.startsWith('default') ? !oneM : oneM ? /1m context/i.test(squash(row)) : !/\b1m\b/i.test(name))
  if (!own.length) return rows.some(({ row }) => marksExtraUsage(row))
  return marksExtraUsage(own.reduce((a, b) => (newerVersion(b.name, a.name) ? b : a)).row)
}

/** A lowercased model name ("sonnet 5.5") is `label`, a version of a bare
 *  family label ("Sonnet"), or the Default row for "Default". */
function namesModel(name: string, label: string): boolean {
  const want = squash(label).toLowerCase()
  if (want === 'default') return name === 'default' || name.startsWith('default (')
  return name === want || (!/\d/.test(want) && name.startsWith(`${want} `) && /^\d+(?:\.\d+)*$/.test(name.slice(want.length + 1)))
}

/** True when row name `a` ("opus 5.5") carries a higher version than `b`. */
function newerVersion(a: string, b: string): boolean {
  const version = (n: string) => (n.split(' ').pop() ?? '').split('.').map(Number)
  const [x, y] = [version(a), version(b)]
  for (let i = 0; i < Math.max(x.length, y.length); i++) {
    if ((x[i] ?? 0) !== (y[i] ?? 0)) return (x[i] ?? 0) > (y[i] ?? 0)
  }
  return false
}

/** The picker open now, cut from the last "Select model" title down: an
 *  older picker higher up the screen (its rows, its old ✔) is left out. Null
 *  unless its session-only footer is within the bottom `tailLines` rows, so a
 *  closed picker still on screen does not count. */
export function latestModelPicker(screen: string, tailLines: number): string | null {
  const lines = screen.split('\n')
  let title = -1
  for (let i = lines.length - 1; i >= 0; i--) if (MODEL_PICKER_TITLE.test(lines[i])) { title = i; break }
  if (title < 0) return null
  const tail = squash(lines.slice(Math.max(title, lines.length - tailLines)).join(' '))
  return MODEL_PICKER_SESSION_ONLY.test(tail) ? lines.slice(title).join('\n') : null
}

/** Every row of claude's /model picker by its name column ("Opus 4.8",
 *  "Default (recommended)"), the one the pane runs on marked current. Rows
 *  under "More models" are not listed until it is opened, so they are not
 *  here, and a pane running on one of them (or on a "1M context" row, which
 *  claudeModelId names no id for) shows no current row in the chat menu. Null
 *  off the picker. */
export function modelPickerChoices(screen: string): { name: string; current: boolean }[] | null {
  if (!MODEL_PICKER_TITLE.test(screen)) return null
  const { options } = parseMenu(screen)
  if (!options.length) return null
  return options.map((o) => {
    const column = o.split(/\s{2,}/)[0]
    return { name: squash(column.replace(/[✔✓]/g, '')), current: /[✔✓]/.test(column) }
  })
}

// After `s`, a pane that already has a conversation asks once more (Claude
// Code 2.1.286 and 2.1.322): "Switch model? … This conversation is cached for
// the current model …" with "1. Yes, switch to <name>" and "2. No, go back".
// Enter on Yes confirms the session-only switch `s` asked for (checked live
// on 2.1.322: settings.json unchanged, "for this session only"). Esc is "No,
// go back", which reopens the picker.
const MODEL_CONFIRM_TITLE = /\bSwitch model\?/
const MODEL_CONFIRM_YES = /^Yes, switch to (.+)$/

/** True while claude's "Switch model?" confirmation is on screen. */
export function onModelSwitchConfirm(screen: string): boolean {
  return MODEL_CONFIRM_TITLE.test(screen) && parseMenu(screen).options.some((o) => MODEL_CONFIRM_YES.test(squash(o)))
}

/** Between the confirmation's keys: still the same box, with the same rows. */
export function stillOnModelSwitchConfirm(before: string, _displayStatus: string | undefined, screen: string): boolean {
  if (!MODEL_CONFIRM_TITLE.test(screen)) return false
  const was = parseMenu(before).options.map(squash)
  const now = parseMenu(screen).options.map(squash)
  return now.length === was.length && was.every((o, i) => o === now[i])
}

/** The keys that move the confirmation's cursor to "Yes, switch to <name>"
 *  and press Enter, only when <name> is the model `label` names. Null when
 *  the box, its cursor or a matching Yes row is not on screen. */
export function modelConfirmKeys(screen: string, label: string): string[] | null {
  if (!MODEL_CONFIRM_TITLE.test(screen)) return null
  const { options, cursor } = parseMenu(screen)
  if (cursor < 0) return null
  const hits = options.flatMap((o, i) => {
    const m = MODEL_CONFIRM_YES.exec(squash(o))
    return m && namesModel(m[1].toLowerCase(), label) ? [i] : []
  })
  if (hits.length !== 1) return null
  return [...moves(cursor, hits[0]), '\r']
}

// How far up from the bottom the picker's result line may be: just above the
// composer and status lines, never an older switch further up the screen.
const MODEL_SWITCH_RESULT_LINES = 10

/** How many screen rows cli_set_model reads when it looks for that line. Not
 *  the 25-row tail the boxes are read from: claude's full-screen TUI pins the
 *  composer to the bottom of a tall pane, and a short transcript (the result
 *  line with it) stays at the top. Blank rows are skipped by
 *  modelSwitchResult, and an alternate screen has no scrollback, so this is
 *  the whole screen there. */
export const MODEL_RESULT_SCREEN_LINES = 200

/** What the screen says after the picker's keys: 'session' for claude's "Set
 *  model to …" line, 'default' when that line says it was saved as the
 *  default, null while the picker or its confirmation is still up or no fresh
 *  line is there. Only the text below the last picker or confirmation title
 *  counts: a closed box's title can stay on the screen tail above the result
 *  line, while an open box has no result line below its title. */
export function modelSwitchResult(screen: string): 'session' | 'default' | null {
  const lines = screen.split('\n').filter((l) => l.trim())
  let lastTitle = lines.length - 1
  while (lastTitle >= 0 && !MODEL_PICKER_TITLE.test(lines[lastTitle]) && !MODEL_CONFIRM_TITLE.test(lines[lastTitle])) lastTitle--
  const tail = lines
    .slice(lastTitle + 1)
    .slice(-MODEL_SWITCH_RESULT_LINES)
    .join('\n')
  if (!/\bSet model to\b/.test(tail)) return null
  return /saved as your default/i.test(tail) ? 'default' : 'session'
}

/** The shape of a screen tail for cli_set_model's fallback diagnostic: its
 *  non-blank line count and, per marker, the last of those lines (0-based)
 *  that has it, -1 when none does. Numbers only, never the screen's text: a
 *  terminal may be showing a key or customer data. */
export function modelSwitchDiagnostic(screen: string): Record<'lines' | 'selectModel' | 'switchModel' | 'setModelTo' | 'savedAsDefault', number> {
  const lines = screen.split('\n').filter((l) => l.trim())
  const last = (re: RegExp) => {
    for (let i = lines.length - 1; i >= 0; i--) if (re.test(lines[i])) return i
    return -1
  }
  return {
    lines: lines.length,
    selectModel: last(MODEL_PICKER_TITLE),
    switchModel: last(MODEL_CONFIRM_TITLE),
    setModelTo: last(/\bSet model to\b/),
    savedAsDefault: last(/saved as your default/i),
  }
}

function steps(keys: string[], checks?: (StepCheck | null)[]): AnswerKeys {
  return { ok: true, keys: keys.join(''), steps: keys, ...(checks ? { checks } : {}) }
}

/** claude's "Other" row: move to it, type the text, Enter. */
function freeTextKeys(screen: string, option: number, text: string): AnswerKeys {
  const { options, cursor } = parseMenu(screen)
  if (!Number.isInteger(option) || option < 1 || option > options.length) {
    return { ok: false, error: `option ${option} is not on the menu (1–${options.length})` }
  }
  if (!isFreeText(options[option - 1])) return { ok: false, error: `option ${option} takes no text` }
  const typed = typedText(text)
  if (!typed) return { ok: false, error: 'the text is empty' }
  if (cursor < 0) return { ok: false, error: 'no option on screen has the cursor' }
  return steps([...moves(cursor, option - 1), typed, '\r'])
}

/** From the highlighted choice to `target` on opencode/kilo's row, the shorter
 *  way (the arrows wrap round it), then Enter, with the highlight each step
 *  expects before it goes in. */
function choiceRowKeys(selected: number | null | undefined, target: number): AnswerKeys {
  const n = CHOICE_ROW_LABELS.length
  if (typeof selected !== 'number' || !Number.isInteger(selected) || selected < 0 || selected >= n) {
    return { ok: false, error: 'cannot tell which choice is highlighted' }
  }
  const right = (target - selected + n) % n
  const left = (selected - target + n) % n
  const [key, count, step] = right <= left ? [RIGHT, right, 1] : [LEFT, left, -1]
  const keys = [...Array<string>(count).fill(key), '\r']
  return { ok: true, keys: keys.join(''), steps: keys, selected: keys.map((_, i) => (selected + step * i + n * count) % n) }
}

/** agy's "Write-in..." row: move to it, Enter opens its text box, type the
 *  text, Enter submits it. */
function writeInKeys(screen: string, option: number, text: string): AnswerKeys {
  const { options, cursor } = parseMenu(screen)
  if (!Number.isInteger(option) || option < 1 || option > options.length) {
    return { ok: false, error: `option ${option} is not on the menu (1–${options.length})` }
  }
  if (!WRITE_IN.test(options[option - 1])) return { ok: false, error: `option ${option} takes no text` }
  const typed = typedText(text)
  if (!typed) return { ok: false, error: 'the text is empty' }
  if (cursor < 0) return { ok: false, error: 'no option on screen has the cursor' }
  return steps([...moves(cursor, option - 1), '\r', typed, '\r'])
}

/** claude's multi-select menu: toggle the boxes that differ, type the "Other"
 *  text if any, then Down past the last row to Submit / Next and Enter. */
function multiSelectKeys(screen: string, picked: number[], text: string | undefined): AnswerKeys {
  const { options, cursor } = parseMenu(screen)
  const boxes = options.flatMap((o, i) => (CHECKBOX.test(o) ? [i] : []))
  if (!boxes.length) return { ok: false, error: 'no multi-select menu on screen' }
  const want = new Set(picked)
  if (!want.size) return { ok: false, error: 'no option picked' }
  for (const n of want) {
    if (!Number.isInteger(n) || n < 1 || n > 9 || !boxes.includes(n - 1)) {
      return { ok: false, error: `option ${n} is not a box on the menu` }
    }
    if (isPermanentAllow(options[n - 1])) return { ok: false, error: `option ${n} allows permanently` }
  }
  const free = boxes.find((i) => isFreeText(options[i]))
  const typed = text === undefined ? '' : typedText(text)
  if (text !== undefined && !typed) return { ok: false, error: 'the text is empty' }
  if (typed ? free === undefined || !want.has(free + 1) : free !== undefined && want.has(free + 1)) {
    return { ok: false, error: 'free text goes with the "Other" row, and only there' }
  }
  if (cursor < 0) return { ok: false, error: 'no option on screen has the cursor' }
  const keys: string[] = []
  let at = cursor
  if (at === free) {
    keys.push(UP)
    at -= 1
  }
  for (const i of boxes) {
    // Typing into the "Other" row picks it, so only a stale pick of it is toggled off.
    if (i === free && typed) continue
    if (want.has(i + 1) !== CHECKED.test(options[i])) keys.push(String(i + 1))
  }
  if (typed && free !== undefined) {
    keys.push(...moves(at, free), typed)
    at = free
  }
  keys.push(...moves(at, boxes[boxes.length - 1]), DOWN, '\r')
  return steps(keys)
}

// Claude Code's "will automatically deny this request in 1:19" under an
// unattended prompt: the time left changes every second, the prompt does not.
// Matched across a line break, since a narrow pane wraps it anywhere.
const AUTO_ANSWER_COUNTDOWN = /(\bautomatically\s+\w+\s+this\s+request\s+in\s+)\d+(?::\d+)*s?/gi

/** The last ≤ 12 non-empty screen lines, capped at 800 characters, with the
 *  auto-answer countdown's time left out so the same prompt reads the same. */
export function awaitingPromptText(screen: string): string {
  const lines = screen
    .split('\n')
    .map((l) => l.trimEnd())
    .filter((l) => l.trim())
    .slice(-12)
  const text = lines.join('\n').replace(AUTO_ANSWER_COUNTDOWN, '$1')
  return text.length > 800 ? text.slice(-800) : text
}

const TRUST_PROMPT_MAX = 3000

/** The prompt an answer from away from the computer is shown and checked
 *  against: awaitingPromptText, or Claude's folder-trust dialog whole, from its
 *  title on: a narrow pane wraps it past 12 lines, and the folder is at its top. */
export function answerPromptText(screen: string): string {
  const trust = claudeTrustDialog(screen).split('\n').map((l) => l.trimEnd()).filter((l) => l.trim()).join('\n')
  return trust && trust.length <= TRUST_PROMPT_MAX ? trust : awaitingPromptText(screen)
}

/** Claude Code's account dialog by itself (lib/accountMismatch), as awaitingPromptText
 *  tells it: without what stands above it. '' when none is up. */
export function accountDialogText(agentKey: string, screen: string): string {
  if (!readAccountMismatch(agentKey, screen)) return ''
  const lines = screen.split('\n')
  let from = lines.length - 1
  while (!readAccountMismatch(agentKey, lines.slice(from).join('\n'))) from--
  return awaitingPromptText(lines.slice(from).join('\n'))
}

/** Screen lines read for awaitingCommandText: enough for a long command's box. */
export const AWAITING_COMMAND_LINES = 200
const COMMAND_MAX = 8000
// Where a menu vendor's permission box starts: a rule drawn across the pane from
// its first column (Claude Code), or Codex's question above the command. A rule
// inside the box (a command that prints one) is indented, so it is never a start.
const BOX_RULE = /^[╭┌]?[─━═]{15,}[╮┐]?$/
const BOX_QUESTION = /^\s*Would you like to (?:run|make|grant)\b/

/** The permission box at the bottom of the screen, read from its start, for the
 *  chat card and the Guard check on a chat approval: from the nearest box rule
 *  (or Codex's question) above the menu to the end of the screen. `cut` when no
 *  start is within `screen` (the start scrolled off) or the box is too long to
 *  send; the text is then the part that shows. Other vendors draw no box: their
 *  prompt reads as awaitingPromptText does. */
export function awaitingCommandText(agentKey: string | undefined, screen: string): { text: string; cut: boolean } {
  if (!MENU_VENDORS.has(agentKey ?? '')) return { text: awaitingPromptText(screen), cut: false }
  const lines = screen.split('\n').map((l) => l.trimEnd())
  let menu = lines.length
  for (let i = lines.length - 1; i >= 0; i--) {
    const m = MENU_LINE.exec(lines[i])
    if (m && m[1] === '1') {
      menu = i
      break
    }
  }
  const widest = Math.max(0, ...lines.map((l) => l.length))
  let start = -1
  for (let i = Math.min(menu, lines.length) - 1; i >= 0; i--) {
    if (BOX_RULE.test(lines[i]) && lines[i].length >= widest * 0.8) {
      start = i + 1
      break
    }
    if (BOX_QUESTION.test(lines[i])) {
      start = i
      break
    }
  }
  const text = lines.slice(Math.max(start, 0)).filter((l) => l.trim()).join('\n').replace(AUTO_ANSWER_COUNTDOWN, '$1')
  if (text.length > COMMAND_MAX) return { text: text.slice(-COMMAND_MAX), cut: true }
  return { text, cut: start < 0 }
}

/** The box alone, without a line of what stands above it; '' when its start is
 *  not in `screen`, or for a vendor that draws none. */
export function approvalBoxText(agentKey: string | undefined, screen: string): string {
  const box = awaitingCommandText(agentKey, screen)
  return MENU_VENDORS.has(agentKey ?? '') && !box.cut ? box.text : ''
}

/** The prompt as shown to a person (the chat status card, the phone): for a
 *  menu vendor, its box from where it starts, so nothing above the box (the
 *  conversation, a dispatched message) reads as the prompt. answerPromptText
 *  when the start is not on screen or the box is longer than it allows, and
 *  for a vendor that draws no box. Display only: answers are still checked
 *  against answerPromptText. */
export function awaitingPromptDisplay(agentKey: string | undefined, screen: string): string {
  const box = awaitingCommandText(agentKey, screen)
  return box.cut || box.text.length > 800 ? answerPromptText(screen) : box.text
}

// Equal up to whitespace, as relay.same_prompt and the MCP prompt fingerprint
// compare: a re-rendered screen re-wraps the same prompt.
const squash = (text: string) => text.split(/\s+/).filter(Boolean).join(' ')

/** What the caller checked before answering. `command` (with `commandCut`) is
 *  the whole box read from its start (awaitingCommandText), when it was read. */
export interface ExpectedPrompt {
  prompt: string
  options: string[]
  command?: string
  commandCut?: boolean
  /** The terminal session the prompt was read in (getStatus's awaitingRun). */
  run?: string
}

/** The prompt was read in another process than the pane runs now: a restarted
 *  CLI may ask the same words again, and an old answer is not for those. */
export function askedByFormerRun(expected: { run?: string } | undefined, sessionId: string): boolean {
  return !!expected?.run && expected.run !== sessionId
}

function samePrompt(expected: ExpectedPrompt, screen: string, agentKey: string, commandScreen: string): boolean {
  const options = vendorMenu(agentKey, screen)
  if (expected.command) {
    // The prompt's last lines can stay the same while the command above them changed.
    const box = awaitingCommandText(agentKey, commandScreen)
    if (squash(box.text) !== squash(expected.command) || box.cut !== (expected.commandCut === true)) return false
  }
  return (
    squash(expected.prompt) === squash(answerPromptText(screen)) &&
    expected.options.length === options.length &&
    expected.options.every((o, i) => squash(o) === squash(options[i]))
  )
}

export function resolveAnswerKeys(input: {
  agentKey: string
  displayStatus: string | undefined
  awaitingKind: string | null | undefined
  screen: string
  answer: PaneAnswer
  /** The prompt and menu the caller checked the answer against (the MCP
   *  path's Guard screen); when given, the keys go in only while the same
   *  prompt is still on screen, so a prompt that replaced it is never answered. */
  expected?: ExpectedPrompt
  /** The screen's last AWAITING_COMMAND_LINES lines, where `expected.command`
   *  is looked for; `screen` when not given. */
  commandScreen?: string
  /** Folders the spawn handed this pane itself (`navide_dirs`): the only ones
   *  Claude's "Adding a new directory" dialog may be accepted for from here. */
  navideDirs?: readonly string[]
  /** The user's own answer from a private chat: a permanent-allow option (and
   *  Grok's folder trust) may be pressed, as at the computer. */
  allowPermanent?: boolean
  /** The answer is the user's own, from a private chat or the phone; never set
   *  for an agent's, which may carry allowPermanent. Claude's folder trust
   *  takes both. */
  byUser?: boolean
  /** The folder the pane was opened in, when known (drawsRows). */
  folder?: string
  /** opencode/kilo: the highlighted choice (CHOICE_ROW_LABELS index), as read
   *  from the screen's colours; null when it cannot be told. */
  selectedChoice?: number | null
  /** A BOXED_ROW_VENDORS menu's bold row (boldMenuRow), its cursor. */
  boldRow?: number | null
}): AnswerKeys {
  const { agentKey, answer } = input
  if (input.displayStatus !== 'awaiting') return { ok: false, error: 'pane is not awaiting' }
  if (answer.kind === 'clear-draft' && agentKey !== 'mcode') return { ok: false, error: `unsupported for ${agentKey}` }
  if (input.expected && !samePrompt(input.expected, input.screen, agentKey, input.commandScreen ?? input.screen)) {
    return { ok: false, error: 'the prompt on screen changed since it was checked', errorCode: 'prompt-changed' }
  }
  // A question answer only needs the menu on screen: claude's AskUserQuestion
  // box reports awaitingKind 'permission', so the kinds cannot be matched.
  if (answer.kind === 'permission' && input.awaitingKind !== 'permission') {
    return { ok: false, error: `pane is awaiting ${input.awaitingKind ?? 'nothing'}, not ${answer.kind}` }
  }

  if (LINE_PROMPT_VENDORS.has(agentKey)) {
    if (answer.kind !== 'permission') return { ok: false, error: `unsupported for ${agentKey}` }
    return { ok: true, keys: answer.choice === 'allow' ? 'y\r' : 'n\r' }
  }
  if (HOTKEY_VENDORS.has(agentKey)) {
    if (answer.kind !== 'permission') return { ok: false, error: `unsupported for ${agentKey}` }
    if (answer.choice === 'allow' && PERMANENT_ALLOW_VENDORS.has(agentKey) && !input.allowPermanent) {
      return { ok: false, error: 'trusting a folder allows permanently' }
    }
    return { ok: true, keys: answer.choice === 'allow' ? 'y' : 'n' }
  }
  if (SELECT_VENDORS.has(agentKey)) {
    if (answer.kind === 'permission') return selectKeys(input.screen, answer.choice)
    if (answer.kind !== 'question' || answer.text !== undefined) return { ok: false, error: `unsupported for ${agentKey}` }
    return selectRowKeys(input.screen, answer.option, input.allowPermanent === true)
  }
  if (CHOICE_ROW_VENDORS.has(agentKey)) {
    if (answer.kind !== 'permission') return { ok: false, error: `unsupported for ${agentKey}` }
    // Only the three choices are answered: on the "Always allow" confirmation
    // that follows them, Esc goes back to them rather than refusing.
    if (!matchAwaitingInput(agentKey, input.screen) || !CHOICE_ROW.test(squash(input.screen))) {
      return { ok: false, error: 'no permission prompt on screen' }
    }
    if (answer.choice === 'deny') return { ok: true, keys: ESC }
    return choiceRowKeys(input.selectedChoice, 0)
  }
  if (CURSOR_MENU_VENDORS.has(agentKey)) {
    if (agentKey === 'antigravity' && answer.kind === 'question' && answer.text !== undefined) {
      return writeInKeys(input.screen, answer.option, answer.text)
    }
    if (answer.kind === 'multi' || answer.kind === 'clear-draft' || (answer.kind === 'question' && answer.text !== undefined)) {
      return { ok: false, error: `unsupported for ${agentKey}` }
    }
    const trust = agentKey === 'antigravity' ? readStartupPrompt(agentKey, input.screen) : null
    if (trust?.kind === 'workspace-trust' && trust.fixedCursor) return trustDialogKeys(trust, answer, input.screen, false)
    if (agentKey === 'copilot' && !input.allowPermanent && COPILOT_FOLDER_TRUST.test(input.screen.replace(BOX_FRAME, ' ').replace(/\s+/g, ' '))) {
      const yes = answer.kind === 'permission'
        ? answer.choice === 'allow'
        : /^yes\b/i.test(parseMenu(input.screen).options[answer.option - 1] ?? '')
      if (yes) return { ok: false, error: 'trusting a folder is the user\'s own answer, in their private chat' }
    }
    return cursorMenuKeys(input.screen, answer)
  }
  // These vendors' menus are read by shape alone, so an answer goes in only
  // while that vendor's own prompt is what the screen shows.
  if (SCREEN_PROMPT_VENDORS.has(agentKey) && !vendorPromptOnScreen(new Set([agentKey]), input.screen)) {
    return { ok: false, error: 'no option menu on screen' }
  }
  const allowPermanent = input.allowPermanent === true
  if (HINTED_MENU_VENDORS.has(agentKey)) return hintedMenuKeys(agentKey, input.screen, answer, allowPermanent)
  if (BOXED_ROW_VENDORS.has(agentKey)) return boldRowKeys(agentKey, input.screen, answer, input.boldRow, allowPermanent)
  if (ARROW_MENU_VENDORS.has(agentKey)) return arrowMenuKeys(agentKey, input.screen, answer, allowPermanent)
  const page = QUESTION_TAB_VENDORS.has(agentKey) ? parseQuestionTabs(input.screen) : null
  if (page) return questionTabKeys(agentKey, page, answer, allowPermanent)
  if (NUMBERED_MENU_VENDORS.has(agentKey)) return numberedMenuKeys(agentKey, input.screen, answer, allowPermanent)
  if (!MENU_VENDORS.has(agentKey)) return { ok: false, error: `unsupported for ${agentKey}` }
  if (answer.kind === 'multi' || (answer.kind === 'question' && answer.text !== undefined)) {
    if (!TEXT_MENU_VENDORS.has(agentKey)) return { ok: false, error: `unsupported for ${agentKey}` }
    return answer.kind === 'multi'
      ? multiSelectKeys(input.screen, answer.options, answer.text)
      : freeTextKeys(input.screen, answer.option, answer.text ?? '')
  }

  if (agentKey === 'claude') {
    const addDir = readStartupPrompt('claude', input.screen)
    if (addDir?.kind === 'workspace-trust') {
      return trustDialogKeys(addDir, answer, input.screen, input.allowPermanent === true && input.byUser === true, input.folder)
    }
    if (addDir) return addDirKeys(addDir, answer, input.navideDirs ?? [])
  }
  const options = classicMenu(input.screen)
  if (!options.length) return { ok: false, error: 'no option menu on screen' }
  // The trust row with its dialog not read above: part of it is off screen.
  const picked = answer.kind !== 'permission' ? answer.option : answer.choice === 'allow' ? 1 : 0
  if (agentKey === 'claude' && options[picked - 1] === CLAUDE_TRUST_YES) return TRUST_UNREADABLE
  const scopes = optionScopesFor(agentKey, options)
  if (answer.kind === 'permission') {
    if (answer.choice === 'allow') {
      if (!/^yes\b/i.test(options[0])) return { ok: false, error: 'the first option is not "Yes"' }
      if (permanentRow(scopes[0], options[0]) && !input.allowPermanent) return { ok: false, error: 'the first option allows permanently' }
      return { ok: true, keys: '1' }
    }
    if (!options.some((o) => /^no\b/i.test(o))) return { ok: false, error: 'the menu has no "No" option' }
    return { ok: true, keys: ESC }
  }
  const n = answer.option
  if (!Number.isInteger(n) || n < 1 || n > 9 || n > options.length) {
    return { ok: false, error: `option ${n} is not on the menu (1–${options.length})` }
  }
  if (permanentRow(scopes[n - 1], options[n - 1]) && !input.allowPermanent) return { ok: false, error: `option ${n} allows permanently` }
  return { ok: true, keys: String(n) }
}

// antigravity's last row opens a text box ("3. Write-in..."): answered at the computer.
const WRITE_IN = /^write-in\b/i

/** A cursor menu (antigravity's ask_question list, copilot's and qwen's
 *  approval boxes): arrows from the cursor row to the option, then Enter, one
 *  key per step. "allow" is option 1 when it is a one-time "Yes"; "deny" is
 *  Esc when the menu has a "No". */
function cursorMenuKeys(screen: string, answer: PaneAnswer & { kind: 'permission' | 'question' }): AnswerKeys {
  const { options, cursor } = parseMenu(screen)
  if (!options.length) return { ok: false, error: 'no option menu on screen' }
  if (answer.kind === 'permission') {
    if (answer.choice === 'deny') {
      if (!options.some((o) => /^no\b/i.test(o))) return { ok: false, error: 'the menu has no "No" option' }
      return { ok: true, keys: ESC }
    }
    if (!/^yes\b/i.test(options[0])) return { ok: false, error: 'the first option is not "Yes"' }
  }
  const option = answer.kind === 'permission' ? 1 : answer.option
  if (!Number.isInteger(option) || option < 1 || option > options.length) {
    return { ok: false, error: `option ${option} is not on the menu (1–${options.length})` }
  }
  if (WRITE_IN.test(options[option - 1])) return { ok: false, error: `option ${option} takes text: answer it with the text` }
  if (isPermanentAllow(options[option - 1])) return { ok: false, error: `option ${option} allows permanently` }
  if (cursor < 0) return { ok: false, error: 'no option on screen has the cursor' }
  return steps([...moves(cursor, option - 1), '\r'])
}

// A cliclack select row: "│  ● Allow (…)" (the cursor) or "│  ○ Deny", and the
// question above it, marked ◆ while it waits.
const SELECT_ROW = /^\s*│?\s*([●○])\s+(.+?)\s*$/
const SELECT_HEADING = /^\s*◆\s+(.+?)\s*$/
const TOOL_HEADER = /^\s*─{3,}\s+\S.*\s─{3,}\s*$/

/** The last run of cliclack select rows on screen (goose's tool approval), the
 *  row the cursor (●) is on (-1: none), and the ◆ question right above it with
 *  the tool call it asks about above that ('': none). A
 *  row's hint, shown on the cursor row only ("Allow (Allow the tool call
 *  once)"), is left out of its label but kept in `raw`. */
export function readSelect(screen: string): { heading: string; rows: string[]; raw: string[]; cursor: number } {
  const lines = screen.split('\n')
  let found = { heading: '', rows: [] as string[], raw: [] as string[], cursor: -1 }
  for (let at = 0; at < lines.length; at++) {
    const heading = SELECT_HEADING.exec(lines[at])
    if (!heading) continue
    const rows: string[] = []
    const raw: string[] = []
    let cursor = -1
    for (let i = at + 1; i < lines.length; i++) {
      const m = SELECT_ROW.exec(lines[i])
      if (!m) break
      if (m[1] === '●') cursor = rows.length
      raw.push(m[2])
      rows.push(m[2].replace(/\s*\([^)]*\)$/, ''))
    }
    if (!rows.length) continue
    // The tool call it asks about: from goose's "─── tool | extension ───"
    // header down, whole; without one, the lines right above.
    let header = -1
    for (let i = at - 1; i >= 0; i--) {
      if (TOOL_HEADER.test(lines[i])) {
        header = i
        break
      }
    }
    const block = lines.slice(Math.max(header, 0), at).filter((l) => l.trim())
    const above = (header >= 0 ? block : block.slice(-MENU_HEADING_LINES)).map(squash)
    found = { heading: [...above, squash(heading[1])].join('\n'), rows, raw, cursor }
  }
  return found
}

/** Between the steps of an answer to goose's select: the same question with
 *  the same rows is still waiting; only the cursor may have moved. */
export function stillOnSelect(before: string, screen: string): boolean {
  const was = readSelect(before)
  const now = readSelect(screen)
  return (
    now.heading === was.heading &&
    now.rows.length === was.rows.length &&
    was.rows.every((r, i) => squash(r) === squash(now.rows[i]))
  )
}

/** goose's tool-approval select: "allow" goes to the one-time "Allow" row,
 *  "deny" to "Deny"; "Always Allow" is never pressed. */
/** An option number on goose's select: move to that row and press Enter. A
 *  row that lasts (Always Allow) only with `allowPermanent`. */
function selectRowKeys(screen: string, option: number, allowPermanent: boolean): AnswerKeys {
  const { rows, raw, cursor } = readSelect(screen)
  if (!rows.length) return { ok: false, error: 'no approval select on screen' }
  if (cursor < 0) return { ok: false, error: 'no option on screen has the cursor' }
  if (!Number.isInteger(option) || option < 1 || option > rows.length) {
    return { ok: false, error: `option ${option} is not on the menu (1–${rows.length})` }
  }
  const scope = optionScopesFor('goose', rows)[option - 1]
  if (permanentRow(scope, raw[option - 1]) && !allowPermanent) return { ok: false, error: `option ${option} allows permanently` }
  return steps([...moves(cursor, option - 1), '\r'])
}

function selectKeys(screen: string, choice: 'allow' | 'deny'): AnswerKeys {
  const { rows, raw, cursor } = readSelect(screen)
  if (!rows.length) return { ok: false, error: 'no approval select on screen' }
  if (cursor < 0) return { ok: false, error: 'no option on screen has the cursor' }
  // The row's whole text, hint included, decides whether it lasts.
  const target = rows.findIndex((r, i) => (choice === 'allow' ? /^allow\b/i.test(r) && !isPermanentAllow(raw[i]) : /^deny\b/i.test(r)))
  if (target < 0) return { ok: false, error: choice === 'allow' ? 'the select has no one-time "Allow"' : 'the select has no "Deny"' }
  return steps([...moves(cursor, target), '\r'])
}

const TRUST_UNREADABLE: AnswerKeys = {
  ok: false, error: 'the folder or the cursor cannot be read; accept it at the computer', errorCode: 'computer-only',
}
const CLAUDE_TRUST_CURSOR = (row: string): RegExp =>
  new RegExp(`❯ ?(?:\\d ?\\. ?)?${[...row.replace(/ /g, '')].join(' ?')}`)

/** Keys for Claude's folder-trust dialog: Esc for "No, exit". Its Yes lasts, so
 *  it takes the user's own answer (`own`), the folder within the lines they were
 *  shown (answerPromptText) and a cursor that can be read: Down to it, then
 *  Enter once the cursor is seen there. */
function trustDialogKeys(prompt: StartupPrompt, answer: Exclude<PaneAnswer, { kind: 'multi' }>, screen: string, own: boolean, folder = ''): AnswerKeys {
  const yes = answer.kind === 'permission' ? answer.choice === 'allow' : prompt.options[answer.option - 1] === CLAUDE_TRUST_YES
  if (yes && !own) return { ok: false, error: 'trusting a folder lasts; accept it at the computer' }
  if (yes) {
    if (!prompt.cursorOn || drawsRows(folder) || !claudeTrustShowsFolder(answerPromptText(screen), screen)) return TRUST_UNREADABLE
    if (prompt.cursorOn === CLAUDE_TRUST_YES) return steps(['\r'])
    return steps([DOWN, '\r'], [null, { screen: CLAUDE_TRUST_CURSOR(CLAUDE_TRUST_YES), gone: CLAUDE_TRUST_CURSOR('No, exit') }])
  }
  if (answer.kind !== 'permission' && !prompt.options[answer.option - 1]) {
    return { ok: false, error: `option ${answer.option} is not on the menu (1–${prompt.options.length})` }
  }
  return { ok: true, keys: ESC }
}

/** Keys for Claude's "Adding a new directory" dialog: Esc is its "No, exit";
 *  "Yes, add it" is reached with Down from wherever the cursor is, then Enter. */
function addDirKeys(prompt: StartupPrompt, answer: PaneAnswer, navideDirs: readonly string[]): AnswerKeys {
  const option = answer.kind === 'permission' ? (answer.choice === 'allow' ? 2 : 1) : answer.kind === 'question' ? answer.option : 0
  if (answer.kind === 'multi' || (answer.kind === 'question' && answer.text !== undefined) || (option !== 1 && option !== 2)) {
    return { ok: false, error: 'the dialog has two options: 1 (No, exit) and 2 (Yes, add it)' }
  }
  if (option === 1) return { ok: true, keys: ESC }
  // "Yes, add it" trusts the folder for the session: its skills, commands and
  // hooks load and can run commands. Only the allowlisted case Navide would
  // answer by itself is accepted from an agent or a chat; any other folder is
  // the user's to trust at the computer. Refusing is always allowed.
  if (decideStartupPrompt(prompt, { navideDirs }).action !== 'auto') {
    return { ok: false, error: `adding ${prompt.folder} trusts it for this session; accept it at the computer` }
  }
  const moves = prompt.cursorOn === ADD_DIR_OPTIONS[1] ? [] : [DOWN]
  return { ok: true, keys: [...moves, '\r'].join(''), steps: [...moves, '\r'] }
}
