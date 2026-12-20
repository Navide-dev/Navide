import {
  GROUP_CHAT_CAPABILITY_OPERATIONS,
  GROUP_CHAT_ID_MAX_LENGTH,
  GROUP_CHAT_MAX_MEMBERS,
  GROUP_CHAT_MAX_ROUNDS,
  GROUP_CHAT_NAME_MAX_LENGTH,
  GROUP_CHAT_READ_MAX_LIMIT,
  GROUP_CHAT_TEXT_MAX_LENGTH,
  GROUP_CHAT_TOPIC_MAX_LENGTH,
  GROUP_CHAT_USER_SPEAKER,
  GROUP_CHAT_WORD_LIMIT_MAX,
  type GroupChatCapabilityAddress,
} from '../../../packages/plugin-contracts/src/groupChat'
import { AI_CLI_PROFILES } from '../../shared/aiCliProfiles'
import { hostStrings, type HostStringTable } from '../hostLocale'
import type { AiCliDispatchDialogGate } from './aiCliDispatch'
import type { HostConsentAnswer, HostConsentRequest } from './hostConsentCard'

/** Request contract for the `groupChat` system namespace: the plugin's own
 *  group chats. Validators are strict and fail closed; the Host supplies the
 *  plugin id and the workspace from the binding, and the backend
 *  (group_chat_host_api.py) answers NOT_FOUND for a chat the plugin did not
 *  create there. */

export const GROUP_CHAT_METHODS = Object.keys(GROUP_CHAT_CAPABILITY_OPERATIONS) as GroupChatCapabilityAddress[]

/** Operations of the `group-chat` Bridge port (package backends): every
 *  method but `open`, which is the window's. */
export const GROUP_CHAT_BRIDGE_OPERATIONS = Object.entries(GROUP_CHAT_CAPABILITY_OPERATIONS)
  .filter(([address]) => address !== 'groupChat.open')
  .map(([, operation]) => operation)

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const prototype = Object.getPrototypeOf(value)
  return prototype === Object.prototype || prototype === null
}

function hasOnlyKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).every((key) => keys.includes(key))
}

function text(value: unknown, max: number, { allowEmpty = false } = {}): boolean {
  return typeof value === 'string' && value.length <= max && (allowEmpty || value.trim().length > 0)
}

function id(value: unknown): boolean {
  return typeof value === 'string' && value.length > 0 && value.length <= GROUP_CHAT_ID_MAX_LENGTH
}

function optional(value: unknown, check: (value: unknown) => boolean): boolean {
  return value === undefined || check(value)
}

function integer(min: number, max: number): (value: unknown) => boolean {
  return (value) => typeof value === 'number' && Number.isSafeInteger(value) && value >= min && value <= max
}

function members(value: unknown): boolean {
  return Array.isArray(value) && value.length >= 1 && value.length <= GROUP_CHAT_MAX_MEMBERS &&
    value.every(id) && new Set(value).size === value.length
}

function order(value: unknown): boolean {
  return Array.isArray(value) && value.length >= 1 && value.length <= GROUP_CHAT_MAX_MEMBERS + 1 &&
    value.every((item) => item === GROUP_CHAT_USER_SPEAKER || id(item))
}

const rounds = integer(0, GROUP_CHAT_MAX_ROUNDS)
const reason = (value: unknown): boolean => text(value, GROUP_CHAT_TOPIC_MAX_LENGTH, { allowEmpty: true })

/** Validate by backend operation name; shared by the view capability and the
 *  `group-chat` Bridge port so both refuse exactly the same requests. */
export function validateGroupChatOperation(operation: string, value: unknown): value is Record<string, unknown> {
  if (!isPlainObject(value)) return false
  const chat = id(value.chatId)
  switch (operation) {
    case 'create':
      return hasOnlyKeys(value, ['name', 'members', 'maxRounds', 'budgetPerHour', 'quiet']) &&
        text(value.name, GROUP_CHAT_NAME_MAX_LENGTH) && members(value.members) &&
        optional(value.maxRounds, rounds) && optional(value.budgetPerHour, integer(-1, 10_000_000)) &&
        optional(value.quiet, (quiet) => typeof quiet === 'boolean')
    case 'get':
    case 'delete':
    case 'open':
      return hasOnlyKeys(value, ['chatId']) && chat
    case 'set_members':
      return hasOnlyKeys(value, ['chatId', 'members']) && chat && members(value.members)
    case 'set_private_brief':
      return hasOnlyKeys(value, ['chatId', 'paneId', 'text']) && chat && id(value.paneId) &&
        text(value.text, GROUP_CHAT_TEXT_MAX_LENGTH, { allowEmpty: true })
    case 'read':
      return hasOnlyKeys(value, ['chatId', 'afterSeq', 'limit']) && chat &&
        optional(value.afterSeq, integer(0, Number.MAX_SAFE_INTEGER)) &&
        optional(value.limit, integer(1, GROUP_CHAT_READ_MAX_LIMIT))
    case 'say':
    case 'summary':
      return hasOnlyKeys(value, ['chatId', 'text']) && chat && text(value.text, GROUP_CHAT_TEXT_MAX_LENGTH)
    case 'moderate_start':
      return hasOnlyKeys(value, ['chatId', 'topic', 'order', 'wordLimit', 'maxRounds']) && chat &&
        text(value.topic, GROUP_CHAT_TOPIC_MAX_LENGTH) && order(value.order) &&
        optional(value.wordLimit, integer(1, GROUP_CHAT_WORD_LIMIT_MAX)) && optional(value.maxRounds, rounds)
    case 'moderate_next':
    case 'moderate_converge':
      return hasOnlyKeys(value, ['chatId', 'reason']) && chat && optional(value.reason, reason)
    case 'moderate_end':
      return hasOnlyKeys(value, ['chatId', 'conclusion']) && chat &&
        text(value.conclusion, GROUP_CHAT_TEXT_MAX_LENGTH)
    case 'intervene':
      return hasOnlyKeys(value, ['chatId', 'text', 'to']) && chat &&
        text(value.text, GROUP_CHAT_TEXT_MAX_LENGTH) && optional(value.to, id)
  }
  return false
}

