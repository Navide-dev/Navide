import { describe, expect, it } from 'vitest'
import { findResumeHolder, type ResumeCandidate } from '../resumeInPlace'

// G3: the IDA commander's CLI had exited; cli_open_agent(session_id) opened a
// second pane ("-續") instead of bringing the old one back, so its queue, chat
// binding, jobs and 47 children stayed on a dead id.
const ida = (over: Partial<ResumeCandidate> = {}): ResumeCandidate => ({
  id: 'ida-old',
  agentKey: 'claude',
  workspacePath: '/w/ida',
  name: 'IDA指揮',
  sessionId: 'sess-ida',
  realized: true,
  ended: true,
  ...over,
})

const ask = { agentKey: 'claude', workspacePath: '/w/ida', sessionId: 'sess-ida', name: 'IDA指揮-續' }

describe('findResumeHolder', () => {
  it('finds the exited pane that held the session', () => {
    expect(findResumeHolder([ida()], ask)?.id).toBe('ida-old')
  })

  it('finds a restore placeholder holding the session', () => {
    expect(findResumeHolder([ida({ realized: false, ended: false })], ask)?.id).toBe('ida-old')
  })

  it('never takes a pane by name alone: a name is not lineage', () => {
    expect(findResumeHolder([ida({ sessionId: 'sess-before-login' })], { ...ask, name: 'IDA指揮' })).toBeNull()
  })

  it('never takes a pane whose CLI is still running', () => {
    expect(findResumeHolder([ida({ ended: false })], ask)).toBeNull()
  })

  it('stays inside the workspace and the CLI vendor', () => {
    expect(findResumeHolder([ida({ workspacePath: '/w/other' })], ask)).toBeNull()
    expect(findResumeHolder([ida({ agentKey: 'codex' })], ask)).toBeNull()
  })

  it('asks nothing of a spawn that resumes no session', () => {
    expect(findResumeHolder([ida()], { ...ask, sessionId: '' })).toBeNull()
  })
})
