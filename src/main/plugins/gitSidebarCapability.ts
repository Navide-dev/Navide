// G5 (0.2.53): the public addresses that replace the private `git.contribution`
// and `git.legacyRepoSelection` Host actions of navide.git. Each address maps
// onto exactly one existing contribution operation, so the Host runs the same
// code and checks it always ran; only the address the plugin calls changes.
//
// `firstParty` entries drive the built-in Git sidebar tab itself (its badge,
// its main-window detail fallbacks, its renderer state, a one-time legacy
// migration read) and are refused to any plugin but navide.git.

import { isAbsolute } from 'node:path'

/** Host commands a plugin view may run (the fixed Git sidebar set). */
export const GIT_SIDEBAR_HOST_COMMANDS = [
  'controlPane.selectSidebarTab1',
  'controlPane.selectSidebarTab2',
  'controlPane.selectSidebarTab3',
  'controlPane.selectSidebarTab4',
  'controlPane.selectSidebarTab5',
  'workbench.action.focusSourceControl',
  'workbench.action.openGitWindow',
] as const

export interface GitSidebarMethod {
  namespace: 'ui' | 'aiCli'
  eligibility: 'public' | 'firstParty'
  /** Asks the user before a third-party request runs. */
  thirdPartyConfirm?: boolean
}

export const GIT_SIDEBAR_METHODS: Readonly<Record<string, GitSidebarMethod>> = {
  'ui.openWorkspace': { namespace: 'ui', eligibility: 'public' },
  'ui.openWorktree': { namespace: 'ui', eligibility: 'public' },
  'ui.executeHostCommand': { namespace: 'ui', eligibility: 'public' },
  'ui.openGitAccounts': { namespace: 'ui', eligibility: 'public' },
  'ui.focusPane': { namespace: 'ui', eligibility: 'public' },
  'aiCli.dispatchIssue': { namespace: 'aiCli', eligibility: 'public', thirdPartyConfirm: true },
  'aiCli.spawnForIssue': { namespace: 'aiCli', eligibility: 'public', thirdPartyConfirm: true },
  'ui.readGitSidebarState': { namespace: 'ui', eligibility: 'firstParty' },
  'ui.setGitChangesCount': { namespace: 'ui', eligibility: 'firstParty' },
  'ui.openGitTarget': { namespace: 'ui', eligibility: 'firstParty' },
  'ui.readLegacyGitRepoSelection': { namespace: 'ui', eligibility: 'firstParty' },
}

export const GIT_SIDEBAR_EVENT = 'ui.gitSidebarStateChanged'

const GIT_TARGET_KINDS = ['file', 'diff', 'conflict', 'branchDiff'] as const

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function nonEmpty(value: unknown): value is string {
  return typeof value === 'string' && value.length > 0
}

function only(value: Record<string, unknown>, keys: readonly string[]): boolean {
  return Object.keys(value).every((key) => keys.includes(key))
}

const optString = (value: unknown): boolean => value === undefined || typeof value === 'string'
const optBoolean = (value: unknown): boolean => value === undefined || typeof value === 'boolean'

export function validateGitSidebarRequest(address: string, value: unknown): value is Record<string, unknown> {
  if (!Object.hasOwn(GIT_SIDEBAR_METHODS, address) || !isRecord(value)) return false
  switch (address) {
    case 'ui.openWorkspace':
      return only(value, ['path', 'grant']) && nonEmpty(value.path) && nonEmpty(value.grant)
    case 'ui.openWorktree':
      return only(value, ['path']) && nonEmpty(value.path) && isAbsolute(value.path)
    case 'ui.executeHostCommand':
      return only(value, ['command']) &&
        (GIT_SIDEBAR_HOST_COMMANDS as readonly unknown[]).includes(value.command)
    case 'ui.focusPane':
      return only(value, ['paneId']) && nonEmpty(value.paneId)
    case 'aiCli.dispatchIssue':
      return only(value, ['paneId', 'issue']) && nonEmpty(value.paneId) && isRecord(value.issue)
    case 'aiCli.spawnForIssue':
      return only(value, ['agentKey', 'mode', 'issue', 'provider']) && nonEmpty(value.agentKey) &&
        nonEmpty(value.mode) && isRecord(value.issue) && typeof value.provider === 'string'
    case 'ui.setGitChangesCount':
      return only(value, ['count']) && typeof value.count === 'number' &&
        Number.isInteger(value.count) && value.count >= 0
    case 'ui.openGitTarget': {
      if (!only(value, ['kind', 'repositoryPath', 'path', 'name', 'staged', 'commit', 'base', 'compare'])) return false
      if (!(GIT_TARGET_KINDS as readonly unknown[]).includes(value.kind)) return false
      if (!optString(value.repositoryPath) || !optString(value.commit) || !optBoolean(value.staged)) return false
      if (value.kind === 'branchDiff') return nonEmpty(value.base) && typeof value.compare === 'string'
      if (!nonEmpty(value.path) || !nonEmpty(value.name)) return false
      return value.kind !== 'diff' || typeof value.staged === 'boolean'
    }
    default:
      // ui.openGitAccounts, ui.readGitSidebarState, ui.readLegacyGitRepoSelection
      return Object.keys(value).length === 0
  }
}

