import {
  chmodSync,
  existsSync,
  lstatSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  writeFileSync,
} from 'node:fs'
import { randomUUID } from 'node:crypto'
import { join, resolve } from 'node:path'
import { AI_CLI_OPEN_AGENTS_MAX, AI_CLI_PANE_NAME_MAX_LENGTH } from '../../../packages/plugin-contracts/src/aiCliAgents'
import { AI_CLI_PROFILES } from '../../shared/aiCliProfiles'
import { revealInvisibleText, revealUnsafeLineText } from '../../shared/pluginAgentTools'
import { hostStrings, type HostStringTable, type SupportedLocale } from '../hostLocale'
import { AiCliDispatchError, isAiCliPromptText, type AiCliDispatchDialogGate } from './aiCliDispatch'
import { fsyncFileSync, syncDirectorySync } from './fsSync'
import type { HostConsentAnswer, HostConsentRequest } from './hostConsentCard'

/** `aiCli.openAgents` / `aiCli.closeAgent`: a package opens AI CLI panes in
 *  the main window, each with its own task, after the user confirms the whole
 *  batch on one card, and may later close the panes it opened, and only
 *  those. The Host records which panes each package opened (per workspace,
 *  kept across restarts); removing the package leaves its panes open and
 *  tells the user so. */

// At most 8 panes a call, one card the user can read at a glance; a pane
// name doubles as its address, so it is short and has no "/".
const MAX_CHOICE = 128
/** A pane id as the agents namespace reports it (`agents.listPanes`). */
const MAX_PANE_ID = 128
/** Recorded panes per package and workspace; the oldest go first. */
const MAX_RECORDED = 256
const OPENED_PANES_FILE = '.navide-ai-cli-opened-panes.json'
export const AI_CLI_OPEN_AGENTS_METHOD = 'aiCli.openAgents'
// eslint-disable-next-line no-control-regex
const NAME_UNSAFE = /[\u0000-\u001f\u007f-\u009f\u2028\u2029/]/
// A model or effort id is one command-line word; a leading "-" would read as
// a flag.
const CHOICE = /^[A-Za-z0-9][\w.:@+[\]/-]*$/

export interface AiCliOpenAgentSpec {
  agentKey: string
  name: string
  task: string
  model?: string
  effort?: string
}

export interface AiCliOpenedPane {
  paneId: string
  name: string
  agentKey: string
}

