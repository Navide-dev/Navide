import { type AgentAccountSwitchAccounts } from './agentAccountSwitch'
import { emailLocalPart } from './accountLabel'

/**
 * A chat's account menu (Telegram /account and the "switch account" button on
 * a usage-limit notice; plan telegram_904bcf): ui.accounts.channelMenu, reached
 * only from the backend's channels layer with the bound pane as caller. It
 * lists the rows the usage badge shows for the CLI — remaining %, stale, signed
 * out — named the way the pane header chip names an account (accountChipLabel):
 * the alias, else the email's local part, else the given name. Never a whole
 * email address or a credential. The switch itself is not made here: the
 * backend runs the shared no-confirm account switch.
 *
 * Every CLI the shared switch takes is offered, as cli_account_switch takes
 * it; "switch only this pane" is claude's alone (its panes can run inside an
 * account's own folder). An API key is listed only when the user lets agents
 * use it (allowAgents).
 */

/** The CLI whose panes can be moved one at a time. */
export const PANE_SWITCH_AGENT = 'claude'
const DEFAULT_SLOT_ID = '__default__'

export interface ChannelAccountRow {
  /** "__default__" for the built-in Default. */
  id: string
  /** The user's alias, the email's local part, or the account's name (an auto-added account's name may be an email; the backend masks it). */
  label: string
  /** What a group chat shows, read by others too: the alias or the account's name, never
   *  email-derived beyond what the backend masks ('' = the generic Default). */
  groupLabel: string
  /** The built-in Default with no alias or email: label is the generic "Default", which the chat words in its own language. */
  builtin: boolean
  /** Remaining % of the headline window, or null when there is no reading. */
  remaining: number | null
  stale: boolean
  signedOut: boolean
  active: boolean
  /** An API key the user lets agents use: billed per use, no quota reading. */
  apiKey: boolean
}

export interface ChannelAccountDeps {
  accounts: AgentAccountSwitchAccounts & {
    profilesForAgent: (agentKey: string) => { id: string; authKind?: string; allowAgents?: boolean }[]
    /** Every account in the user's order (null = Default), as automatic switching ranks them. */
    orderedSlotIds: (agentKey: string) => (string | null)[]
    signedOut: (agentKey: string, profileId: string | null) => boolean
    /** The signed-in email, when the CLI reports one. */
    email: (agentKey: string, profileId: string | null) => string | null
  }
  /** remainingPercent(accountUsageFor(...)) and its stale flag, as the badge reads them. */
  usage: (agentKey: string, profileId: string | null) => { remaining: number | null; stale: boolean }
  /** Panes running inside an account's own folder: a live switch does not move them. */
  fixedCount: () => number
  /** How the chat's bound pane runs, for its "switch only this pane" toggle (plan
   *  tg_6e9f17); undefined for a pane this window does not hold. */
  pane?: (paneId: string) => { name: string; fixed: boolean; profileId: string | null } | undefined
}

export function channelAccountMenu(args: Record<string, unknown>, deps: ChannelAccountDeps): Record<string, unknown> {
  const agentKey = String(args.agentKey ?? '')
  if (!agentKey) return { status: 'unsupported', agentKey }
  const active = deps.accounts.defaultProfileId(agentKey)
  const keys = deps.accounts.profilesForAgent(agentKey).filter((p) => p.authKind === 'api-key')
  const hidden = new Set(keys.filter((p) => p.allowAgents !== true).map((p) => p.id))
  const allowed = new Set(keys.filter((p) => p.allowAgents === true).map((p) => p.id))
  const ids = deps.accounts.orderedSlotIds(agentKey).filter((id) => id === null || !hidden.has(id))
  const rows: ChannelAccountRow[] = ids.map((id) => {
    const apiKey = id !== null && allowed.has(id)
    const usage = apiKey ? { remaining: null, stale: false } : deps.usage(agentKey, id)
    const alias = deps.accounts.aliasFor(agentKey, id)
    const email = deps.accounts.email(agentKey, id)
    const given = id === null ? '' : deps.accounts.findProfile(id)?.name ?? id
    const named = alias || (email ? emailLocalPart(email) : '') || given
    return {
      id: id ?? DEFAULT_SLOT_ID,
      label: named || 'Default',
      groupLabel: alias || given,
      builtin: !named,
      remaining: usage.remaining,
      stale: usage.stale,
      signedOut: !apiKey && deps.accounts.signedOut(agentKey, id),
      active: id === active,
      apiKey,
    }
  })
  const pane = args.paneId && agentKey === PANE_SWITCH_AGENT ? deps.pane?.(String(args.paneId)) : undefined
  return {
    status: 'ok', agentKey, activeId: active ?? DEFAULT_SLOT_ID, fixedCount: deps.fixedCount(), rows,
    ...(pane ? { pane: { name: pane.name, fixed: pane.fixed, profileId: pane.profileId ?? DEFAULT_SLOT_ID } } : {}),
  }
}
