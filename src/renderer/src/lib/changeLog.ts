// What the page of changes agents made shows (change_log.* messages, backend
// change_log.py).

import { describeSchedule, formatDateTime, type JobSchedule } from './schedulerJobs'
import { formatAgentSettingValue, settingLabel, type AgentSetting } from './settingsAgent'

type Translate = (key: string, args?: Record<string, unknown>) => string

export interface ChangeLogRow {
  id: string
  source: 'gate' | 'setting'
  ts: number
  kind: string
  who: string
  undo: 'yes' | 'no' | 'undone'
  read_outside: boolean
  broke_off?: boolean
  /** There is no getting it back: the words that say so. */
  cannot_undo?: string
  undone_ts?: number | null
  /** "" is the user. */
  undone_by?: string
  // The gate's record, in words.
  what?: string
  name?: string
  was?: string
  now?: string
  // A setting's record, with both values.
  key?: string
  old?: unknown
  new?: unknown
  setting?: AgentSetting | null
}

export type ChangeSide = Record<string, unknown> | null

export interface ChangeDetail {
  before: ChangeSide
  after: ChangeSide
  /** Known to be something new: there was nothing before it. */
  new?: boolean
}

/** What the backend puts where a key was. */
const HIDDEN = '<redacted>'

/** Kept to carry the change out or take it back: nothing to read. */
const BOOKKEEPING = new Set([
  'agentKey', 'approval_id', 'deferred', 'deleted', 'error', 'id', 'kind', 'modified', 'not_kept', 'removed', 'restored', 'revision', 'size',
  'unbound', 'updated_by', 'workspace',
  'account', 'approvedAt', 'archived_at', 'before', 'chat_id', 'commander_id', 'commander_kind', 'commander_ref', 'expectedDigest', 'expectedFolder', 'group_chat_id',
  'heavy', 'hidden_args', 'linkId', 'login_pane_id', 'members', 'note_id', 'order', 'owner', 'pane_id', 'pipeline_id', 'rel_path', 'scope', 'summary_writer', 'thread_id',
  'timeout_s', 'todo_id', 'verbosity', 'why', 'workspace_path', 'context', 'effort', 'icon', 'targets',
])

/** What each other field is called where it is set. */
const LABELS: Record<string, string> = {
  name: 'settings.skills.name', description: 'settings.skills.description', body: 'settings.help.workspace.s5.table.content',
  'allowed-tools': 'settings.skills.allowed-tools', 'disallowed-tools': 'settings.skills.disallowed-tools', 'user-invocable': 'settings.skills.user-invocable',
  'disable-model-invocation': 'settings.skills.model-invocation', model: 'settings.skills.model',
  enabled: 'settings.skills.enabled', loaded: 'settings.skills.enabled', transport: 'settings.mcp.transport',
  command: 'executions.detail.command', args: 'settings.mcp.arguments', env: 'settings.mcp.env', url: 'pane.rich.prompt.destination-url', headers: 'settings.mcp.headers',
  budget_per_hour: 'groupChat.settings.budget', max_rounds: 'groupChat.create.rounds', offline_policy: 'groupChat.settings.offline', schedule: 'executions.detail.schedule',
  until: 'scheduler.editor.until', task: 'scheduler.editor.task', text: 'scheduler.editor.text', pane_name: 'scheduler.editor.target',
  pipeline_name: 'scheduler.editor.pipeline', catch_up: 'scheduler.editor.catch-up', max_runs_per_day: 'scheduler.editor.max-runs', location: 'settings.skills.location',
  content: 'executions.detail.raw', prompt: 'settings.prompts.prompt', resumePrompt: 'settings.prompts.resume',
  maxTurns: 'settings.prompts.max-turns', category: 'settings.prompts.category', isDefault: 'settings.prompts.set-default', prompts: 'settings.sync.scope-prompts',
  mcp: 'settings.sync.scope-mcp', skills: 'settings.sync.scope-skills', memory: 'settings.sync.scope-memory', stage: 'pane.plans.v2.stage', from: 'changeLog.before',
  to: 'changeLog.after', autoCheck: 'updater.auto-check', autoDownload: 'updater.auto-download', autoInstallOnQuit: 'updater.auto-install',
  notifyOnCheckFailure: 'updater.notify-check-failure', retryDownload: 'updater.retry-download', channel: 'updater.channel',
  checkFailureThreshold: 'updater.check-failure-threshold', downloadRetryCount: 'updater.download-retry-count', installTimeoutSeconds: 'updater.install-timeout',
  platform: 'settings.help.crossPlatform.s1.table.platform', title: 'commander.drawer.kind-chat', pane: 'turn-stats.pane', group_chat: 'channels.bindings.group-chat',
}

