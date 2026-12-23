import type {
  PluginAgentActionAnswer,
  PluginAgentActionKind,
  PluginApprovalRequest,
} from '../../shared/pluginAgentTools'
import type { DisclosureDiff } from '../../shared/pluginDisclosure'
import type { PluginSource } from '../../shared/pluginSource'
import type { DisableSource } from './pluginDisableSource'
import { compareSemver, isValidManifestV2PluginId } from './pluginManifestV2'
import { randomUUID } from 'node:crypto'
import type { AgentInitiatorCaller, AuthenticatedInitiator } from './pluginCapabilityBroker'
import { answerPluginAdminAction, isPluginAdminAction, type PluginAdminActionDeps } from './pluginAgentAdminAction'

/** Who asked, as the backend resolved it from the MCP credential. */
export type PluginAgentRequester = PluginApprovalRequest['requester']

/** What the user is told after an agent disabled, enabled or updated a package. */
export interface PluginAgentActionNotice {
  /** A setting or a plan pin is reported by the change gate's own summary, never here. */
  action: Exclude<PluginAgentActionKind, 'setting' | 'planPin' | 'settingInfo'>
  pluginId: string
  pluginVersion: string
  /** `update` only: the version it was updated from, which the downgrade restores. */
  fromVersion?: string
  requester: PluginAgentRequester
}

/** O1: what the Host knows about an update it prepared for an agent, before
 *  anything is written. */
export interface PluginAgentUpdateCheck {
  installedSource: PluginSource | undefined
  installedHasViews: boolean | undefined
  /** A version is already staged for the next restart. */
  candidatePending: boolean
  prepared: {
    source?: PluginSource
    hasViews?: boolean
    requiresPublisherTrust?: boolean
    replacesLocal?: unknown
    disclosureDiff?: DisclosureDiff | null
  }
}

/** O1 (user 2026-10-20 01:40): why an agent's update needs the user's
 *  approval, or null when the new version discloses exactly what the
 *  installed one does: no permission, backend, agent tool or network item
 *  added or removed, the same risk level, the same source and publisher
 *  trust, the same views. Anything it cannot compare needs approval. */
export function agentUpdateNeedsApproval(check: PluginAgentUpdateCheck): string | null {
  const { prepared } = check
  const diff = prepared.disclosureDiff
  if (!diff) return 'the disclosures could not be compared'
  if (diff.added.length > 0 || diff.removed.length > 0 || diff.to.risk !== diff.from.risk || diff.widened) {
    return 'the new version discloses something different'
  }
  if (!check.installedSource || prepared.source !== check.installedSource) return 'the source changes'
  if (check.installedHasViews === undefined || prepared.hasViews !== check.installedHasViews) {
    return 'the views change, or could not be compared'
  }
  if (prepared.requiresPublisherTrust !== false) return 'the publisher is not trusted yet'
  if (prepared.replacesLocal !== undefined) return 'it would replace a local file install'
  if (check.candidatePending) return 'another version is already waiting for a restart'
  return null
}

export interface PluginAgentActionDeps {
  /** The bundled Navide plugins (Plans, Git, Mini-IDE) and the reserved namespace. */
  isBuiltin(pluginId: string): boolean
  /** Installed version of a Marketplace (official-registry) package, else null. */
  installedVersion(pluginId: string): string | null
  /** The Extensions Disabled switch for an installed Marketplace package;
   *  `changed` is false when the package was already in that state. `source`
   *  is recorded with a disable that changed something. */
  setDisabled(pluginId: string, disabled: boolean, source?: DisableSource): Promise<{ changed: boolean }>
  notify(notice: PluginAgentActionNotice): void
  /** Whether the package is disabled now, and who disabled it (B2-c option B). */
  isDisabled(pluginId: string): boolean
  disableSource(pluginId: string): DisableSource
  now(): number
  /** O1: verify and hold a Registry version for an agent's update; nothing
   *  is written. Throws while the user is installing the same id. */
  prepareUpdate?(pluginId: string, version: string): Promise<PluginAgentUpdateCheck>
  /** O1: commit the held version through the window's own commit. */
  /** Stage the update and (user decision A, 2026-10-21) switch to it at
   *  once; `requester` is the agent the switch record names. */
  commitUpdate?(pluginId: string, requester?: PluginAgentRequester): Promise<void | { switched?: true; switchError?: string }>
  /** O1: drop the held version. */
  discardUpdate?(pluginId: string): void
  /** plugins_settings_set: the package's current value of a declared
   *  setting (its default when never written), or undefined when the
   *  package declares no such setting. */
  readSetting?(pluginId: string, key: string): Promise<boolean | string | number | undefined>
  /** plugins_settings_set: the same write as the user's settings form;
   *  false for a value the declaration does not allow. */
  writeSetting?(pluginId: string, key: string, value: unknown, requester: PluginAgentRequester): Promise<boolean>
  /** plugins_settings_set's confirmation card: the package's display name
   *  and the declared setting's title and type, or null when it declares no
   *  such setting. Never the value. */
  describeSetting?(pluginId: string, key: string): {
    pluginName: string
    settingTitle: string
    type: 'boolean' | 'string' | 'number' | 'enum'
    /** Who published the package, and whether another installed package
     *  goes by the same display name. */
    publisher: string
    nameShared: boolean
  } | null
  /** plan_set_pinned: pin or unpin one plan of a workspace in the Plans
   *  storage; null while that storage is unavailable. */
  setPlanPinned?(workspacePath: string, relPath: string, pinned: boolean): Promise<{ before: string[]; after: string[] } | null>
  /** The plugins admin actions (pluginAgentAdminAction.ts). */
  admin?: PluginAdminActionDeps
}

