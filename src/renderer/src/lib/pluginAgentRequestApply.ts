// Carrying out an agent's Navide plugin request once the user approved it in
// this window (plan B, B2-c; contract section 6). The approval card (D-c)
// calls applyApprovedRequest after `plugins.agent_request.decide` answered
// `applying`; the window's own install, rollback and remove flows do the work,
// trust dialog included, and the result is reported with
// `plugins.agent_request.finish`. recoverApplyingRequests settles requests a
// restart left `applying`.

import type { ManifestDisclosure } from '../../../shared/pluginDisclosure'

export type PluginRequestKind =
  | 'plugin-install' | 'plugin-update' | 'plugin-rollback' | 'plugin-remove' | 'plugin-enable'
  /** W1 (S2): a local file or folder the Host staged for an agent. */
  | 'plugin-install-file'
  /** plugins_disable with clear_secrets: delete the package's own secrets. */
  | 'plugin-clear-secrets'
  /** plugins_disable of a bundled Navide plugin, approved by the user. */
  | 'plugin-disable'

/** The kinds applyApprovedRequest carries out. A card must not approve any
 *  other kind: approving moves it to `applying`, and nothing here would apply it. */
const APPLIABLE_KINDS: ReadonlySet<string> = new Set<PluginRequestKind>([
  'plugin-install', 'plugin-update', 'plugin-rollback', 'plugin-remove', 'plugin-enable', 'plugin-install-file',
  'plugin-clear-secrets', 'plugin-disable',
])

export function isAppliableKind(kind: string): kind is PluginRequestKind {
  return APPLIABLE_KINDS.has(kind)
}

export interface PluginRequestRecord {
  approval_id: string
  kind: PluginRequestKind
  status: string
  /** Approved by the user's own instruction to an agent, or in a chat: a main
   *  window claims it and carries it out without asking again. */
  auto?: boolean
  target: {
    id: string
    namespace: string
    name: string
    version: string | null
    fromVersion: string | null
    /** plugin-install-file: the Host's staged copy and the digest the card shows. */
    stagingId?: string
    digest?: string | null
    /** plugin-remove: whether the plugin's own data goes too, as the agent asked. */
    deleteData?: boolean
    /** The plugin's display name, when the user's own instruction came with the request. */
    displayName?: string
  }
  /** The disclosure card the request showed (unverified listing data). */
  card?: { manifest?: ManifestDisclosure | null } | null
  /** An `auto` request: approved on a chat card, or in the user's own words. */
  consent?: 'card' | 'instruction'
}

export interface InstalledPackage {
  id: string
  packageVersion?: string
  /** The retained previous version a rollback restores (Extensions' rollback). */
  rollbackToVersion?: string
  /** The Extensions Disabled switch (Marketplace packages). */
  disabled?: boolean
}

/** `disclosure`: what the verified package of an `auto` install discloses. */
export type FinishStatus =
  | { status: 'completed'; error: null; disclosure?: ManifestDisclosure | null }
  | { status: 'failed'; error: string; disclosure?: ManifestDisclosure | null }

export interface PluginRequestApplyDeps {
  /** prepareInstall → trust dialog → commitInstall; resolves once the flow has
   *  settled (committed, cancelled or failed). */
  install(namespace: string, name: string, version: string): Promise<void>
  /** W1 (S2): the staged copy → the local consent dialog → its commit;
   *  resolves once that flow has settled. */
  installStaged(stagingId: string, digest: string | null): Promise<void>
  /** Extensions' rollback: restores the retained previous version. */
  rollback(pluginId: string): Promise<void>
  /** An `auto` request: the card the user approved listed the package's
   *  permissions, so it is prepared and committed with no dialog. */
  installApproved?(
    namespace: string, name: string, version: string, approved: ManifestDisclosure | null, consent: 'card' | 'instruction',
  ): Promise<ManifestDisclosure | null>
  /** The same for an `auto` file request. */
  installStagedApproved?(
    stagingId: string, digest: string | null, approved: ManifestDisclosure | null, consent: 'card' | 'instruction',
  ): Promise<ManifestDisclosure | null>
  /** An `auto` rollback: no confirmation, no consent dialog. */
  rollbackApproved?(pluginId: string, approved: ManifestDisclosure | null, consent: 'card' | 'instruction'): Promise<ManifestDisclosure | null>
  /** The Extensions remove flow (it asks whether to keep native backend data). */
  remove(pluginId: string): Promise<void>
  /** Remove with the data answer already given (an `auto` request): no dialog. */
  removeAnswered?(pluginId: string, deleteData: boolean): Promise<void>
  /** The Extensions Enable switch (the user's own action: plugins.setDisabled(id, false)). */
  enable(pluginId: string): Promise<void>
  /** The Extensions Disable switch (the user's own action: plugins.setDisabled(id, true)). */
  disable(pluginId: string): Promise<void>
  /** Delete the package's own secrets (plugins:clearSecrets); the Host tells the user. */
  clearSecrets(pluginId: string): Promise<void>
  listInstalled(): Promise<InstalledPackage[]>
  /** `plugins.agent_request.finish` with a window confirmation (subject: approval_id). */
  finish(approvalId: string, result: FinishStatus): Promise<void>
}