export function groupChatOperation(address: string): string | null {
  return Object.hasOwn(GROUP_CHAT_CAPABILITY_OPERATIONS, address)
    ? GROUP_CHAT_CAPABILITY_OPERATIONS[address as GroupChatCapabilityAddress]
    : null
}

export function validateGroupChatRequest(address: string, value: unknown): value is Record<string, unknown> {
  const operation = groupChatOperation(address)
  return operation !== null && validateGroupChatOperation(operation, value)
}

export type GroupChatErrorCode =
  | 'CAPABILITY_DENIED' | 'INVALID_ARGUMENT' | 'NOT_FOUND' | 'USER_CANCELLED' | 'BACKEND_UNAVAILABLE' | 'INTERNAL_ERROR'

/** Thrown by the Host adapter; the broker answers with `code`. */
export class GroupChatCapabilityError extends Error {
  constructor(readonly code: GroupChatErrorCode, message: string) {
    super(message)
  }
}

/** The backend's answer to `groupChat.public` as the plugin sees it: the
 *  catalog's codes only, NOT_FOUND worded the same whether or not the chat
 *  exists. */
export function groupChatResult(response: {
  ok: boolean
  payload: unknown
  error: { code: string; message: string } | null
}): unknown {
  if (response.ok) return response.payload
  const code = response.error?.code ?? ''
  if (code === 'NOT_FOUND') throw new GroupChatCapabilityError('NOT_FOUND', 'no such group chat')
  if (code === 'INVALID_ARGUMENT' || code === 'BAD_REQUEST') {
    throw new GroupChatCapabilityError('INVALID_ARGUMENT', response.error?.message || 'invalid group chat request')
  }
  if (code === 'UNAUTHORIZED') throw new GroupChatCapabilityError('BACKEND_UNAVAILABLE', 'the backend is not ready')
  throw new GroupChatCapabilityError('INTERNAL_ERROR', 'the group chat call failed')
}

/** The backend payload of one call: the plugin id, its name and the workspace
 *  are the Host binding's, never the request's. */
export function groupChatPublicPayload(
  pluginId: string,
  pluginName: string,
  workspacePath: string,
  operation: string,
  args: Record<string, unknown>,
): Record<string, unknown> {
  return { plugin_id: pluginId, plugin_name: pluginName, workspace_path: workspacePath, operation, arguments: args }
}

/** `plugins.group_chat.presence`: the plugins with a live view that would get
 *  groupChat events, each with the workspaces those views are bound to (a
 *  plugin moderates only the chats of those workspaces). Sorted, so an
 *  unchanged report is sent once. */
export function groupChatPresence(
  views: Iterable<{ pluginId: string; workspacePath: string; receivesGroupChatEvents: boolean }>,
): Record<string, string[]> {
  const byPlugin = new Map<string, Set<string>>()
  for (const view of views) {
    if (!view.receivesGroupChatEvents || !view.workspacePath) continue
    const paths = byPlugin.get(view.pluginId) ?? new Set<string>()
    paths.add(view.workspacePath)
    byPlugin.set(view.pluginId, paths)
  }
  const out: Record<string, string[]> = {}
  for (const id of [...byPlugin.keys()].sort()) out[id] = [...byPlugin.get(id)!].sort()
  return out
}

/** The consent card kind and dialog-gate method for adding the user's panes
 *  to a plugin's group chat. */
export const GROUP_CHAT_MEMBERS_KIND = 'plugin.group_members'
export const GROUP_CHAT_MEMBERS_METHOD = 'groupChat.members'

export interface GroupChatMemberPane {
  paneId: string
  name: string
  agentKey: string
}