export interface AiCliOpenAgentsResult {
  panes: AiCliOpenedPane[]
  /** Panes of the batch that did not open, by their place in `agents`. */
  failed?: Array<{ index: number; name: string; agentKey: string; reason: string }>
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function optionalChoice(value: unknown): boolean {
  return value === undefined || (typeof value === 'string' && value.length <= MAX_CHOICE && CHOICE.test(value))
}

function validAgent(value: unknown): boolean {
  if (!isRecord(value)) return false
  if (Object.keys(value).some((key) => !['agentKey', 'model', 'effort', 'name', 'task'].includes(key))) return false
  return typeof value.agentKey === 'string' && Object.hasOwn(AI_CLI_PROFILES, value.agentKey) &&
    typeof value.name === 'string' && value.name.trim().length > 0 &&
    value.name.length <= AI_CLI_PANE_NAME_MAX_LENGTH && !NAME_UNSAFE.test(value.name) &&
    isAiCliPromptText(value.task) && optionalChoice(value.model) && optionalChoice(value.effort)
}

export function validateAiCliOpenAgentsRequest(value: unknown): value is Record<string, unknown> {
  if (!isRecord(value) || Object.keys(value).some((key) => key !== 'agents')) return false
  const agents = value.agents
  return Array.isArray(agents) && agents.length >= 1 && agents.length <= AI_CLI_OPEN_AGENTS_MAX &&
    agents.every(validAgent)
}

export function validateAiCliCloseAgentRequest(value: unknown): value is Record<string, unknown> {
  if (!isRecord(value) || Object.keys(value).some((key) => key !== 'paneId')) return false
  return typeof value.paneId === 'string' && value.paneId.length > 0 && value.paneId.length <= MAX_PANE_ID &&
    /^[\w.:-]+$/.test(value.paneId)
}

function cliLabel(agentKey: string): string {
  const profile = (AI_CLI_PROFILES as Record<string, { label?: string }>)[agentKey]
  return profile?.label ?? agentKey
}

/** The one card for the whole batch: a row per pane with its name, the CLI
 *  it runs (with the model and effort only when the package chose them), and
 *  the whole task it will be given, line by line as aiCli.dispatch shows a
 *  prompt. */
export function aiCliOpenAgentsCard(request: {
  pluginId: string
  pluginName: string
  workspacePath: string
  agents: AiCliOpenAgentSpec[]
}): HostConsentRequest {
  return {
    kind: 'plugin.open_panes',
    plugin: { id: request.pluginId, name: request.pluginName },
    workspace: request.workspacePath,
    items: request.agents.map((agent, index) => ({
      id: String(index),
      label: agent.name,
      lines: [
        [cliLabel(agent.agentKey), agent.model, agent.effort].filter(Boolean).join(' · '),
        ...revealInvisibleText(agent.task).split('\n'),
      ],
    })),
  }
}

interface PersistedOpenedPanes {
  schemaVersion: 1
  /** pluginId -> resolved workspace path -> pane ids, oldest first. */
  panes: Record<string, Record<string, string[]>>
}

function parseOpenedPanes(path: string): PersistedOpenedPanes {
  const empty: PersistedOpenedPanes = { schemaVersion: 1, panes: {} }
  if (!existsSync(path)) return empty
  try {
    const entry = lstatSync(path)
    if (!entry.isFile() || entry.isSymbolicLink()) return empty
    const parsed = JSON.parse(readFileSync(path, 'utf8')) as unknown
    if (!isRecord(parsed) || parsed.schemaVersion !== 1 || !isRecord(parsed.panes)) return empty
    const panes: PersistedOpenedPanes['panes'] = {}
    for (const [pluginId, workspaces] of Object.entries(parsed.panes)) {
      if (!isRecord(workspaces)) continue
      for (const [workspace, ids] of Object.entries(workspaces)) {
        if (!Array.isArray(ids)) continue
        const valid = ids.filter((id): id is string => typeof id === 'string' && id.length > 0)
        if (valid.length) (panes[pluginId] ??= {})[workspace] = valid
      }
    }
    return { schemaVersion: 1, panes }
  } catch {
    return empty
  }
}

/** Which panes each package opened, by package and workspace. A Host file
 *  beside the capability grants (the package cannot write it), so a package
 *  can close after a restart what it opened before, and nothing else. */
export class AiCliOpenedPanes {
  private readonly file: string

  constructor(private readonly root: string) {
    this.file = join(root, OPENED_PANES_FILE)
  }

  has(pluginId: string, workspacePath: string, paneId: string): boolean {
    return parseOpenedPanes(this.file).panes[pluginId]?.[resolve(workspacePath)]?.includes(paneId) === true
  }

  add(pluginId: string, workspacePath: string, paneId: string): void {
    const state = parseOpenedPanes(this.file)
    const workspaces = (state.panes[pluginId] ??= {})
    const key = resolve(workspacePath)
    const ids = (workspaces[key] ?? []).filter((id) => id !== paneId)
    ids.push(paneId)
    workspaces[key] = ids.slice(-MAX_RECORDED)
    this.write(state)
  }

  remove(pluginId: string, workspacePath: string, paneId: string): void {
    const state = parseOpenedPanes(this.file)
    const key = resolve(workspacePath)
    const ids = state.panes[pluginId]?.[key]
    if (!ids?.includes(paneId)) return
    const rest = ids.filter((id) => id !== paneId)
    if (rest.length) state.panes[pluginId][key] = rest
    else delete state.panes[pluginId][key]
    if (Object.keys(state.panes[pluginId]).length === 0) delete state.panes[pluginId]
    this.write(state)
  }

  /** Forget a removed package's panes; answers what was recorded. */
  forgetPlugin(pluginId: string): Record<string, string[]> {
    const state = parseOpenedPanes(this.file)
    const held = state.panes[pluginId]
    if (!held) return {}
    delete state.panes[pluginId]
    this.write(state)
    return held
  }

