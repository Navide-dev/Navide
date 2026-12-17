// Settings › Saved sign-ins: the sign-ins Navide Browser saved in the system
// keychain. The page sees the site, the masked user name, the risk level and
// dates — never a password — and adds, edits or removes one, or lowers its
// risk level, only after the person at this computer confirms.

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

export type WebCredentialEditError = 'cancelled' | 'not-verified' | 'busy' | 'invalid' | 'not-found' | 'unavailable' | 'failed'

/** Add and edit: the item as listed, never what was typed. */
export type WebCredentialEditResult = { ok: true; item: WebCredentialEntry } | { ok: false; error: WebCredentialEditError | string }

export interface WebCredentialSettingsApi {
  list(): Promise<WebCredentialListResult>
  remove(handle: string): Promise<WebCredentialRemoveResult>
  /** Lowering to normal needs the person at this computer to confirm. */
  setRisk(handle: string, risk: WebCredentialRisk): Promise<WebCredentialSetRiskResult>
  /** After the person at this computer confirms, main opens its own sign-in
   *  dialog; the password is typed there, never in this page. */
  add(): Promise<WebCredentialEditResult>
  edit(handle: string): Promise<WebCredentialEditResult>
}