/** The contribution operation and payload an address runs. `repositoryRoot`
 *  is the Host-resolved repository for `ui.openGitTarget`. */
export function gitSidebarContribution(
  address: string,
  args: Record<string, unknown>,
  repositoryRoot: string | null,
): { operation: string; payload: Record<string, unknown> } {
  switch (address) {
    case 'ui.openWorkspace': return { operation: 'open_workspace', payload: { path: args.path, grant: args.grant } }
    case 'ui.openWorktree': return { operation: 'open_worktree', payload: { path: args.path } }
    case 'ui.executeHostCommand': return { operation: 'execute_host_command', payload: { command: args.command } }
    case 'ui.openGitAccounts': return { operation: 'open_git_accounts', payload: {} }
    case 'ui.focusPane': return { operation: 'focus_pane', payload: { paneId: args.paneId } }
    case 'aiCli.dispatchIssue': return { operation: 'dispatch_issue', payload: { paneId: args.paneId, issue: args.issue } }
    case 'aiCli.spawnForIssue':
      return {
        operation: 'spawn_for_issue',
        payload: { agentKey: args.agentKey, mode: args.mode, issue: args.issue, provider: args.provider },
      }
    case 'ui.readGitSidebarState': return { operation: 'get_state', payload: {} }
    case 'ui.setGitChangesCount': return { operation: 'changes_count', payload: { count: args.count } }
    case 'ui.openGitTarget': {
      const workspace_path = repositoryRoot
      if (args.kind === 'branchDiff') {
        return { operation: 'open_branch_diff', payload: { workspace_path, base: args.base, compare: args.compare } }
      }
      const operation = args.kind === 'file' ? 'open_file' : args.kind === 'conflict' ? 'open_conflict' : 'open_diff'
      return {
        operation,
        payload: {
          workspace_path,
          filepath: args.path,
          name: args.name,
          ...(operation === 'open_diff' ? { staged: args.staged } : {}),
          ...(operation === 'open_diff' && typeof args.commit === 'string' ? { commit: args.commit } : {}),
        },
      }
    }
  }
  throw new Error('unknown Git sidebar address')
}

/** The issue as the consent dialog names it: `#12 "Title"`, or a bare
 *  reference when the request carries no usable number or title. */
export function issueLabel(issue: unknown): string {
  if (!isRecord(issue)) return 'an issue'
  const number = typeof issue.number === 'number' && Number.isInteger(issue.number) ? `#${issue.number}` : ''
  const title = typeof issue.title === 'string' ? issue.title.replace(/[\u0000-\u001f\u007f]/g, ' ').slice(0, 120) : ''
  return [number, title ? `"${title}"` : ''].filter(Boolean).join(' ') || 'an issue'
}

/** Limits on a third-party issue hand-off. The user sees every character the
 *  agent receives: in the dialog when it is short, otherwise through the
 *  dialog's "view full text" button (see pluginUserConsent.ts). */
export const THIRD_PARTY_ISSUE_LIMITS = {
  title: 200,
  body: 4000,
  comments: 20,
  commentAuthor: 100,
  commentBody: 1000,
  url: 500,
} as const

const ISSUE_MODES = ['guided', 'auto'] as const
const ISSUE_PROVIDERS = ['github', 'gitlab', 'unknown'] as const
// Any C0/C1 control character but tab and newline: an escape sequence would
// reach the pane's terminal.
const CONTROL = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/

function safeText(value: unknown, max: number, allowEmpty = true): value is string {
  return typeof value === 'string' && value.length <= max && (allowEmpty || value.length > 0) && !CONTROL.test(value)
}

