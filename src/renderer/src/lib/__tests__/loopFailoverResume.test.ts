import { describe, it, expect } from 'vitest'
import {
  failoverContinueText,
  LOOP_FAILOVER_RESUME_TIMEOUT_MS,
  loopFailoverResumeStep,
  promptSafeAccountName,
  shouldContinueAfterFailoverRestart,
  shouldResumeLoopAfterFailover,
  switchContinueText,
} from '../loopFailoverResume'
import zhTW from '../../i18n/locales/zh-TW.json'

type Input = Parameters<typeof shouldResumeLoopAfterFailover>[0]

const base: Input = {
  enabled: true,
  policyMode: 'auto',
  loopActive: true,
  commitState: 'committed',
  switchMode: 'hot',
  restartStrategy: 'none',
}

describe('lib/loopFailoverResume shouldResumeLoopAfterFailover', () => {
  it('resumes a looping pane after an automatic hot switch when opted in', () => {
    expect(shouldResumeLoopAfterFailover(base)).toBe(true)
  })

  it('resumes after a restart that resumes the same conversation', () => {
    expect(shouldResumeLoopAfterFailover({ ...base, switchMode: 'restart', restartStrategy: 'resume' })).toBe(true)
  })

  it('keeps the Continue button when the setting is off (default)', () => {
    expect(shouldResumeLoopAfterFailover({ ...base, enabled: false })).toBe(false)
  })

  it('requires the auto policy', () => {
    expect(shouldResumeLoopAfterFailover({ ...base, policyMode: 'notify' })).toBe(false)
    expect(shouldResumeLoopAfterFailover({ ...base, policyMode: 'off' })).toBe(false)
    expect(shouldResumeLoopAfterFailover({ ...base, policyMode: null })).toBe(false)
  })

  it('does nothing for a pane that is not looping', () => {
    expect(shouldResumeLoopAfterFailover({ ...base, loopActive: false })).toBe(false)
  })

  it('does not resume on a partial commit', () => {
    expect(shouldResumeLoopAfterFailover({ ...base, commitState: 'partial' })).toBe(false)
  })

  it('does not resume into a new conversation or a manual switch', () => {
    expect(shouldResumeLoopAfterFailover({ ...base, switchMode: 'restart', restartStrategy: 'new-conversation' })).toBe(false)
    expect(shouldResumeLoopAfterFailover({ ...base, switchMode: 'manual', restartStrategy: 'resume' })).toBe(false)
  })
})

describe('lib/loopFailoverResume loopFailoverResumeStep', () => {
  const armedAt = 1_000_000

  it('resumes once the flag is cleared and the prompt is free', () => {
    expect(loopFailoverResumeStep({ armedAt, now: armedAt + 5000, limitLit: false, promptFree: true })).toBe('resume')
  })

  it('waits while the exhausted flag is still lit', () => {
    expect(loopFailoverResumeStep({ armedAt, now: armedAt + 5000, limitLit: true, promptFree: true })).toBe('wait')
  })

  it('waits while the CLI is not free at its prompt', () => {
    expect(loopFailoverResumeStep({ armedAt, now: armedAt + 5000, limitLit: false, promptFree: false })).toBe('wait')
  })

  it('gives up (falls back to Continue) after the timeout', () => {
    expect(loopFailoverResumeStep({
      armedAt, now: armedAt + LOOP_FAILOVER_RESUME_TIMEOUT_MS, limitLit: true, promptFree: true,
    })).toBe('give-up')
  })
})

/** The real sentences, filled in. */
const t = (key: string, params: Record<string, unknown> = {}): string =>
  (zhTW['cli-account'] as Record<string, string>)[key.replace('cli-account.', '')].replace(/\{(\w+)\}/g, (_all, name: string) => String(params[name]))

describe('continuing a pane the quota interrupted, after a failover restart', () => {
  it('names where the message comes from and both accounts', () => {
    const text = failoverContinueText('Account 12', 'Account 10', t)
    expect(text.startsWith('[Navide]')).toBe(true)
    expect(text).toContain('Account 12')
    expect(text).toContain('Account 10')
    expect(text).toContain('已完成的步驟不要重做')
  })

  it('after a switch that was not the failover, names the account the pane is on now', () => {
    const text = switchContinueText('Account 10', t)
    expect(text.startsWith('[Navide]')).toBe(true)
    expect(text).toContain('Account 10')
    expect(text).toContain('已完成的步驟不要重做')
  })

  it('continues only a pane the limit stopped, on its resumed conversation', () => {
    const base = { interruptedByLimit: true, loopResumes: false, restartStrategy: 'resume' as const }
    expect(shouldContinueAfterFailoverRestart(base)).toBe(true)
    // Stopped by the user, or idle when the account ran out: left alone.
    expect(shouldContinueAfterFailoverRestart({ ...base, interruptedByLimit: false })).toBe(false)
    // Its loop resumes it already: no second message.
    expect(shouldContinueAfterFailoverRestart({ ...base, loopResumes: true })).toBe(false)
    // A fresh conversation is not the interrupted task.
    expect(shouldContinueAfterFailoverRestart({ ...base, restartStrategy: 'new-conversation' })).toBe(false)
  })
})

describe('account names typed into a conversation', () => {
  const source = (profiles: Record<string, string>, aliases: Record<string, string> = {}) => ({
    identityFor: () => ({ email: 'someone@example.com' }),
    findProfile: (id: string | null | undefined) => (id && profiles[id] ? { name: profiles[id] } : undefined),
    aliasFor: (_agent: string, id: string | null) => aliases[id ?? '__default__'],
  })

  it('uses the alias, then the account name, and never the email', () => {
    expect(promptSafeAccountName(source({ a10: 'Account 10' }, { a10: 'Work' }), 'claude', 'a10')).toBe('Work')
    expect(promptSafeAccountName(source({ a10: 'Account 10' }), 'claude', 'a10')).toBe('Account 10')
  })

  it('falls back to a neutral name when the only name is an email', () => {
    const named = source({ f166ae8f: 'someone@example.com' }, { f166ae8f: 'other@example.com' })
    expect(promptSafeAccountName(named, 'claude', 'f166ae8f')).toBe('Account f166ae8f')
    expect(promptSafeAccountName(named, 'claude', '__default__')).toBe('Default')
    expect(promptSafeAccountName(named, 'claude', null)).toBe('Default')
    const text = failoverContinueText(
      promptSafeAccountName(named, 'claude', 'f166ae8f'), promptSafeAccountName(named, 'claude', '__default__'), t)
    expect(text).not.toContain('@')
  })
})