const REQUESTER_KEYS = ['paneId', 'paneName', 'workspace', 'callerKind']

/** The agent a write on a requester's behalf is attributed to: the pane the
 *  core MCP server resolved from its credential, or an outside client. */
export function agentInitiatorFor(requester: PluginAgentRequester): AuthenticatedInitiator {
  const pane = requester.callerKind === 'pane' && requester.paneId
  const caller: AgentInitiatorCaller = pane
    ? { kind: 'pane', paneId: requester.paneId, workspace: requester.workspace || null, verifiedTo: 'pane' }
    : { kind: requester.callerKind === 'host' ? 'host' : 'external', paneId: null, workspace: null, verifiedTo: 'caller-kind' }
  return Object.freeze({
    kind: 'agent',
    source: 'mcp',
    id: randomUUID(),
    caller,
    ...(pane && requester.paneName ? { pane: requester.paneName } : {}),
  })
}

function nullableString(value: unknown): value is string | null {
  return value === null || typeof value === 'string'
}

export function parseRequester(value: unknown): PluginAgentRequester | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  // S8-M1: `tainted` is optional and only ever true (a pane that read third-party content).
  const keys = Object.keys(record).filter((key) => key !== 'tainted')
  if (keys.length !== REQUESTER_KEYS.length || !REQUESTER_KEYS.every((key) => keys.includes(key))) return null
  const { paneId, paneName, workspace, callerKind, tainted } = record
  if (callerKind !== 'pane' && callerKind !== 'external' && callerKind !== 'host') return null
  if (!nullableString(paneId) || !nullableString(paneName) || !nullableString(workspace)) return null
  if ('tainted' in record && tainted !== true) return null
  return tainted === true ? { paneId, paneName, workspace, callerKind, tainted } : { paneId, paneName, workspace, callerKind }
}

/** `plugins.agent_action.request` (contract 4.3.1): exact keys, or null.
 *  An `update` (O1) carries one more key, `version`; a `setting` two, `key`
 *  and `value`; a `planPin` three, `workspace_path`, `rel_path` and `pinned`,
 *  and names navide.plans. */
