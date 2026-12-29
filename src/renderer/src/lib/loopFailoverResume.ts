import { DEFAULT_PROFILE_ID, type AccountLabelSource } from './accountLabel'
import type {
  FailoverMode,
  FailoverRestartStrategy,
  FailoverSwitchMode,
} from '../composables/useQuotaFailover'

/** Settings key: a looping pane that runs out of quota resumes its loop right
 *  after the automatic account switch instead of waiting for the reset.
 *  Default off; only meaningful while the failover policy is "auto". */
export const LOOP_FAILOVER_RESUME_SETTING_KEY = 'agentTeam.loopFailoverResume'

/** How long an armed pane may wait for its switch to settle (flag cleared,
 *  CLI back at its prompt) before falling back to the Continue button. A
 *  restarted CLI can sit silent for 20-30s while it reloads its transcript. */
export const LOOP_FAILOVER_RESUME_TIMEOUT_MS = 3 * 60_000

/** Whether a committed failover switch should resume the pane's loop on its
 *  own. Only the switches the automatic policy can make qualify: a hot swap,
 *  or a restart that resumes the same conversation. A partial commit leaves
 *  restart panes unrestarted and a new-conversation switch is not the loop's
 *  conversation, so both keep the existing Continue button. */
export function shouldResumeLoopAfterFailover(input: {
  enabled: boolean
  policyMode: FailoverMode | null | undefined
  loopActive: boolean
  commitState: 'committed' | 'partial'
  switchMode: FailoverSwitchMode
  restartStrategy: FailoverRestartStrategy
}): boolean {
  if (!input.enabled || input.policyMode !== 'auto' || !input.loopActive) return false
  if (input.commitState !== 'committed') return false
  return input.switchMode === 'hot' || (input.switchMode === 'restart' && input.restartStrategy === 'resume')
}

/** One poll of an armed pane: resume once the exhausted account's flag is
 *  gone and the CLI is free at its prompt; give up (fall back to the Continue
 *  button) when that has not happened within the timeout. */
export function loopFailoverResumeStep(input: {
  armedAt: number
  now: number
  limitLit: boolean
  promptFree: boolean
}): 'wait' | 'resume' | 'give-up' {
  if (!input.limitLit && input.promptFree) return 'resume'
  return input.now - input.armedAt >= LOOP_FAILOVER_RESUME_TIMEOUT_MS ? 'give-up' : 'wait'
}

type Translate = (key: string, params?: Record<string, unknown>) => string

/** What a pane the quota interrupted is told once a failover restart brought
 *  it back on the new account. Says where it comes from, and that finished
 *  steps are not to be run again. */
export function failoverContinueText(from: string, to: string, t: Translate): string {
  return `[Navide] ${t('cli-account.continue-failover', { from, to })}`
}

/** The same message after a switch that did not come from the automatic
 *  failover (Settings, a chat button, cli_account_switch): only the account
 *  the pane is on now is known when it restarts. */
export function switchContinueText(to: string, t: Translate): string {
  return `[Navide] ${t('cli-account.continue-switched', { account: to })}`
}

/** Whether a restarted pane gets that message: only one the quota stopped
 *  mid-turn (it sat on the limit menu, or printed the limit sentence) and
 *  whose loop does not resume it already. A pane the user stopped, or one
 *  that was simply idle under an exhausted account, is left at its prompt. */
export function shouldContinueAfterFailoverRestart(input: {
  interruptedByLimit: boolean
  loopResumes: boolean
  restartStrategy: FailoverRestartStrategy
}): boolean {
  return input.interruptedByLimit && !input.loopResumes && input.restartStrategy === 'resume'
}

/** An account's name as it may be typed into a CLI conversation, which goes
 *  into the transcript and to the vendor: the user's alias or the account's
 *  own name, never an email. A name that is an email (an account Navide added
 *  is named after the address it signed in with), or no name at all, becomes
 *  a neutral one: "Default" or "Account <slot prefix>". */
export function promptSafeAccountName(
  source: AccountLabelSource | null | undefined,
  agentKey: string,
  profileId: string | null | undefined,
): string {
  // A transaction names the default slot as null or "__default__".
  const id = profileId || DEFAULT_PROFILE_ID
  const slot = id === DEFAULT_PROFILE_ID ? null : id
  const safe = (name: string | undefined): string | null => {
    const trimmed = (name ?? '').trim()
    return trimmed && !trimmed.includes('@') ? trimmed : null
  }
  return safe(source?.aliasFor?.(agentKey, slot))
    ?? safe(source?.findProfile(slot)?.name)
    ?? (slot === null ? 'Default' : `Account ${id.slice(0, 8)}`)
}