/** What a value kept as a code is called on screen: the words' key, without the code. */
const VALUES: Record<string, [words: string, codes: string[]]> = {
  catch_up: ['scheduler.editor.catch-up-', ['once', 'skip']], channel: ['updater.channel-', ['stable', 'beta']],
  mode: ['usage.failover-mode-', ['off', 'notify', 'auto']], offline_policy: ['groupChat.offline.', ['free', 'ask']],
  platform: ['channels.platform.', ['telegram', 'discord', 'slack', 'feishu', 'dingtalk', 'matrix', 'mattermost', 'imessage']],
  stage: ['pane.plans.stage-', ['draft', 'in-review', 'approved', 'in-progress', 'done', 'abandoned']], transport: ['settings.mcp.transport-', ['local', 'remote']],
}

/** Kinds that record only what Navide knows the thing by: nothing to open. */
export const NOTHING_TO_READ = new Set(
  ['account.reorder', 'account.sign_in', 'group_chat.members', 'pane.reorder', 'plan.archive', 'plugin_dev.reload', 'share.create', 'share.rekey', 'skill.delivery', 'skill.install', 'tab.reorder'])

function entries(side: ChangeSide): Array<[string, unknown]> {
  return Object.entries(side ?? {}).filter(([key, value]) =>
    !BOOKKEEPING.has(key) && value !== null && value !== '' &&
    // How an import went, and that a key was made anew.
    !(key === 'status' && 'approval_id' in (side ?? {})) && !(key === 'action' && typeof value === 'string') && !(key === 'key' && (value === 'replaced' || value === 'new')))
}

function plain(t: Translate, value: unknown): string {
  if (Array.isArray(value)) return value.map((held) => plain(t, held)).join(', ')
  if (value && typeof value === 'object') return Object.entries(value).map(([key, held]) => `${key}: ${plain(t, held)}`).join('\n')
  return formatAgentSettingValue(t, value)
}

/** `label` is "" for a field there are no words for. */
function fields(t: Translate, side: ChangeSide, within = ''): Array<[id: string, label: string, text: string]> {
  return entries(side).flatMap(([key, value]): Array<[string, string, string]> => {
    const id = within + key
    const held = (value && typeof value === 'object' ? value : null) as Record<string, unknown> | null
    if (held && key === 'schedule') return [[id, t(LABELS.schedule), describeSchedule(value as JobSchedule, t)],
      ...fields(t, { until: held.until_ms ? formatDateTime(Number(held.until_ms)) : null }, `${id}.`)]
    if (held && key === 'files') return Object.entries(held).map(([path, file]) => [`${id}/${path}`, path, String((file as { v?: unknown }).v ?? '')])
    if (held && ['action', 'fields', 'policy', 'target'].includes(key)) return fields(t, held, `${id}.`)
    const code = key === 'transport' ? (value === 'stdio' ? 'local' : 'remote') : String(value)
    // A skill's own fields are the user's words, whatever they are called.
    if (within !== 'fields.' && VALUES[key]?.[1].includes(code)) return [[id, LABELS[key] ? t(LABELS[key]) : '', t(VALUES[key][0] + code)]]
    const label = LABELS[key] ?? LABELS[key.replaceAll('_', '-')]
    // A skill's own file may hold any field: those are the user's words.
    return [[id, label ? t(label) : within === 'fields.' ? key : '', plain(t, key === 'disable-model-invocation' ? !value : value)]]
  })
}

/** One side of a change to read, without what the other side has as well. */
export function sideText(t: Translate, side: ChangeSide, other: ChangeSide): string {
  const theirs = new Map(fields(t, other).map(([id, , text]) => [id, text]))
  const own = fields(t, side).filter(([id, , text]) => text && theirs.get(id) !== text)
  if (own.length === 1) return own[0][2]
  return own.filter(([, label]) => label).map(([, label, text]) => `${label}: ${text}`).join('\n')
}

export function hasHidden(text: string): boolean {
  return text.includes(HIDDEN)
}

export function withDots(text: string): string {
  return text.replaceAll(HIDDEN, '••••')
}

export function rowTitle(t: Translate, row: ChangeLogRow): { what: string; name: string } {
  if (row.source === 'setting') return { what: settingLabel(t, row.setting, row.key ?? ''), name: '' }
  return { what: row.what ?? '', name: withDots(row.name ?? '') }
}

/** What it was and is now, in a few words ("" when there is no short way to say it). */
export function rowValues(t: Translate, row: ChangeLogRow): { was: string; now: string } {
  if (row.source === 'setting') return { was: formatAgentSettingValue(t, row.old), now: formatAgentSettingValue(t, row.new) }
  return { was: withDots(row.was ?? ''), now: withDots(row.now ?? '') }
}
