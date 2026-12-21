import { randomUUID } from 'node:crypto'
import {
  AGENT_CONFIRM_MAX_DESTINATION_LENGTH,
  AGENT_CONFIRM_MAX_LINE_LENGTH,
  AGENT_CONFIRM_MAX_LINES,
  AGENT_CONFIRM_MAX_PENDING,
  AGENT_CONFIRM_MAX_SUMMARY_LENGTH,
  AGENT_CONFIRM_RISKS,
  AGENT_CONFIRM_TTL_MS,
  type AgentConfirmRisk,
  type AgentConfirmState,
} from '../../../packages/plugin-contracts/src/agentConfirm'
import type { HostConsentAnswer, HostConsentRequest } from './hostConsentCard'

export {
  AGENT_CONFIRM_MAX_DESTINATION_LENGTH,
  AGENT_CONFIRM_MAX_LINE_LENGTH,
  AGENT_CONFIRM_MAX_LINES,
  AGENT_CONFIRM_MAX_PENDING,
  AGENT_CONFIRM_MAX_SUMMARY_LENGTH,
  AGENT_CONFIRM_RISKS,
  AGENT_CONFIRM_TTL_MS,
  type AgentConfirmRisk,
  type AgentConfirmState,
}

/**
 * 0.2.59: a plugin asks the user to confirm one batch of actions an agent
 * wants it to take (`agentConfirm.request`, the `agent-confirm` Bridge port),
 * and reads the answer later (`agentConfirm.status`).
 *
 * The question goes on the change gate's desktop card (kind
 * `plugin.action_confirm`, main window only, never a chat), the same card as
 * every other consent the Host asks for. It is open for
 * AGENT_CONFIRM_TTL_MS: no answer by then is `expired`, and the card is
 * withdrawn so a later press does nothing. Each request is its own: a plugin
 * opens a new one for every batch and binds the answer to that batch itself.
 *
 * Only an admitted agent-tool call of the plugin may open one (the dispatcher
 * checks that); any call of the same plugin may read its own answers.
 */

export const AGENT_CONFIRM_METHODS = ['agentConfirm.request', 'agentConfirm.status'] as const
/** Operations of the backend Bridge port `agent-confirm`. */
export const AGENT_CONFIRM_BRIDGE_OPERATIONS = ['request', 'status'] as const
/** The change gate kind the card is filed as (host_consent.KINDS). */
export const AGENT_CONFIRM_KIND = 'plugin.action_confirm'
/** How long an answer stays readable after the request was opened. */
export const AGENT_CONFIRM_KEEP_MS = 10 * 60_000

export type AgentConfirmErrorCode = 'CAPABILITY_DENIED' | 'INVALID_ARGUMENT' | 'RESOURCE_LIMIT' | 'BACKEND_UNAVAILABLE'

export class AgentConfirmError extends Error {
  constructor(readonly code: AgentConfirmErrorCode, message: string) {
    super(message)
    this.name = 'AgentConfirmError'
  }
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return false
  const prototype = Object.getPrototypeOf(value)
  return prototype === Object.prototype || prototype === null
}

function isLine(value: unknown, max: number): value is string {
  return typeof value === 'string' && value.trim().length > 0 && value.length <= max && !/[\r\n]/.test(value)
}

const REQUEST_KEYS = new Set(['summary', 'lines', 'risk', 'destination'])

/** `request`: `{summary, lines?, risk?, destination?}`, one line each, plain
 *  text; `risk` one of AGENT_CONFIRM_RISKS.
 *  `status`: `{confirmation_id}`. Nothing else. */
export function validateAgentConfirmOperation(operation: string, value: unknown): value is Record<string, unknown> {
  if (!isPlainObject(value)) return false
  const keys = Object.keys(value)
  if (operation === 'status') {
    return keys.length === 1 && typeof value.confirmation_id === 'string' &&
      value.confirmation_id.length > 0 && value.confirmation_id.length <= 64
  }
  if (operation !== 'request' || !keys.every((key) => REQUEST_KEYS.has(key))) return false
  if (!isLine(value.summary, AGENT_CONFIRM_MAX_SUMMARY_LENGTH)) return false
  if (value.risk !== undefined && !(AGENT_CONFIRM_RISKS as readonly unknown[]).includes(value.risk)) return false
  if (value.destination !== undefined && !isLine(value.destination, AGENT_CONFIRM_MAX_DESTINATION_LENGTH)) return false
  const lines = value.lines
  return lines === undefined || (
    Array.isArray(lines) && lines.length <= AGENT_CONFIRM_MAX_LINES &&
    lines.every((line) => isLine(line, AGENT_CONFIRM_MAX_LINE_LENGTH))
  )
}

