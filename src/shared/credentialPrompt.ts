/** The sign-in dialog of the credential vault: a Host-only view main lays
 *  over a window. Its preload exposes only these calls; what the user types
 *  goes to main and nowhere else. */

export interface CredentialPromptStrings {
  title: string
  subtitle: string
  site: string
  username: string
  usernamePlaceholder: string
  password: string
  showPassword: string
  hidePassword: string
  save: string
  saveUnavailable: string
  risk: string
  riskNormal: string
  riskHigh: string
  riskNormalHelp: string
  riskHighHelp: string
  cancel: string
  enter: string
  close: string
  addTitle: string
  editTitle: string
  /** Placeholder of the edit dialog's password field. */
  keepPassword: string
  add: string
  saveChanges: string
  badOrigin: string
}

/** fill: a page asked for a sign-in; add and edit: Settings › Saved sign-ins. */
export type CredentialPromptMode = 'fill' | 'add' | 'edit'

/** The origin a sign-in may be saved for and filled into: https only, no
 *  user info, the default port folded in. Null for anything else. */
export function credentialOrigin(url: string): string | null {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return null
  }
  if (parsed.protocol !== 'https:' || parsed.username || parsed.password || !parsed.hostname) return null
  return parsed.origin
}

export interface CredentialPromptInit {
  promptId: string
  /** The site the sign-in is for, shown read-only; empty in the add dialog. */
  origin: string
  dark: boolean
  /** Absent means fill. */
  mode?: CredentialPromptMode
  /** Edit: the masked user name, shown read-only. */
  username?: string
  /** Edit: the current risk level. */
  risk?: CredentialPromptRisk
  /** False when this computer has no safe store: the box is off and disabled. */
  canSave: boolean
  strings: CredentialPromptStrings
}

/** How a saved sign-in is guarded when filled; chosen when it is saved. */
export type CredentialPromptRisk = 'normal' | 'high'

export interface CredentialPromptSubmission {
  /** Add only: the site typed, as its https origin. */
  origin?: string
  username: string
  /** Edit: empty keeps the current password. */
  password: string
  save: boolean
  risk: CredentialPromptRisk
}

export interface CredentialPromptBridge {
  ready(listener: (init: CredentialPromptInit) => void): void
  submit(promptId: string, submission: CredentialPromptSubmission): void
  cancel(promptId: string): void
}