export function parsePluginAgentActionRequest(
  value: unknown,
): {
  action: PluginAgentActionKind
  pluginId: string
  requester: PluginAgentRequester
  version?: string
  key?: string
  value?: boolean | string | number
  workspacePath?: string
  relPath?: string
  pinned?: boolean
} | null {
  if (typeof value !== 'object' || value === null || Array.isArray(value)) return null
  const record = value as Record<string, unknown>
  const keys = Object.keys(record)
  // An agent's clear_secrets never reaches the Host as an action: the backend
  // files a plugin-clear-secrets request for the user's decision instead.
  const extra = record.action === 'update'
    ? ['version']
    : record.action === 'setting'
      ? ['key', 'value']
      : record.action === 'settingInfo'
        ? ['key']
        : record.action === 'planPin' ? ['workspace_path', 'rel_path', 'pinned'] : []
  const expected = ['request_id', 'action', 'plugin_id', 'requester', ...extra]
  if (keys.length !== expected.length || !expected.every((key) => keys.includes(key))) {
    return null
  }
  const { action, plugin_id: pluginId, version, key, value: settingValue } = record
  if (
    action !== 'disable' && action !== 'enable' && action !== 'update' && action !== 'setting'
    && action !== 'planPin' && action !== 'settingInfo'
  ) return null
  if (typeof pluginId !== 'string' || !isValidManifestV2PluginId(pluginId)) return null
  if (action === 'update' && (typeof version !== 'string' || compareSemver(version, version) === null)) return null
  if ((action === 'setting' || action === 'settingInfo') && (typeof key !== 'string' || !key)) return null
  if (action === 'setting') {
    if (typeof settingValue !== 'boolean' && typeof settingValue !== 'string' && typeof settingValue !== 'number') return null
  }
  if (action === 'planPin') {
    const { workspace_path: workspacePath, rel_path: relPath, pinned } = record
    if (pluginId !== 'navide.plans') return null
    if (typeof workspacePath !== 'string' || !workspacePath || typeof relPath !== 'string' || !relPath) return null
    if (typeof pinned !== 'boolean') return null
  }
  const requester = parseRequester(record.requester)
  if (!requester) return null
  if (action === 'planPin') {
    return {
      action, pluginId, requester,
      workspacePath: record.workspace_path as string, relPath: record.rel_path as string, pinned: record.pinned as boolean,
    }
  }
  if (action === 'setting') {
    return { action, pluginId, requester, key: key as string, value: settingValue as boolean | string | number }
  }
  if (action === 'settingInfo') return { action, pluginId, requester, key: key as string }
  return action === 'update' ? { action, pluginId, requester, version: version as string } : { action, pluginId, requester }
}

/** O1: an agent's update, carried out only when nothing it discloses changes;
 *  any other answer sends the agent back to the user's approval. */
async function answerAgentUpdate(
  pluginId: string,
  version: string,
  from: string,
  requester: PluginAgentRequester,
  deps: PluginAgentActionDeps,
): Promise<PluginAgentActionAnswer> {
  const approval = (error: string): PluginAgentActionAnswer =>
    ({ ok: false, error, error_code: 'APPROVAL_REQUIRED', pluginId, pluginVersion: from })
  const order = compareSemver(version, from)
  if (order === null || order <= 0) return approval(`${version} is not newer than the installed ${from}`)
  if (!deps.prepareUpdate || !deps.commitUpdate || !deps.discardUpdate) return approval('Navide cannot compare updates now')
  let check: PluginAgentUpdateCheck
  try {
    check = await deps.prepareUpdate(pluginId, version)
  } catch {
    return approval('Navide could not compare this update')
  }
  const reason = agentUpdateNeedsApproval(check)
  if (reason !== null) {
    deps.discardUpdate(pluginId)
    return approval(reason)
  }
  let committed: void | { switched?: true; switchError?: string }
  try {
    committed = await deps.commitUpdate(pluginId, requester)
  } catch (error) {
    deps.discardUpdate(pluginId)
    return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
  }
  // Review M2: staged, but the switch failed and `from` runs again. Said as it
  // is; the main window shows only its "switch failed" row (with Apply now),
  // never an "updated" one.
  if (committed && committed.switchError !== undefined) {
    return { ok: true, updated: true, switched: false, switchError: committed.switchError, pluginId, fromVersion: from, pluginVersion: version }
  }
  // Review r2: a switched update is recorded by the switch row itself (it names
  // the agent and offers Back), so the window shows one row, not two.
  if (!committed || committed.switched !== true) {
    deps.notify({ action: 'update', pluginId, pluginVersion: version, fromVersion: from, requester })
  }
  return { ok: true, updated: true, pluginId, fromVersion: from, pluginVersion: version }
}

/** plugins_settings_set: one declared setting, written the way the user's
 *  settings form writes it. */
async function answerAgentSetting(
  pluginId: string,
  key: string,
  value: unknown,
  requester: PluginAgentRequester,
  deps: PluginAgentActionDeps,
): Promise<PluginAgentActionAnswer> {
  if (!deps.readSetting || !deps.writeSetting) {
    return { ok: false, error: 'Navide cannot change plugin settings now', error_code: 'ACTION_FAILED' }
  }
  const before = await deps.readSetting(pluginId, key)
  if (before === undefined) {
    return { ok: false, error: `${pluginId} has no setting ${key}`, error_code: 'NOT_INSTALLED' }
  }
  let written: boolean
  try {
    written = await deps.writeSetting(pluginId, key, value, requester)
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
  }
  if (!written) return { ok: false, error: `${key} does not take that value`, error_code: 'BAD_REQUEST' }
  return { ok: true, setting: true, pluginId, key, before, value: value as boolean | string | number }
}