export interface IssueHandoffSummary {
  issue: string
  target: string
  mode?: string
  /** Every field the agent's text is built from, in full (dispatch only). */
  fullText?: string
  commentCount?: number
  url?: string
}

/** The whole of a rebuilt dispatch issue as the user reads it: title, body,
 *  every comment and the URL, nothing shortened. */
export function issueFullText(issue: {
  number: number
  title: string
  body: string
  comments: Array<{ author: string; body: string }>
  url: string
}): string {
  const parts = [`#${issue.number} ${issue.title}`]
  if (issue.body) parts.push('', issue.body)
  for (const [index, comment] of issue.comments.entries()) {
    parts.push('', `--- comment ${index + 1} of ${issue.comments.length}: ${comment.author} ---`, comment.body)
  }
  if (issue.url) parts.push('', issue.url)
  return parts.join('\n')
}

/** Validate and rebuild a third-party `aiCli.dispatchIssue` /
 *  `aiCli.spawnForIssue` request against the Host's own sidebar state. The
 *  payload returned carries only the fields the agent's text is built from,
 *  every one of which the summary shows. A string is the refusal. */
export function thirdPartyIssueHandoff(
  address: string,
  args: Record<string, unknown>,
  state: {
    dispatchTargets: Array<{ id: string; label: string }>
    availableAgents: Array<{ key: string; label: string }>
  } | undefined,
  terminalPaneIds: ReadonlySet<string>,
): { payload: Record<string, unknown>; summary: IssueHandoffSummary } | string {
  if (!state) return 'the Git sidebar state is not available'
  const issue = isRecord(args.issue) ? args.issue : null
  if (!issue || typeof issue.number !== 'number' || !Number.isInteger(issue.number) || issue.number <= 0) {
    return 'issue.number must be a positive integer'
  }
  const L = THIRD_PARTY_ISSUE_LIMITS
  if (!safeText(issue.title, L.title, false)) return 'issue.title is missing, too long or has control characters'
  const url = issue.url === undefined ? '' : issue.url
  if (!safeText(url, L.url) || (url !== '' && !/^https:\/\/[^\s]+$/i.test(url))) return 'issue.url must be an https URL'
  const label = `#${issue.number} "${issue.title}"`
  if (address === 'aiCli.dispatchIssue') {
    const target = state.dispatchTargets.find((item) => item.id === args.paneId)
    if (!target || terminalPaneIds.has(String(args.paneId))) return 'paneId is not an agent pane the sidebar offers'
    const body = issue.body === undefined ? '' : issue.body
    if (!safeText(body, L.body)) return 'issue.body is too long or has control characters'
    const rawComments = issue.comments === undefined ? [] : issue.comments
    if (!Array.isArray(rawComments) || rawComments.length > L.comments) return 'issue.comments is not a short list'
    const comments: Array<{ author: string; body: string; created_at: string }> = []
    for (const comment of rawComments) {
      if (!isRecord(comment) || !safeText(comment.author, L.commentAuthor) || !safeText(comment.body, L.commentBody)) {
        return 'an issue comment is too long or has control characters'
      }
      comments.push({ author: comment.author, body: comment.body, created_at: '' })
    }
    return {
      payload: {
        paneId: target.id,
        issue: {
          number: issue.number, title: issue.title, body, comments, url,
          state: '', author: '', labels: [], assignees: [], updated_at: '', created_at: '',
        },
      },
      summary: {
        issue: label,
        target: target.label || target.id,
        fullText: issueFullText({ number: issue.number, title: issue.title, body, comments, url }),
        commentCount: comments.length,
        url,
      },
    }
  }
  const agent = state.availableAgents.find((item) => item.key === args.agentKey)
  if (!agent || agent.key === 'terminal') return 'agentKey is not an agent the sidebar offers'
  if (!(ISSUE_MODES as readonly unknown[]).includes(args.mode)) return "mode must be 'guided' or 'auto'"
  if (!(ISSUE_PROVIDERS as readonly unknown[]).includes(args.provider)) return 'provider is not a known issue provider'
  return {
    payload: {
      agentKey: agent.key,
      mode: args.mode,
      provider: args.provider,
      issue: { number: issue.number, title: issue.title, url, state: '', author: '', labels: [], assignees: [], updated_at: '' },
    },
    summary: { issue: label, target: agent.label || agent.key, mode: String(args.mode), url },
  }
}
