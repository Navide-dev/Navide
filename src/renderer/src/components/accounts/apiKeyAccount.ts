import type { ApiKeyAgentDelivery, CliProfile } from '../../composables/useCliProfiles'
import type { useBackend } from '../../composables/useBackend'

/** A CLI profile of the API key kind. The key itself never comes back from the
 *  backend: after saving, only its last four characters exist here. */
export interface ApiKeyProfile extends CliProfile {
  authKind: 'api-key'
  last4: string
  monthlyReminderUsd: number | null
  autoSwitch: boolean
  /** Commanders and other agents may open panes on this key. Off by default. */
  allowAgents?: boolean
}

export type ApiKeyTestResult = 'ok' | 'rejected' | 'unknown'

export interface ApiKeyAnswer {
  ok: boolean
  profile?: ApiKeyProfile
  result?: ApiKeyTestResult
  /** cli_profiles.api_key_store_check: a key can be saved here right now. */
  available?: boolean
  error_code?: string
}

/** The CLIs whose API keys can be added here. The live list, with how each
 *  CLI takes its key and the providers it takes keys for, is
 *  useCliProfiles().apiKeyAgents. */
export const API_KEY_AGENTS: readonly string[] = [
  'claude', 'codex', 'aider', 'antigravity', 'copilot', 'cursor', 'droid', 'goose', 'grok', 'hermes', 'kilo',
  'kimi', 'mcode', 'muse', 'openclaw', 'opencode', 'pi', 'qwen',
]

/** Whether a key of this CLI is chosen per pane (the other panes keep their
 *  account), as the backend declares it in `cli_profiles.list` → api_key_agents. */
export function keyRunsPerPane(agents: Record<string, ApiKeyAgentDelivery> | undefined, agentKey: string): boolean {
  return agents?.[agentKey]?.perPane === true
}

export function isApiKeyProfile(profile: CliProfile | null | undefined): profile is ApiKeyProfile {
  return (profile as Partial<ApiKeyProfile> | null | undefined)?.authKind === 'api-key'
}

/** The `cli_profiles.api_key_*` messages. Accounts themselves come from
 *  `useCliProfiles`: each change here reaches it as `cli_profiles.changed`. */
export function apiKeyAccountCalls(backend: ReturnType<typeof useBackend>) {
  async function call(type: string, payload: Record<string, unknown>): Promise<ApiKeyAnswer> {
    try {
      const resp = await backend.send<ApiKeyAnswer>(type, payload)
      return resp.payload ?? { ok: false, error_code: 'internal-error' }
    } catch {
      return { ok: false, error_code: 'internal-error' }
    }
  }

  return {
    /** `scope`: the provider the key is for, for a CLI that takes keys from
     *  several (useCliProfiles().apiKeyAgents[agentKey].scopes). */
    create: (agentKey: string, name: string, secret: string, monthlyReminderUsd: number | null, scope?: string) =>
      call('cli_profiles.api_key_create', { agentKey, name, secret, monthlyReminderUsd, ...(scope ? { scope } : {}) }),
    update: (
      id: string,
      fields: { name?: string; monthlyReminderUsd?: number | null; autoSwitch?: boolean; allowAgents?: boolean },
    ) =>
      call('cli_profiles.api_key_update', { id, ...fields }),
    replaceSecret: (id: string, secret: string) => call('cli_profiles.api_key_replace', { id, secret }),
    remove: (id: string) => call('cli_profiles.api_key_delete', { id }),
    testPasted: (agentKey: string, secret: string, scope?: string) =>
      call('cli_profiles.api_key_test', { agentKey, secret, ...(scope ? { scope } : {}) }),
    testStored: (id: string) => call('cli_profiles.api_key_test', { id }),
    storeCheck: () => call('cli_profiles.api_key_store_check', {}),
  }
}