/** plugins_settings_set's card: names and type of one declared setting,
 *  never its value. */
function answerAgentSettingInfo(pluginId: string, key: string, deps: PluginAgentActionDeps): PluginAgentActionAnswer {
  const info = deps.describeSetting?.(pluginId, key) ?? null
  if (!info) return { ok: false, error: `${pluginId} has no setting ${key}`, error_code: 'NOT_INSTALLED' }
  return {
    ok: true, settingInfo: true, pluginName: info.pluginName, settingTitle: info.settingTitle, type: info.type,
    publisher: info.publisher, nameShared: info.nameShared,
  }
}

/** plan_set_pinned: one plan's pin in a workspace's Plans list, the same
 *  write as the list's own star. */
async function answerAgentPlanPin(
  workspacePath: string,
  relPath: string,
  pinned: boolean,
  deps: PluginAgentActionDeps,
): Promise<PluginAgentActionAnswer> {
  const unavailable: PluginAgentActionAnswer = { ok: false, error: 'Plans storage is unavailable', error_code: 'ACTION_FAILED' }
  if (!deps.setPlanPinned) return unavailable
  let result: { before: string[]; after: string[] } | null
  try {
    result = await deps.setPlanPinned(workspacePath, relPath, pinned)
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
  }
  if (!result) return unavailable
  return { ok: true, planPin: true, relPath, pinned, before: result.before, after: result.after }
}

/**
 * Carry out an agent's plugins_disable / plugins_enable (plan B, B2-c, DB6):
 * only for an installed Marketplace package, never a bundled Navide plugin,
 * through the same switch the user's Extensions page uses, then tell the user
 * who did it. Enabling keeps the consent the user already gave.
 */
export async function answerPluginAgentAction(
  value: unknown,
  deps: PluginAgentActionDeps,
): Promise<PluginAgentActionAnswer> {
  if (isPluginAdminAction(value)) return answerPluginAdminAction(value, deps.admin)
  const request = parsePluginAgentActionRequest(value)
  if (!request) return { ok: false, error: 'plugin agent action is malformed', error_code: 'BAD_REQUEST' }
  const { action, pluginId, requester } = request
  // A setting is the user's settings form, for any installed package that
  // declares it, bundled ones included; the backend's change gate decided.
  if (action === 'setting') return answerAgentSetting(pluginId, request.key ?? '', request.value, requester, deps)
  // The names the confirmation card shows, read before the gate asks.
  if (action === 'settingInfo') return answerAgentSettingInfo(pluginId, request.key ?? '', deps)
  // A pin is the Plans list's own star, for the bundled Plans plugin; the
  // backend's change gate decided.
  if (action === 'planPin') {
    return answerAgentPlanPin(request.workspacePath ?? '', request.relPath ?? '', request.pinned === true, deps)
  }
  if (deps.isBuiltin(pluginId)) {
    return {
      ok: false,
      error: 'the bundled Navide plugins are disabled and enabled by the user in Extensions',
      error_code: 'BUILTIN_PLUGIN',
    }
  }
  const version = deps.installedVersion(pluginId)
  if (version === null) {
    return { ok: false, error: `${pluginId} is not an installed Marketplace package`, error_code: 'NOT_INSTALLED' }
  }
  if (action === 'update') return answerAgentUpdate(pluginId, request.version ?? '', version, requester, deps)
  const disabled = action === 'disable'
  // Option B: an agent re-enables only what an agent disabled. A package the
  // user disabled (or with no recorded source) needs the user's approval.
  if (!disabled && deps.isDisabled(pluginId)) {
    const source = deps.disableSource(pluginId)
    if (source.by !== 'agent') {
      return {
        ok: false,
        error: `the user disabled ${pluginId}; enabling it needs the user's approval in Navide`,
        error_code: 'APPROVAL_REQUIRED',
        pluginId,
        pluginVersion: version,
        disabled: source,
      }
    }
  }
  const agentSource: DisableSource = {
    by: 'agent',
    at: deps.now(),
    agent: { callerKind: requester.callerKind, paneId: requester.paneId, paneName: requester.paneName },
  }
  let changed: boolean
  try {
    ({ changed } = await deps.setDisabled(pluginId, disabled, disabled ? agentSource : undefined))
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
  }
  // Nothing changed (already in that state): no notice, so no undo that
  // would flip the user's own choice.
  if (changed) deps.notify({ action, pluginId, pluginVersion: version, requester })
  return { ok: true, pluginId, pluginVersion: version, disabled, changed }
}
