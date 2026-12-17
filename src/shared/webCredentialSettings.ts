// Settings › Saved sign-ins: the sign-ins Navide Browser saved in the system
// keychain. The page sees the site, the masked user name, the risk level and
// dates — never a password — and removes one, or lowers its risk level, only
// after the person at this computer confirms.

export type WebCredentialRisk = 'normal' | 'high'

export interface WebCredentialEntry {
  handle: string
  origin: string
  /** Already masked ("a•••@example.com"). */
  username: string
  risk: WebCredentialRisk
  savedAt: string
  usedAt?: string
}

export type WebCredentialListResult =
  | { ok: true; available: boolean; items: WebCredentialEntry[] }
  | { ok: false; error: string }

export type WebCredentialRemoveError = 'invalid' | 'not-found' | 'unavailable' | 'busy' | 'not-verified' | 'remove-failed'

export type WebCredentialRemoveResult = { ok: true } | { ok: false; error: WebCredentialRemoveError | string }

export type WebCredentialSetRiskError = 'invalid' | 'not-found' | 'busy' | 'not-verified' | 'failed'

export type WebCredentialSetRiskResult = { ok: true } | { ok: false; error: WebCredentialSetRiskError | string }

export interface WebCredentialSettingsApi {
  list(): Promise<WebCredentialListResult>
  remove(handle: string): Promise<WebCredentialRemoveResult>
  /** Lowering to normal needs the person at this computer to confirm. */
  setRisk(handle: string, risk: WebCredentialRisk): Promise<WebCredentialSetRiskResult>
}
