import { AI_CLI_PROFILES } from '../../shared/aiCliProfiles'
import { revealInvisibleText, revealUnsafeLineText } from '../../shared/pluginAgentTools'
import { hostStrings, type HostStringTable, type SupportedLocale } from '../hostLocale'

/** `aiCli.dispatch`: hand a task to an AI CLI pane in the main window (an
 *  idle pane of that agent, or a new one), after the user confirms it. The
 *  public replacement for the Plans package's private `dispatch_execution`
 *  shell action. The Host shows the prompt and asks every time; nothing is
 *  sent when the user declines, and the package learns only the outcome. */

export const AI_CLI_DISPATCH_MAX_PROMPT = 4000
/** The whole prompt must fit the confirmation dialog: a long one, or one
 *  padded with blank lines, could push text the user never sees below it. */
export const AI_CLI_DISPATCH_MAX_LINES = 40
const MAX_AGENT_KEY = 64
/** A pane id as the agents namespace reports it (`agents.listPanes`). */
const MAX_PANE_ID = 128
// The prompt is typed into a terminal: an escape or other control character
// could drive the terminal itself, so only tab and line feed may pass. The
// Unicode line and paragraph separators would break the dialog's lines.
// eslint-disable-next-line no-control-regex
const PROMPT_CONTROL = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u2028\u2029]/
// More than one blank line in a row (spaces and tabs count as blank).
const BLANK_RUN = /\n[ \t]*\n[ \t]*\n/
// Any whitespace but space, tab and line feed (NBSP, ideographic space and the
// like), which could make a line look blank or move text out of sight.
const OTHER_SPACE = /[^\S \t\n]/u
// Format and default-ignorable characters (zero-width space, bidi controls,
// BOM...) and a combining mark on a blank or at a line start render as
// nothing, the same trick.
const INVISIBLE = /[\p{Cf}\p{Default_Ignorable_Code_Point}]|(?:^|[ \t\n])\p{M}/u
// Symbols that draw as blank space (Braille pattern blank, musical null
// notehead) and unassigned code points, which most fonts draw as nothing.
const BLANK_GLYPH = /[\u2800\u{1D159}\p{Cn}]/u
// A prompt is typed into the agent's input as a message. A leading `!` or `/`
// would make it a command instead (Claude Code's bash mode, Aider's /run, the
// CLIs' slash commands that change permissions or the model), so a package
// could run what the dialog shows as a task.
const COMMAND_PREFIX = /^[!/]/
// A gap within a line wider than eight columns, a tab counting eight.
const MAX_GAP_COLUMNS = 8

function hasWideGap(prompt: string): boolean {
  for (const gap of prompt.match(/[ \t]+/g) ?? []) {
    let columns = 0
    for (const char of gap) columns += char === '\t' ? 8 : 1
    if (columns > MAX_GAP_COLUMNS) return true
  }
  return false
}

export interface AiCliDispatchRequest {
  agentKey: string
  prompt: string
  /** Navide 0.2.54+: type into this agent pane of the workspace instead of
   *  an idle one or a new one. It must be a pane of `agentKey`. */
  paneId?: string
}

export interface AiCliDispatchOutcome {
  ok: boolean
  reason?: string
}

/** Thrown by the Host adapter; the broker answers with `code`. */
export class AiCliDispatchError extends Error {
  constructor(readonly code: 'USER_CANCELLED' | 'CAPABILITY_DENIED' | 'NOT_FOUND', message: string) {
    super(message)
  }
}

export function validateAiCliDispatchRequest(value: unknown): value is Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const record = value as Record<string, unknown>
  if (Object.keys(record).some((key) => key !== 'agentKey' && key !== 'prompt' && key !== 'paneId')) return false
  if (record.paneId !== undefined && !(
    typeof record.paneId === 'string' && record.paneId.length > 0 && record.paneId.length <= MAX_PANE_ID &&
    /^[\w.:-]+$/.test(record.paneId)
  )) return false
  return typeof record.agentKey === 'string' && record.agentKey.length > 0 &&
    record.agentKey.length <= MAX_AGENT_KEY && Object.hasOwn(AI_CLI_PROFILES, record.agentKey) &&
    isAiCliPromptText(record.prompt)
}

/** The text rules of a dispatch prompt, shared with aiCli.openAgents tasks:
 *  a message (never a command) with nothing hidden in it. */
export function isAiCliPromptText(prompt: unknown): prompt is string {
  return typeof prompt === 'string' && prompt.trim().length > 0 &&
    prompt.length <= AI_CLI_DISPATCH_MAX_PROMPT && !PROMPT_CONTROL.test(prompt) &&
    !BLANK_RUN.test(prompt) && !OTHER_SPACE.test(prompt) && !INVISIBLE.test(prompt) && !BLANK_GLYPH.test(prompt) &&
    !COMMAND_PREFIX.test(prompt.trimStart()) && !hasWideGap(prompt) &&
    prompt.split('\n').length <= AI_CLI_DISPATCH_MAX_LINES
}

