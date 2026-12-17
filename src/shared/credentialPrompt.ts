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
}

export interface CredentialPromptInit {
  promptId: string
  /** The site the sign-in is for, shown read-only. */
  origin: string
  dark: boolean
  /** False when this computer has no safe store: the box is off and disabled. */
  canSave: boolean
  strings: CredentialPromptStrings
}

/** How a saved sign-in is guarded when filled; chosen when it is saved. */
export type CredentialPromptRisk = 'normal' | 'high'

export interface CredentialPromptSubmission {
  username: string
  password: string
  save: boolean
  risk: CredentialPromptRisk
}

export interface CredentialPromptBridge {
  ready(listener: (init: CredentialPromptInit) => void): void
  submit(promptId: string, submission: CredentialPromptSubmission): void
  cancel(promptId: string): void
}