const GROUP_LINE: HostStringTable<(name: string) => string> = {
  'en-US': (name) => `Group chat: ${name}`,
  'zh-TW': (name) => `群組對話：${name}`,
  'zh-CN': (name) => `群组对话：${name}`,
  'ja-JP': (name) => `グループチャット：${name}`,
  'ko-KR': (name) => `그룹 채팅: ${name}`,
  'vi-VN': (name) => `Nhóm trò chuyện: ${name}`,
  'de-DE': (name) => `Gruppenchat: ${name}`,
  'es-ES': (name) => `Chat de grupo: ${name}`,
  'fr-FR': (name) => `Discussion de groupe\u00a0: ${name}`,
  'pt-BR': (name) => `Chat em grupo: ${name}`,
  'ru-RU': (name) => `Групповой чат: ${name}`,
}

/** One card for the panes a call adds: a row per pane with its name, its CLI
 *  and the group chat it joins. */
export function groupChatMembersCard(request: {
  pluginId: string
  pluginName: string
  workspacePath: string
  chatName: string
  panes: GroupChatMemberPane[]
  locale: string
}): HostConsentRequest {
  const groupLine = request.chatName ? hostStrings(GROUP_LINE, request.locale)(request.chatName) : ''
  return {
    kind: GROUP_CHAT_MEMBERS_KIND,
    plugin: { id: request.pluginId, name: request.pluginName },
    workspace: request.workspacePath,
    items: request.panes.map((pane) => {
      const cli = (AI_CLI_PROFILES as Record<string, { label?: string }>)[pane.agentKey]?.label ?? pane.agentKey
      return { id: pane.paneId, label: pane.name || pane.paneId, lines: [cli, groupLine].filter(Boolean) }
    }),
  }
}

/** Before `create` or `set_members` reaches the backend: the panes the call
 *  adds that this plugin did not open itself (aiCli.openAgents, already
 *  confirmed) are shown on one card, since the chat will talk to them.
 *  Declined, unanswered, or asked while another of the plugin's cards is open
 *  or just declined: USER_CANCELLED and nothing changes. */
export async function confirmGroupChatMembers(deps: {
  pluginId: string
  pluginName: string
  workspacePath: string
  operation: string
  args: Record<string, unknown>
  /** The pane was opened by this plugin in this workspace. */
  opened: (paneId: string) => boolean
  /** set_members: the chat's name and members, or null when they cannot be
   *  read (not this plugin's chat, or the lookup failed). */
  chat: (chatId: string) => Promise<{ name: string; members: string[] } | null>
  /** The workspace's panes, for their names and CLIs. */
  panes: () => Promise<GroupChatMemberPane[]>
  gate: Pick<AiCliDispatchDialogGate, 'begin' | 'end'>
  ask: (request: HostConsentRequest) => Promise<HostConsentAnswer>
  canDispatch: () => boolean
  locale: string
}): Promise<void> {
  if (deps.operation !== 'create' && deps.operation !== 'set_members') return
  let chatName = String(deps.args.name ?? '')
  let current: string[] = []
  if (deps.operation === 'set_members') {
    // Fail closed: when the current members cannot be read, every pane the
    // plugin did not open is asked about (a chat that is not this plugin's is
    // still refused by the backend afterwards).
    let chat: { name: string; members: string[] } | null = null
    try {
      chat = await deps.chat(String(deps.args.chatId))
    } catch {
      chat = null
    }
    chatName = chat?.name ?? ''
    current = chat?.members ?? []
  }
  const added = (deps.args.members as string[]).filter((id) => !current.includes(id) && !deps.opened(id))
  if (!added.length) return
  let known: GroupChatMemberPane[] = []
  try {
    known = await deps.panes()
  } catch {
    known = []
  }
  // A pane not listed is still asked about, by its id.
  const panes = added.map((id) => known.find((pane) => pane.paneId === id) ?? { paneId: id, name: id, agentKey: '' })
  if (!deps.gate.begin(deps.pluginId, GROUP_CHAT_MEMBERS_METHOD)) {
    throw new GroupChatCapabilityError('USER_CANCELLED', 'another confirmation of this plugin is open or was just declined')
  }
  let allowed = false
  try {
    allowed = (await deps.ask(groupChatMembersCard({
      pluginId: deps.pluginId, pluginName: deps.pluginName, workspacePath: deps.workspacePath,
      chatName, panes, locale: deps.locale,
    }))) === true
  } finally {
    deps.gate.end(deps.pluginId, !allowed, GROUP_CHAT_MEMBERS_METHOD)
  }
  if (!allowed) throw new GroupChatCapabilityError('USER_CANCELLED', 'the user declined to add the panes')
  // The plugin may have been disabled or its grant changed while the card was open.
  if (!deps.canDispatch()) throw new GroupChatCapabilityError('CAPABILITY_DENIED', 'group chats are unavailable')
}
