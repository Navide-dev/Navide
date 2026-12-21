import type { useBackend } from '../../composables/useBackend'

/** Whether a sign-in still works (backend cli_login_check). "unknown": Navide
 *  has not found out yet. */
export type LoginState = 'ok' | 'expired' | 'signed-out' | 'unknown'

/** One API key account's spend this month, as Navide estimates it from the
 *  calls it saw (backend spend_reminder.estimates). Null figures: no call yet. */
export interface ApiKeySpendRow {
  profileId: string
  estimatedUsd: number | null
  calls: number | null
  unpricedCalls: number | null
}

export interface ApiKeySpend {
  /** False: no estimate can be read on this machine. */
  available: boolean
  /** Start of the month counted, ISO with offset. */
  since: string
  accounts: ApiKeySpendRow[]
}

/** `cli_profiles.account_status`. */
export interface AccountStatus {
  /** agent -> slot id ("__default__" for the Default row) -> state. */
  loginStates: Record<string, Record<string, LoginState>>
  apiKeySpend: ApiKeySpend
}

export async function fetchAccountStatus(
  backend: Pick<ReturnType<typeof useBackend>, 'send'>,
): Promise<AccountStatus | null> {
  try {
    const resp = await backend.send<AccountStatus>('cli_profiles.account_status', {})
    return resp.ok && resp.payload ? resp.payload : null
  } catch {
    return null
  }
}