  private write(state: PersistedOpenedPanes): void {
    mkdirSync(this.root, { recursive: true, mode: 0o700 })
    const temporary = `${this.file}.${randomUUID()}.tmp`
    try {
      writeFileSync(temporary, `${JSON.stringify(state)}\n`, { encoding: 'utf8', mode: 0o600 })
      chmodSync(temporary, 0o600)
      fsyncFileSync(temporary)
      renameSync(temporary, this.file)
      chmodSync(this.file, 0o600)
      syncDirectorySync(this.root)
    } finally {
      rmSync(temporary, { force: true })
    }
  }
}

/** What the backend opens one pane with (plugin_ai_cli_panes.py): only what
 *  the package gave, so no model is the CLI's own default and no effort is
 *  ever added. */
export function aiCliOpenAgentPayload(pluginId: string, workspacePath: string, agent: AiCliOpenAgentSpec): Record<string, string> {
  return {
    workspace_path: workspacePath,
    plugin_id: pluginId,
    agent_key: agent.agentKey,
    name: agent.name,
    task: agent.task,
    ...(agent.model !== undefined ? { model: agent.model } : {}),
    ...(agent.effort !== undefined ? { effort: agent.effort } : {}),
  }
}

/** The backend's answer for one pane (plugin_ai_cli_panes.py). */
function backendAnswer(value: unknown): { ok: boolean; paneId: string; name: string; errorCode: string } {
  const record = isRecord(value) ? value : {}
  return {
    ok: record.ok === true,
    paneId: typeof record.pane_id === 'string' ? record.pane_id : '',
    name: typeof record.name === 'string' ? record.name : '',
    errorCode: typeof record.error_code === 'string' ? record.error_code.slice(0, 64) : '',
  }
}

/** Ask once for the whole batch, then open every pane. Declined (or no
 *  answer) is USER_CANCELLED; so is a call while one of the package's cards
 *  is open or just after the user declined one (the dispatch gate). */
export async function openAiCliAgents(deps: {
  pluginId: string
  pluginName: string
  workspacePath: string
  agents: AiCliOpenAgentSpec[]
  gate: Pick<AiCliDispatchDialogGate, 'begin' | 'end'>
  ask: (request: HostConsentRequest) => Promise<HostConsentAnswer>
  canDispatch: () => boolean
  /** Open one pane on the backend; resolves its answer. */
  openPane: (agent: AiCliOpenAgentSpec) => Promise<unknown>
  store: AiCliOpenedPanes
}): Promise<AiCliOpenAgentsResult> {
  const { pluginId, workspacePath, agents } = deps
  if (!deps.gate.begin(pluginId, AI_CLI_OPEN_AGENTS_METHOD)) {
    throw new AiCliDispatchError('USER_CANCELLED', 'another confirmation of this plugin is open or was just declined')
  }
  let allowed = false
  try {
    allowed = (await deps.ask(aiCliOpenAgentsCard({ pluginId, pluginName: deps.pluginName, workspacePath, agents }))) === true
  } finally {
    deps.gate.end(pluginId, !allowed, AI_CLI_OPEN_AGENTS_METHOD)
  }
  if (!allowed) throw new AiCliDispatchError('USER_CANCELLED', 'the user declined to open the panes')
  // The package may have been disabled or its grant changed while the card was open.
  if (!deps.canDispatch()) throw new AiCliDispatchError('CAPABILITY_DENIED', 'AI CLI panes are unavailable')
  const answers = await Promise.all(agents.map(async (agent) => {
    try {
      return backendAnswer(await deps.openPane(agent))
    } catch {
      return backendAnswer({ ok: false, error_code: 'backend-unavailable' })
    }
  }))
  const result: AiCliOpenAgentsResult = { panes: [] }
  const failed: NonNullable<AiCliOpenAgentsResult['failed']> = []
  answers.forEach((answer, index) => {
    const agent = agents[index]
    if (answer.ok && answer.paneId) {
      deps.store.add(pluginId, workspacePath, answer.paneId)
      result.panes.push({ paneId: answer.paneId, name: answer.name || agent.name, agentKey: agent.agentKey })
    } else {
      failed.push({ index, name: agent.name, agentKey: agent.agentKey, reason: answer.errorCode || 'open-failed' })
    }
  })
  if (failed.length) result.failed = failed
  return result
}

/** Close a pane the package opened in this workspace; any other id is
 *  NOT_FOUND, exactly as a pane that no longer exists. */
export async function closeAiCliAgent(deps: {
  pluginId: string
  workspacePath: string
  paneId: string
  store: AiCliOpenedPanes
  closePane: (paneId: string) => Promise<unknown>
}): Promise<{ ok: boolean }> {
  const { pluginId, workspacePath, paneId, store } = deps
  if (!store.has(pluginId, workspacePath, paneId)) {
    throw new AiCliDispatchError('NOT_FOUND', 'no pane this plugin opened has that id')
  }
  let answer: ReturnType<typeof backendAnswer>
  try {
    answer = backendAnswer(await deps.closePane(paneId))
  } catch {
    return { ok: false }
  }
  if (answer.ok) {
    store.remove(pluginId, workspacePath, paneId)
    return { ok: true }
  }
  if (answer.errorCode === 'unknown-pane-id') {
    store.remove(pluginId, workspacePath, paneId)
    throw new AiCliDispatchError('NOT_FOUND', 'that pane is no longer open')
  }
  return { ok: false }
}

/** A removed package's panes stay open; its record goes, and the user is
 *  told how many of its panes are still there. Never throws. */
export async function releaseAiCliOpenedPanes(deps: {
  pluginId: string
  store: AiCliOpenedPanes
  /** The pane ids the workspace has now, or null when that is unknown. */
  listPaneIds: (workspacePath: string) => Promise<Set<string> | null>
  notify: (count: number) => void
}): Promise<void> {
  let held: Record<string, string[]>
  try {
    held = deps.store.forgetPlugin(deps.pluginId)
  } catch {
    return
  }
  let count = 0
  for (const [workspacePath, ids] of Object.entries(held)) {
    let present: Set<string> | null = null
    try {
      present = await deps.listPaneIds(workspacePath)
    } catch {
      present = null
    }
    count += present ? ids.filter((id) => present!.has(id)).length : ids.length
  }
  if (count > 0) deps.notify(count)
}

const PANES_KEPT: HostStringTable<(plugin: string, n: number) => string> = {
  'en-US': (plugin, n) => n === 1
    ? `${plugin} was removed. The pane it opened is still open.`
    : `${plugin} was removed. The ${n} panes it opened are still open.`,
  'zh-TW': (plugin, n) => `〈${plugin}〉已移除，它開的 ${n} 個分格仍保留。`,
  'zh-CN': (plugin, n) => `〈${plugin}〉已移除，它开的 ${n} 个分格仍保留。`,
  'ja-JP': (plugin, n) => `「${plugin}」を削除しました。このプラグインが開いた ${n} 個のペインはそのまま残っています。`,
  'ko-KR': (plugin, n) => `${plugin}을(를) 제거했어요. 이 플러그인이 연 pane ${n}개는 그대로 남아 있어요.`,
  'vi-VN': (plugin, n) => `Đã gỡ ${plugin}. ${n} pane mà plugin này đã mở vẫn được giữ lại.`,
  'de-DE': (plugin, n) => n === 1
    ? `${plugin} wurde entfernt. Der Bereich, den es geöffnet hat, bleibt erhalten.`
    : `${plugin} wurde entfernt. Die ${n} Bereiche, die es geöffnet hat, bleiben erhalten.`,
  'es-ES': (plugin, n) => n === 1
    ? `Se quitó ${plugin}. El panel que abrió sigue abierto.`
    : `Se quitó ${plugin}. Los ${n} paneles que abrió siguen abiertos.`,
  'fr-FR': (plugin, n) => n === 1
    ? `${plugin} a été supprimé. Le pane qu’il a ouvert reste ouvert.`
    : `${plugin} a été supprimé. Les ${n} panes qu’il a ouverts restent ouverts.`,
  'pt-BR': (plugin, n) => n === 1
    ? `${plugin} foi removido. O painel que ele abriu continua aberto.`
    : `${plugin} foi removido. Os ${n} painéis que ele abriu continuam abertos.`,
  'ru-RU': (plugin, n) => `Плагин ${plugin} удалён. Открытые им панели (${n}) остаются.`,
}

/** The desktop notice after a removed package leaves panes open. */
export function aiCliPanesKeptNotice(pluginName: string, count: number, locale: SupportedLocale): { title: string; body: string } {
  return { title: 'Navide', body: hostStrings(PANES_KEPT, locale)(revealUnsafeLineText(pluginName), count) }
}
