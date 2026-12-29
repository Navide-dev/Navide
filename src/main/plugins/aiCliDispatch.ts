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
  constructor(readonly code: 'USER_CANCELLED' | 'CAPABILITY_DENIED' | 'NOT_FOUND' | 'INTERNAL_ERROR', message: string) {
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
  'zh-CN': {
    title: '把任务交给 AI 代理',
    message: (plugin, agent) => `${plugin} 要把这项任务交给 ${agent}。`,
    detailLead: 'Navide 会在主窗口使用这个代理的空闲分格，或开一个新的分格，然后输入下面这段文字。',
    paneMessage: (plugin, pane, agent) => `${plugin} 要把这项任务交给分格“${pane}”（${agent}）。`,
    paneDetailLead: 'Navide 会在那个分格空闲时，把下面这段文字输入进去。',
    buttons: ['取消', '发送'],
  },
  'ko-KR': {
    title: 'AI agent에게 작업 보내기',
    message: (plugin, agent) => `${plugin}에서 이 작업을 ${agent}에 보내려고 해요.`,
    detailLead: 'Navide가 메인 창에서 이 agent의 유휴 pane을 사용하거나 새 pane을 열고, 아래 텍스트를 입력해요.',
    paneMessage: (plugin, pane, agent) => `${plugin}에서 이 작업을 pane ${pane}(${agent})에 보내려고 해요.`,
    paneDetailLead: '메인 창의 그 pane이 유휴 상태가 되면 Navide가 아래 텍스트를 입력해요.',
    buttons: ['취소', '보내기'],
  },
  'de-DE': {
    title: 'Aufgabe an einen KI-Agent senden',
    message: (plugin, agent) => `${plugin} möchte diese Aufgabe an ${agent} senden.`,
    detailLead: 'Navide verwendet im Hauptfenster einen Bereich dieses Agents, der im Leerlauf ist, oder öffnet einen neuen und gibt dort den folgenden Text ein.',
    paneMessage: (plugin, pane, agent) => `${plugin} möchte diese Aufgabe an den Bereich ${pane} (${agent}) senden.`,
    paneDetailLead: 'Navide gibt den folgenden Text in diesen Bereich im Hauptfenster ein, sobald er im Leerlauf ist.',
    buttons: ['Abbrechen', 'Senden'],
  },
  'fr-FR': {
    title: 'Envoyer une tâche à un agent IA',
    message: (plugin, agent) => `${plugin} veut envoyer cette tâche à ${agent}.`,
    detailLead: 'Navide utilisera un pane inactif de cet agent dans la fenêtre principale, ou en ouvrira un nouveau, et y saisira le texte ci-dessous.',
    paneMessage: (plugin, pane, agent) => `${plugin} veut envoyer cette tâche au pane ${pane} (${agent}).`,
    paneDetailLead: 'Navide saisira le texte ci-dessous dans ce pane de la fenêtre principale dès qu’il sera inactif.',
    buttons: ['Annuler', 'Envoyer'],
  },
  'es-ES': {
    title: 'Enviar una tarea a un agent de IA',
    message: (plugin, agent) => `${plugin} quiere enviar esta tarea a ${agent}.`,
    detailLead: 'Navide usará un pane inactivo de este agent en la ventana principal, o abrirá uno nuevo, y escribirá en él el texto de abajo.',
    paneMessage: (plugin, pane, agent) => `${plugin} quiere enviar esta tarea al pane ${pane} (${agent}).`,
    paneDetailLead: 'Navide escribirá el texto de abajo en ese pane de la ventana principal cuando esté inactivo.',
    buttons: ['Cancelar', 'Enviar'],
  },
  'pt-BR': {
    title: 'Enviar uma tarefa a um agent de IA',
    message: (plugin, agent) => `${plugin} quer enviar esta tarefa a ${agent}.`,
    detailLead: 'O Navide usará um pane ocioso deste agent na janela principal, ou abrirá um novo, e digitará nele o texto abaixo.',
    paneMessage: (plugin, pane, agent) => `${plugin} quer enviar esta tarefa ao pane ${pane} (${agent}).`,
    paneDetailLead: 'O Navide digitará o texto abaixo nesse pane da janela principal quando ele estiver ocioso.',
    buttons: ['Cancelar', 'Enviar'],
  },
  'ru-RU': {
    title: 'Отправить задачу ИИ-агенту',
    message: (plugin, agent) => `${plugin} хочет отправить эту задачу агенту ${agent}.`,
    detailLead: 'Navide возьмёт простаивающую панель этого агента в главном окне или откроет новую и введёт в неё текст ниже.',
    paneMessage: (plugin, pane, agent) => `${plugin} хочет отправить эту задачу в панель «${pane}» (${agent}).`,
    paneDetailLead: 'Navide введёт текст ниже в эту панель главного окна, когда она освободится.',
    buttons: ['Отмена', 'Отправить'],
  },
  'vi-VN': {
    title: 'Gửi nhiệm vụ cho agent AI',
    message: (plugin, agent) => `${plugin} muốn gửi nhiệm vụ này cho ${agent}.`,
    detailLead: 'Navide sẽ dùng một pane đang rảnh của agent này trong cửa sổ chính, hoặc mở pane mới, rồi nhập đoạn văn bản bên dưới vào đó.',
    paneMessage: (plugin, pane, agent) => `${plugin} muốn gửi nhiệm vụ này đến pane ${pane} (${agent}).`,
    paneDetailLead: 'Navide sẽ nhập đoạn văn bản bên dưới vào pane đó trong cửa sổ chính khi pane rảnh.',
    buttons: ['Hủy', 'Gửi'],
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