/** Whether the installed packages show the request carried out. */
export function requestApplied(record: PluginRequestRecord, installed: readonly InstalledPackage[]): boolean {
  // The installed packages cannot show a deletion of secrets; a restart that
  // left one applying reads as interrupted.
  if (record.kind === 'plugin-clear-secrets') return false
  const current = installed.find((pkg) => pkg.id === record.target.id)
  if (record.kind === 'plugin-remove') return current === undefined
  if (record.kind === 'plugin-enable') return current !== undefined && current.disabled === false
  if (record.kind === 'plugin-disable') return current !== undefined && current.disabled === true
  return current !== undefined && current.packageVersion === record.target.version
}

/** A request a restart left `applying`: done if the installed packages show it, else interrupted. */
export function recoveryResult(record: PluginRequestRecord, installed: readonly InstalledPackage[]): FinishStatus {
  return requestApplied(record, installed)
    ? { status: 'completed', error: null }
    : { status: 'failed', error: 'interrupted' }
}

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** A rollback restores the retained previous version only; it runs only when
 *  that is the version the user approved, else the reason it cannot. */
async function rollbackToApproved(
  pluginId: string,
  version: string | null,
  deps: Pick<PluginRequestApplyDeps, 'rollback' | 'listInstalled'>,
  approved?: () => Promise<unknown>,
): Promise<string | null> {
  const retained = (await deps.listInstalled()).find((pkg) => pkg.id === pluginId)?.rollbackToVersion
  if (version === null || retained !== version) {
    return `the version kept for rollback is ${retained ?? 'none'}, not the approved ${version ?? 'none'}`
  }
  try {
    if (approved) await approved()
    else await deps.rollback(pluginId)
  } catch (error) {
    // L4 (review r2): the Host's refusal names a consent the agent cannot
    // give; the agent is told that plainly, never the Host's text.
    if (errorText(error).includes('ROLLBACK_CONSENT_REQUIRED')) return ROLLBACK_CONSENT_REQUIRED_TEXT
    throw error
  }
  return null
}

/** What an agent's rollback request finishes with when going back to a kept
 *  file version still waits for the user's renewed consent. */
export const ROLLBACK_CONSENT_REQUIRED_TEXT =
  'consent-required: going back to a kept file version needs the user\'s renewed consent, with that version\'s disclosure, in the Navide main window'

