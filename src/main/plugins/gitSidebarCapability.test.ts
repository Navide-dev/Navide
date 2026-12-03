import { describe, expect, it } from 'vitest'
import { gitSidebarContribution, issueLabel, validateGitSidebarRequest } from './gitSidebarCapability'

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
