// The account window's source as one text, for the tests that scan it.
//
// They were written when the whole window was AccountModal.vue. It is now that
// file plus the pages it is split into (components/cloud/account/), and what
// those tests pin down — a key that is asked for, a button that is disabled
// while the link is down, a rule that exists once — is a fact about the window,
// not about which file holds it. The pages come first, in the order the
// sidebar lists them, so "the first mention of X" still lands on the page that
// shows X rather than on the sign-in form at the end of AccountModal.vue.
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))

export const ACCOUNT_WINDOW_FILES = [
  'cloud/account/AccountOverview.vue',
  'cloud/account/AccountComputers.vue',
  'cloud/account/AccountPhones.vue',
  'cloud/account/AccountSecurity.vue',
  'cloud/account/AccountSidebar.vue',
  'cloud/account/RecoveryCodeCard.vue',
  'cloud/account/RemoveComputerDialog.vue',
  'cloud/account/types.ts',
  'cloud/account/paneGroups.ts',
  'cloud/account/format.ts',
  'AccountModal.vue',
]

export function accountFile(name: string): string {
  return readFileSync(resolve(here, '..', name), 'utf8')
}

export const ACCOUNT_WINDOW_SOURCE = ACCOUNT_WINDOW_FILES.map(accountFile).join('\n')
