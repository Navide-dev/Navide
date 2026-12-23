/** The user's confirmation of one batch of actions an agent wants a plugin to
 *  take, declared with `agentConfirm` in `permissions.system` (0.2.59).
 *
 *  `agentConfirm.request` puts the question on Navide's desktop confirmation
 *  card (main window only, never a chat) and answers at once with an id; the
 *  plugin reads the user's answer later with `agentConfirm.status`. Only an
 *  agent-tool call of the plugin may open one (`CAPABILITY_DENIED` otherwise);
 *  the card is open `AGENT_CONFIRM_TTL_MS`, after which an unanswered request
 *  reads `expired`; a plugin may have `AGENT_CONFIRM_MAX_PENDING` waiting at
 *  once (`RESOURCE_LIMIT` after that). Any call of the same plugin may read its
 *  own answers; an id it does not own reads `expired`. */

/** How long the user has to answer, in milliseconds. */
export const AGENT_CONFIRM_TTL_MS = 60_000
/** Most requests one plugin may have waiting at once. */
export const AGENT_CONFIRM_MAX_PENDING = 3
/** Longest summary line, in characters. One line, plain text. */
export const AGENT_CONFIRM_MAX_SUMMARY_LENGTH = 300
/** Most detail lines one request may carry. */
export const AGENT_CONFIRM_MAX_LINES = 20
/** Longest detail line, in characters. One line, plain text. */
export const AGENT_CONFIRM_MAX_LINE_LENGTH = 300
/** Longest destination (a URL, a path or a service name), in characters. One line, plain text. */
export const AGENT_CONFIRM_MAX_DESTINATION_LENGTH = 300
/** The risks a request may declare. The card warns on `medium` and `high`;
 *  `low`, like none declared, shows no warning. */
export const AGENT_CONFIRM_RISKS = ['low', 'medium', 'high'] as const

export type AgentConfirmRisk = typeof AGENT_CONFIRM_RISKS[number]

export type AgentConfirmState = 'pending' | 'approved' | 'rejected' | 'expired'

export interface AgentConfirmParams {
  /** `risk`: the plugin's own reading of the batch. `destination`: where the
   *  batch acts or sends data, listed on its own line of the card. */
  'agentConfirm.request': { summary: string; lines?: string[]; risk?: AgentConfirmRisk; destination?: string }
  'agentConfirm.status': { confirmation_id: string }
}

export interface AgentConfirmResults {
  /** `expires_at`: milliseconds since the epoch. */
  'agentConfirm.request': { confirmation_id: string; expires_at: number }
  'agentConfirm.status': { state: AgentConfirmState; expires_at: number | null; decided_at: number | null }
}