interface DispatchDialogStrings {
  title: string
  message: (plugin: string, agent: string) => string
  detailLead: string
  /** The package named one pane: the text goes there and nowhere else. */
  paneMessage: (plugin: string, pane: string, agent: string) => string
  paneDetailLead: string
  buttons: [string, string]
}

const STRINGS: HostStringTable<DispatchDialogStrings> = {
  'en-US': {
    title: 'Send a task to an AI agent',
    message: (plugin, agent) => `${plugin} wants to send this task to ${agent}.`,
    detailLead: 'Navide will use an idle pane of this agent in the main window, or open a new one, and type the text below into it.',
    paneMessage: (plugin, pane, agent) => `${plugin} wants to send this task to the pane ${pane} (${agent}).`,
    paneDetailLead: 'Navide will type the text below into that pane in the main window, once it is idle.',
    buttons: ['Cancel', 'Send'],
  },
  'zh-TW': {
    title: '把工作交給 AI 代理',
    message: (plugin, agent) => `${plugin} 要把這項工作交給 ${agent}。`,
    detailLead: 'Navide 會在主視窗使用這個代理的閒置分格，或開一個新的分格，然後輸入下面這段文字。',
    paneMessage: (plugin, pane, agent) => `${plugin} 要把這項工作交給分格「${pane}」（${agent}）。`,
    paneDetailLead: 'Navide 會在那個分格閒置時，把下面這段文字輸入進去。',
    buttons: ['取消', '送出'],
  },
  'ja-JP': {
    title: 'AI エージェントにタスクを送る',
    message: (plugin, agent) => `${plugin} がこのタスクを ${agent} に送ろうとしています。`,
    detailLead: 'Navide はメインウィンドウでこのエージェントの空いているペインを使うか、新しいペインを開き、下のテキストを入力します。',
    paneMessage: (plugin, pane, agent) => `${plugin} がこのタスクをペイン「${pane}」（${agent}）に送ろうとしています。`,
    paneDetailLead: 'Navide はそのペインが空いたときに、下のテキストを入力します。',
    buttons: ['キャンセル', '送信'],
  },
}

/** The confirmation shown before every dispatch. Button 0 sends nothing, so
 *  dismissing the dialog is always safe. */
export function aiCliDispatchDialogText(
  prompt: { pluginName: string; agentLabel: string; text: string; paneName?: string },
  locale: SupportedLocale,
): { title: string; message: string; detail: string; buttons: string[] } {
  const strings = hostStrings(STRINGS, locale)
  const plugin = revealUnsafeLineText(prompt.pluginName)
  const agent = revealUnsafeLineText(prompt.agentLabel)
  const toPane = prompt.paneName !== undefined
  return {
    title: strings.title,
    message: toPane ? strings.paneMessage(plugin, revealUnsafeLineText(prompt.paneName!), agent) : strings.message(plugin, agent),
    detail: `${toPane ? strings.paneDetailLead : strings.detailLead}\n\n${revealInvisibleText(prompt.text)}`,
    buttons: [...strings.buttons],
  }
}

/** Cooldown after the user cancels a dispatch dialog. */
export const AI_CLI_DISPATCH_CANCEL_COOLDOWN_MS = 3_000

/** At most one dialog per package and method at a time, and none of any
 *  method for a short while after the user cancelled one of that package's
 *  dialogs (aiCli.dispatch, ui.shareCreate, ui.writeKeybindings share one
 *  instance), so a package cannot stack dialogs or reopen one the moment it is
 *  dismissed. `begin` answers false when the request must be declined without
 *  a dialog. */
export class AiCliDispatchDialogGate {
  private readonly open = new Set<string>()
  private readonly cooldownUntil = new Map<string, number>()

  constructor(private readonly now: () => number = Date.now) {}

  /** A dialog of this package and method is on screen now. */
  isOpen(pluginId: string, method = 'aiCli.dispatch'): boolean {
    return this.open.has(`${pluginId}\u0000${method}`)
  }

  begin(pluginId: string, method = 'aiCli.dispatch'): boolean {
    const key = `${pluginId}\u0000${method}`
    if (this.open.has(key)) return false
    const until = this.cooldownUntil.get(pluginId)
    if (until !== undefined) {
      if (this.now() < until) return false
      this.cooldownUntil.delete(pluginId)
    }
    this.open.add(key)
    return true
  }

  end(pluginId: string, cancelled: boolean, method = 'aiCli.dispatch'): void {
    this.open.delete(`${pluginId}\u0000${method}`)
    if (cancelled) this.cooldownUntil.set(pluginId, this.now() + AI_CLI_DISPATCH_CANCEL_COOLDOWN_MS)
  }
}