export interface AgentConfirmCaller {
  pluginId: string
  /** The plugin's display name, for the card. */
  name: string
  /** The pane whose agent made the call, when there is one. */
  paneId: string | null
  workspace: string | null
}

interface Entry {
  pluginId: string
  state: AgentConfirmState
  createdAt: number
  expiresAt: number
  decidedAt: number | null
}

/** Ask on the change gate's card; resolves with the user's answer. */
export type AgentConfirmAsk = (request: HostConsentRequest, signal: AbortSignal) => Promise<HostConsentAnswer>

export class AgentConfirmations {
  private readonly entries = new Map<string, Entry>()

  constructor(
    private readonly ask: AgentConfirmAsk,
    private readonly now: () => number = Date.now,
    private readonly ttlMs = AGENT_CONFIRM_TTL_MS,
  ) {}

  /** Put the card up and answer at once; the user's answer is read with {@link status}. */
  request(caller: AgentConfirmCaller, args: Record<string, unknown>): { confirmation_id: string; expires_at: number } {
    this.purge()
    const waiting = [...this.entries.values()].filter((entry) => entry.pluginId === caller.pluginId && this.stateOf(entry) === 'pending')
    if (waiting.length >= AGENT_CONFIRM_MAX_PENDING) {
      throw new AgentConfirmError('RESOURCE_LIMIT', `A Navide plugin may have ${AGENT_CONFIRM_MAX_PENDING} confirmations waiting at once.`)
    }
    const id = randomUUID()
    const createdAt = this.now()
    const entry: Entry = { pluginId: caller.pluginId, state: 'pending', createdAt, expiresAt: createdAt + this.ttlMs, decidedAt: null }
    this.entries.set(id, entry)
    const controller = new AbortController()
    // The card is withdrawn when the time is up, so a later press does nothing.
    const timer = setTimeout(() => controller.abort(), this.ttlMs)
    const lines = (args.lines as string[] | undefined) ?? []
    const risk = args.risk as AgentConfirmRisk | undefined
    const destination = (args.destination as string | undefined)?.trim()
    void this.ask({
      kind: AGENT_CONFIRM_KIND,
      plugin: { id: caller.pluginId, name: caller.name },
      ...(caller.workspace ? { workspace: caller.workspace } : {}),
      ...(caller.paneId ? { paneId: caller.paneId } : {}),
      items: [{
        id: '1',
        label: args.summary as string,
        ...(lines.length ? { lines } : {}),
        ...(risk ? { risk } : {}),
        ...(destination ? { destination } : {}),
      }],
    }, controller.signal).then((answer) => answer, () => null).then((answer) => {
      clearTimeout(timer)
      if (entry.state !== 'pending') return
      const late = this.now() > entry.expiresAt
      entry.state = answer === true && !late ? 'approved' : answer === false ? 'rejected' : 'expired'
      entry.decidedAt = this.now()
    })
    return { confirmation_id: id, expires_at: entry.expiresAt }
  }

  /** The answer to one of this plugin's requests. An id it does not own, or
   *  one forgotten after AGENT_CONFIRM_KEEP_MS, reads as `expired`. */
  status(pluginId: string, confirmationId: string): { state: AgentConfirmState; expires_at: number | null; decided_at: number | null } {
    this.purge()
    const entry = this.entries.get(confirmationId)
    if (!entry || entry.pluginId !== pluginId) return { state: 'expired', expires_at: null, decided_at: null }
    return { state: this.stateOf(entry), expires_at: entry.expiresAt, decided_at: entry.decidedAt }
  }

  private stateOf(entry: Entry): AgentConfirmState {
    return entry.state === 'pending' && this.now() > entry.expiresAt ? 'expired' : entry.state
  }

  private purge(): void {
    const now = this.now()
    for (const [id, entry] of this.entries) {
      if (now - entry.createdAt > AGENT_CONFIRM_KEEP_MS) this.entries.delete(id)
    }
  }
}
