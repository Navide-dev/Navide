// The "Account" choices offered when opening a pane (＋ menu, Manual spawn
// dialog). Only accounts the spawn can actually run on are listed: a login
// account whose own config dir is signed in (the backend fixes the pane
// there), and an API key account of a CLI that takes its key per pane. Any
// other pick would be dropped by the backend, so it is never offered.

import type { ApiKeyAgentDelivery, CliProfile } from '../composables/useCliProfiles'
import { isApiKeyProfile, keyRunsPerPane } from '../components/accounts/apiKeyAccount'
import { accountLabel, type AccountLabelSource, type AccountLabelT } from './accountLabel'
import { FOLLOW_SWITCH_AGENT } from './accountFollowSwitch'

export interface SpawnAccountOption {
  id: string
  label: string
  apiKey: boolean
}

/** The subset of useCliProfiles this needs; a test hands in a plain object. */
export interface SpawnAccountSource extends AccountLabelSource {
  profilesForAgent(agentKey: string): CliProfile[]
  accountDirFor?(agentKey: string, profileId: string | null | undefined): { signedIn: boolean } | null
  orderedSlotIds?(agentKey: string): (string | null)[]
  /** How each CLI takes an API key (cli_profiles.list → api_key_agents). */
  apiKeyAgents?: { value: Record<string, ApiKeyAgentDelivery> }
}

/** The accounts a new pane of `agentKey` can be opened on, in the user's
 *  account order. Empty when there is nothing to choose beyond following the
 *  current account. */
export function spawnAccountOptions(
  source: SpawnAccountSource | null | undefined,
  agentKey: string,
  t: AccountLabelT,
): SpawnAccountOption[] {
  if (!source) return []
  const profiles = source.profilesForAgent(agentKey)
  const order = source.orderedSlotIds?.(agentKey)
  const ordered = order ? order.flatMap((id) => profiles.filter((p) => p.id === id)) : profiles
  const keysPerPane =
    keyRunsPerPane(source.apiKeyAgents?.value, agentKey) && source.apiKeyAgents?.value[agentKey]?.available !== false
  const out: SpawnAccountOption[] = []
  for (const p of ordered) {
    if (isApiKeyProfile(p)) {
      if (keysPerPane) out.push({ id: p.id, label: p.name, apiKey: true })
    } else if (agentKey === FOLLOW_SWITCH_AGENT && source.accountDirFor?.(agentKey, p.id)?.signedIn) {
      out.push({ id: p.id, label: accountLabel(source, agentKey, p.id, t), apiKey: false })
    }
  }
  return out
}

/** Whether the pane's account is an API key account (billed by usage). */
export function paneOnApiKey(
  source: { findProfile(id: string | null | undefined): CliProfile | undefined } | null | undefined,
  profileId: string | null | undefined,
): boolean {
  return !!profileId && isApiKeyProfile(source?.findProfile(profileId))
}

/** What `userSpawnProfileId` reads: the accounts and the key chosen for new
 *  panes (cli_profiles.list → paneDefaults). */
export interface PaneDefaultSource {
  findProfile(id: string | null | undefined): CliProfile | undefined
  paneDefaults?: { value: Record<string, string | undefined> }
  apiKeyAgents?: { value: Record<string, ApiKeyAgentDelivery> }
}

/** The account a pane the user opens starts on: their pick, else the API key
 *  chosen for new panes of that CLI. Only the user's own ways of opening a
 *  pane call this; a pane an agent opens names its account itself
 *  (cli_open_agent, where a key must allow agents). Claude and Codex resolve
 *  the chosen key in the backend, so nothing is added for them. */
export function userSpawnProfileId(
  source: PaneDefaultSource | null | undefined,
  agentKey: string,
  picked?: string,
): string | undefined {
  if (picked) return picked
  if (!source || agentKey === 'claude' || agentKey === 'codex') return undefined
  const id = source.paneDefaults?.value[agentKey]
  const profile = id ? source.findProfile(id) : undefined
  if (!isApiKeyProfile(profile) || profile.agentKey !== agentKey) return undefined
  return keyRunsPerPane(source.apiKeyAgents?.value, agentKey) ? id : undefined
}
