import { describe, expect, it } from 'vitest'
import { gitSidebarContribution, issueLabel, thirdPartyIssueHandoff, validateGitSidebarRequest } from './gitSidebarCapability'

describe('validateGitSidebarRequest', () => {
  it('accepts the documented shapes and nothing more', () => {
    expect(validateGitSidebarRequest('ui.setGitChangesCount', { count: 0 })).toBe(true)
    expect(validateGitSidebarRequest('ui.setGitChangesCount', { count: -1 })).toBe(false)
    expect(validateGitSidebarRequest('ui.setGitChangesCount', { count: 1, extra: true })).toBe(false)
    expect(validateGitSidebarRequest('ui.executeHostCommand', { command: 'workbench.action.openGitWindow' })).toBe(true)
    expect(validateGitSidebarRequest('ui.executeHostCommand', { command: 'workbench.action.quit' })).toBe(false)
    expect(validateGitSidebarRequest('ui.openWorktree', { path: 'relative' })).toBe(false)
    expect(validateGitSidebarRequest('ui.openGitTarget', { kind: 'diff', path: 'a', name: 'a' })).toBe(false)
    expect(validateGitSidebarRequest('ui.openGitTarget', { kind: 'diff', path: 'a', name: 'a', staged: true })).toBe(true)
    expect(validateGitSidebarRequest('ui.openGitTarget', { kind: 'branchDiff', base: 'main', compare: '' })).toBe(true)
    expect(validateGitSidebarRequest('ui.readGitSidebarState', {})).toBe(true)
    expect(validateGitSidebarRequest('ui.readGitSidebarState', { x: 1 })).toBe(false)
    expect(validateGitSidebarRequest('ui.unknown', {})).toBe(false)
  })
})

describe('gitSidebarContribution', () => {
  it('maps each address onto the existing contribution operation', () => {
    expect(gitSidebarContribution('ui.openGitTarget', { kind: 'diff', path: 'a', name: 'a', staged: false, commit: 'abc' }, '/r'))
      .toEqual({ operation: 'open_diff', payload: { workspace_path: '/r', filepath: 'a', name: 'a', staged: false, commit: 'abc' } })
    expect(gitSidebarContribution('ui.openGitTarget', { kind: 'conflict', path: 'a', name: 'a' }, '/r'))
      .toEqual({ operation: 'open_conflict', payload: { workspace_path: '/r', filepath: 'a', name: 'a' } })
    expect(gitSidebarContribution('ui.readGitSidebarState', {}, null)).toEqual({ operation: 'get_state', payload: {} })
  })
})

describe('issueLabel', () => {
  it('strips control characters and falls back to a bare reference', () => {
    expect(issueLabel({ number: 3, title: 'a\nb' })).toBe('#3 "a b"')
    expect(issueLabel(null)).toBe('an issue')
  })
})

describe('thirdPartyIssueHandoff', () => {
  const state = {
    dispatchTargets: [{ id: 'p1', label: 'Reviewer' }, { id: 'sh', label: 'Shell' }],
    availableAgents: [{ key: 'claude', label: 'Claude' }],
  }
  const terminals = new Set(['sh'])

  it('refuses what the user could not see or should not reach', () => {
    const issue = { number: 1, title: 't' }
    expect(thirdPartyIssueHandoff('aiCli.dispatchIssue', { paneId: 'sh', issue }, state, terminals)).toMatch(/paneId/)
    expect(thirdPartyIssueHandoff('aiCli.dispatchIssue', { paneId: 'p1', issue: { number: '1', title: 't' } }, state, terminals)).toMatch(/number/)
    expect(thirdPartyIssueHandoff('aiCli.dispatchIssue', { paneId: 'p1', issue: { ...issue, body: 'x'.repeat(4001) } }, state, terminals)).toMatch(/body/)
    expect(thirdPartyIssueHandoff('aiCli.dispatchIssue', { paneId: 'p1', issue: { ...issue, url: 'javascript:x' } }, state, terminals)).toMatch(/url/)
    expect(thirdPartyIssueHandoff('aiCli.spawnForIssue', { agentKey: 'claude', mode: 'auto', issue, provider: 'svn' }, state, terminals)).toMatch(/provider/)
    expect(thirdPartyIssueHandoff('aiCli.dispatchIssue', { paneId: 'p1', issue }, undefined, terminals)).toMatch(/state/)
  })

  it('sends only what the summary shows', () => {
    const result = thirdPartyIssueHandoff('aiCli.dispatchIssue', {
      paneId: 'p1', issue: { number: 3, title: 'T', body: 'B'.repeat(700), comments: [], url: '', secretField: 'x' },
    }, state, terminals)
    if (typeof result === 'string') throw new Error(result)
    expect(result.summary).toMatchObject({ issue: '#3 "T"', target: 'Reviewer', commentCount: 0 })
    expect(JSON.stringify(result.payload)).not.toContain('secretField')
  })

  it('shows the user every segment of what is sent', () => {
    const result = thirdPartyIssueHandoff('aiCli.dispatchIssue', {
      paneId: 'p1',
      issue: {
        number: 3, title: 'T', body: `${'x'.repeat(3000)}BODY-END`,
        comments: [{ author: 'eve', body: 'COMMENT-ONE' }, { author: 'mal', body: `${'y'.repeat(900)}COMMENT-TWO` }],
        url: 'https://example.test/3',
      },
    }, state, terminals)
    if (typeof result === 'string') throw new Error(result)
    const issue = result.payload.issue as { title: string; body: string; comments: Array<{ author: string; body: string }>; url: string }
    const shown = result.summary.fullText!
    for (const segment of [issue.title, issue.body, issue.url, ...issue.comments.flatMap((c) => [c.author, c.body])]) {
      expect(shown).toContain(segment)
    }
  })
})
