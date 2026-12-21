import {
  AGENTS_EVENTS,
  type AgentsEventAddress,
} from '../../../packages/plugin-contracts/src/agents'
import {
  GROUP_CHAT_EVENTS,
  type GroupChatEventAddress,
} from '../../../packages/plugin-contracts/src/groupChat'

/** The backend's `plugins.host_event` frame (backend/agent_team_backend/
 *  plugin_host_events.py): one Host event for the plugins of one workspace.
 *  Validated strictly and fail closed, so a field the backend should never
 *  send (message text, a session id) is dropped with the whole frame instead
 *  of reaching a plugin. */
export const HOST_AGENT_EVENT_TYPE = 'plugins.host_event'

/** The Host event about a workspace itself, sent through the same frame
 *  (Plan P5). Its payload is always empty. */
export const WORKSPACE_OPENED_EVENT = 'workspace.opened'

export interface HostAgentEvent {
  event: AgentsEventAddress | GroupChatEventAddress | typeof WORKSPACE_OPENED_EVENT
  workspacePath: string
  /** groupChat.* only: the one plugin the event is for (the chat's owner). */
  pluginId?: string
  payload: Record<string, string | number | boolean | null>
}

type FieldType = 'string' | 'number' | 'boolean' | 'number|null' | 'senderType' | 'segmentEndReason'

const PANE = { paneId: 'string', name: 'string' } as const

/** Exact payload fields per event; pinned against capabilities-v1.json. */
export const AGENTS_EVENT_FIELDS: Record<AgentsEventAddress, Record<string, FieldType>> = {
  'agents.paneCreated': { ...PANE, agentKey: 'string', spawnedBy: 'string' },
  'agents.paneClosed': PANE,
  'agents.turnEnded': PANE,
  'agents.paneIdle': PANE,
  'agents.messageReceived': {
    id: 'string', createdAt: 'number', status: 'string', sender: 'string', recipient: 'string',
    kind: 'string', reason: 'string', deliveredAt: 'number|null', correlationId: 'string',
    replyTo: 'string', bodyLength: 'number',
  },
  'agents.planStageChanged': { relPath: 'string', stage: 'string', previousStage: 'string' },
  'agents.pipelineNodeChanged': {
    pipelineId: 'string', nodeId: 'string', status: 'string', previousStatus: 'string',
  },
  'agents.scheduleFired': { jobId: 'string', name: 'string', actionKind: 'string', manual: 'boolean' },
}

/** Exact payload fields of the groupChat.* events; pinned against capabilities-v1.json. */
export const GROUP_CHAT_EVENT_FIELDS: Record<GroupChatEventAddress, Record<string, FieldType>> = {
  'groupChat.message': { chatId: 'string', seq: 'number', kind: 'string', senderType: 'senderType', sender: 'string' },
  'groupChat.turn': { chatId: 'string', segmentId: 'string', speaker: 'string', round: 'number', turn: 'number' },
  'groupChat.conclusionRequested': { chatId: 'string', segmentId: 'string', reason: 'string' },
  'groupChat.segmentEnded': { chatId: 'string', segmentId: 'string', reason: 'segmentEndReason' },
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const prototype = Object.getPrototypeOf(value)
  return prototype === Object.prototype || prototype === null
}

function fieldMatches(type: FieldType, value: unknown): boolean {
  switch (type) {
    case 'string': return typeof value === 'string'
    case 'boolean': return typeof value === 'boolean'
    case 'number': return typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
    case 'number|null': return value === null || fieldMatches('number', value)
    case 'senderType': return value === 'pane' || value === 'user' || value === 'plugin' || value === 'system'
    case 'segmentEndReason':
      return value === 'maxRounds' || value === 'converged' || value === 'budget' || value === 'user' || value === 'plugin'
  }
}

export function isAgentsEvent(value: unknown): value is AgentsEventAddress {
  return typeof value === 'string' && (AGENTS_EVENTS as readonly string[]).includes(value)
}

export function isGroupChatEvent(value: unknown): value is GroupChatEventAddress {
  return typeof value === 'string' && (GROUP_CHAT_EVENTS as readonly string[]).includes(value)
}

function payloadMatches(payload: Record<string, unknown>, fields: Record<string, FieldType>): boolean {
  const payloadKeys = Object.keys(payload)
  if (payloadKeys.length !== Object.keys(fields).length) return false
  return payloadKeys.every((key) => fields[key] !== undefined && fieldMatches(fields[key], payload[key]))
}

/** Parse one frame payload, or null when anything about it is off. A
 *  groupChat.* frame also names the plugin it is for (`plugin_id`). */
export function parseHostAgentEvent(frame: unknown): HostAgentEvent | null {
  if (!isPlainObject(frame)) return null
  const keys = Object.keys(frame)
  if (isGroupChatEvent(frame.event)) {
    if (keys.length !== 4 || !keys.every(key => ['event', 'workspace_path', 'plugin_id', 'payload'].includes(key))) return null
    const { event, workspace_path: workspacePath, plugin_id: pluginId, payload } = frame
    if (typeof workspacePath !== 'string' || workspacePath.length === 0 || !isPlainObject(payload)) return null
    if (typeof pluginId !== 'string' || pluginId.length === 0) return null
    if (!payloadMatches(payload, GROUP_CHAT_EVENT_FIELDS[event])) return null
    return { event, workspacePath, pluginId, payload: payload as HostAgentEvent['payload'] }
  }
  if (keys.length !== 3 || !keys.every(key => ['event', 'workspace_path', 'payload'].includes(key))) return null
  const { event, workspace_path: workspacePath, payload } = frame
  if (typeof workspacePath !== 'string' || workspacePath.length === 0 || !isPlainObject(payload)) return null
  if (event === WORKSPACE_OPENED_EVENT) {
    return Object.keys(payload).length === 0 ? { event, workspacePath, payload: {} } : null
  }
  if (!isAgentsEvent(event)) return null
  const fields = AGENTS_EVENT_FIELDS[event]
  const payloadKeys = Object.keys(payload)
  if (payloadKeys.length !== Object.keys(fields).length) return null
  for (const key of payloadKeys) {
    const type = fields[key]
    if (type === undefined || !fieldMatches(type, payload[key])) return null
  }
  return { event, workspacePath, payload: payload as HostAgentEvent['payload'] }
}