/** Carry out one approved request in this window and report the result. */
export async function applyApprovedRequest(record: PluginRequestRecord, deps: PluginRequestApplyDeps): Promise<FinishStatus> {
  const { id, namespace, name, version } = record.target
  // What the approved card listed: an `auto` install may do no more than that.
  const approved = record.card?.manifest ?? null
  const consent = record.consent === 'card' ? 'card' : 'instruction'
  let failure: string | null = null
  let disclosure: ManifestDisclosure | null | undefined
  try {
    if (record.kind === 'plugin-remove') {
      const deleteData = record.target.deleteData
      if (record.auto && typeof deleteData === 'boolean' && deps.removeAnswered) await deps.removeAnswered(id, deleteData)
      else await deps.remove(id)
    }
    else if (record.kind === 'plugin-enable') await deps.enable(id)
    else if (record.kind === 'plugin-disable') await deps.disable(id)
    else if (record.kind === 'plugin-clear-secrets') await deps.clearSecrets(id)
    else if (record.kind === 'plugin-rollback') {
      const rollbackApproved = record.auto ? deps.rollbackApproved : undefined
      failure = await rollbackToApproved(id, version, deps, rollbackApproved && (async () => {
        disclosure = await rollbackApproved(id, approved, consent)
      }))
    }
    else if (record.kind === 'plugin-install-file') {
      const stagingId = record.target.stagingId
      if (!stagingId) failure = 'the request names no staged package'
      else if (record.auto && deps.installStagedApproved) {
        disclosure = await deps.installStagedApproved(stagingId, record.target.digest ?? null, approved, consent)
      }
      else await deps.installStaged(stagingId, record.target.digest ?? null)
    }
    else if (version !== null && record.auto && deps.installApproved) {
      disclosure = await deps.installApproved(namespace, name, version, approved, consent)
    }
    else if (version !== null) await deps.install(namespace, name, version)
    else failure = 'the request names no version'
  } catch (error) {
    failure = errorText(error)
    // The card listed less than the package asks for: the chat gets the full list.
    const verified = (error as { verified?: ManifestDisclosure }).verified
    if (failure === 'disclosure-changed' && verified) disclosure = verified
  }
  let result: FinishStatus
  if (failure !== null) {
    result = { status: 'failed', error: failure }
  } else if (record.kind === 'plugin-clear-secrets') {
    // The Host answered the deletion; nothing in the package list shows it.
    result = { status: 'completed', error: null }
  } else {
    const installed = await deps.listInstalled()
    result = requestApplied(record, installed)
      ? { status: 'completed', error: null }
      : { status: 'failed', error: 'not-applied' }
  }
  if (disclosure) result = { ...result, disclosure }
  await deps.finish(record.approval_id, result)
  return result
}

/** Settle every request the backend still holds as `applying` (window start),
 *  except those a still-connected main window is carrying out (`inLiveWindow`). */
export async function recoverApplyingRequests(
  requests: readonly PluginRequestRecord[],
  deps: Pick<PluginRequestApplyDeps, 'listInstalled' | 'finish'>,
  inLiveWindow: ReadonlySet<string> = new Set(),
): Promise<Array<{ approvalId: string } & FinishStatus>> {
  const applying = requests.filter((record) => record.status === 'applying' && !inLiveWindow.has(record.approval_id))
  if (applying.length === 0) return []
  const installed = await deps.listInstalled()
  const settled: Array<{ approvalId: string } & FinishStatus> = []
  for (const record of applying) {
    const result = recoveryResult(record, installed)
    await deps.finish(record.approval_id, result)
    settled.push({ approvalId: record.approval_id, ...result })
  }
  return settled
}

/** Why an `auto` request did not finish, as the notice words it: each error
 *  this path can finish with maps to a reason the user can read, and any
 *  other text (a Host or network message) to the generic one, never shown
 *  as is. Keys are under `plugin-request.auto.reason`. */
export const AUTO_FAILURE_REASONS = [
  'cancelled', 'interrupted', 'consent-required', 'version-gone', 'incomplete', 'download-failed',
  'signature', 'disclosure-changed', 'disclosure-unconfirmed', 'unknown',
] as const
export type AutoFailureReason = (typeof AUTO_FAILURE_REASONS)[number]

/** Every error text this file finishes a request with, by the reason it reads as. */
export const AUTO_FAILURE_ERRORS: Readonly<Record<string, AutoFailureReason>> = {
  'not-applied': 'cancelled',
  interrupted: 'interrupted',
  'the request names no staged package': 'incomplete',
  'the request names no version': 'incomplete',
  'the file is not the one the request showed': 'signature',
  'disclosure-changed': 'disclosure-changed',
  'disclosure-unconfirmed': 'disclosure-unconfirmed',
}

export function autoFailureReason(error: string): AutoFailureReason {
  const known = AUTO_FAILURE_ERRORS[error]
  if (known) return known
  if (error === ROLLBACK_CONSENT_REQUIRED_TEXT) return 'consent-required'
  if (error.startsWith('the version kept for rollback is ')) return 'version-gone'
  if (/download failed|fetch failed|ENOTFOUND|ECONNRESET|ECONNREFUSED|ETIMEDOUT/i.test(error)) return 'download-failed'
  // The package's signature or contents did not verify (pluginVerify, pluginRegistryTrust).
  if (/PluginVerifyError|RegistryTrustError/.test(error)) return 'signature'
  return 'unknown'
}

/** The notice key for a request kind (`plugin-install` → `install`). */
export function autoNoticeKind(kind: PluginRequestKind): string {
  return kind.replace(/^plugin-/, '')
}
