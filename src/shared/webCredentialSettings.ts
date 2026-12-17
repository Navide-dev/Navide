// Settings › Saved sign-ins: the sign-ins Navide Browser saved in the system
// keychain. The page sees the site, the masked user name and dates — never a
// password — and removes one only after the person at this computer confirms.

export interface WebCredentialEntry {
  handle: string
  origin: string
  /** Already masked ("a•••@example.com"). */
  username: string
  savedAt: string
  usedAt?: string
}

export type WebCredentialListResult =
  | { ok: true; available: boolean; items: WebCredentialEntry[] }
  | { ok: false; error: string }

export type WebCredentialRemoveError = 'invalid' | 'not-found' | 'unavailable' | 'busy' | 'not-verified' | 'remove-failed'

export type WebCredentialRemoveResult = { ok: true } | { ok: false; error: WebCredentialRemoveError | string }

export interface WebCredentialSettingsApi {
  list(): Promise<WebCredentialListResult>
  remove(handle: string): Promise<WebCredentialRemoveResult>
}
