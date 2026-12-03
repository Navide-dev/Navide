import { join } from 'node:path'
import { OwnerOnlyJsonPersistence } from './ownerOnlyJsonPersistence'

/**
 * Durable user decisions about third-party native backends:
 * - the global "allow third-party native backends" switch: on for a profile
 *   that has no decision file yet; once the file exists, its `enabled` is the
 *   answer, so an earlier version's "off" stays off;
 * - per plugin: the consented (binary digest, permission set) pair, a
 *   user "disabled" switch, and the workspaces where file changes are allowed.
 *
 * A consent is valid only for the exact binary and permission set it was
 * given for, so a new version that changes either needs a new consent.
 * Anything unreadable reads as "nothing allowed".
 *
 * It also keeps the two agent-tool switches (plan B, DB8 and DB4), both off
 * by default: "let agents call tools from third-party Navide plugins", and
 * "external MCP clients may call them too". They are written only once the
 * user changes one, so a profile that never did keeps its file as on main.
 */

export interface NativeBackendConsent {
  binarySha256: string
  permissionsKey: string
  packageVersion: string
  grantedAt: string
  /** Set when the consent was not the user's own answer but the 0.2.32
   * migration of a package installed before 0.2.31 (see
   * migratePreInstallConsent). A later consent of the user drops it. */
  grantedBy?: typeof PRE_INSTALL_CONSENT
  /** G8 (0.2.53): this consent was given where Navide disclosed that the
   *  native backend can operate signed-in web pages (the `web` Bridge port):
   *  the 0.2.53 consent dialog or install card. An older consent lacks it, so
   *  the port waits for its own answer (`webPort`). */
  backendWeb?: true
}

/** 0.2.32: the user answered the first-start dialog with "not now" (or
 * closed it) for this exact content and permission set: later starts of the
 * same content are not asked again and stay off. New content asks again. */
export interface NativeBackendDecline {
  binarySha256: string
  permissionsKey: string
  packageVersion: string
  declinedAt: string
}

/** How a consent given by the pre-0.2.31 install migration is marked. */
export const PRE_INSTALL_CONSENT = 'pre-0.2.31-install'

/** DB3: workspaces where the user allowed agent write-risk tools of one
 * package version under one consent. A new version or consent drops it. */
export interface AgentToolWriteGrant {
  packageVersion: string
  consentGrantedAt: string
  workspaces: string[]
}

export interface NativeBackendPluginRecord {
  consent?: NativeBackendConsent
  /** A consent was taken away (revoked, or forgotten to fail closed): the
   * next start asks again instead of counting the install as consent.
   * Cleared by the next consent; uninstalling drops it with the record. */
  consentRevoked?: true
  /** 0.2.31: the user confirmed the install dialog of this version, which
   * discloses its native backend, so its first start counts as consent. A
   * package installed earlier, or of another version, is asked instead. */
  installConsent?: { packageVersion: string; grantedBy?: typeof PRE_INSTALL_CONSENT; backendWeb?: true }
  /** 0.2.32: the user declined this content; cleared by the next consent or
   * install dialog. */
  consentDeclined?: NativeBackendDecline
  disabled?: boolean
  /** Canonical workspace paths where workspace writes are allowed. */
  workspaceWrite?: string[]
  /** When the user first allowed a version of the package that declares
   * agent tools (ISO 8601, unique across packages): the DB1 name-collision
   * order for a name without its own time below. Cleared when a version
   * declares no tools, and on uninstall. */
  agentToolsSince?: string
  /** Per tool name, when the user first allowed a version declaring it (ISO
   * 8601, unique across packages): a name added by an update ranks from that
   * update's consent, so it cannot take over a name another package already
   * holds. Names the package no longer declares are dropped. */
  agentToolNamesSince?: Record<string, string>
  /** DB3 agent write-tool confirmations; separate from `workspaceWrite`. */
  agentToolWrite?: AgentToolWriteGrant
  /** G8 (0.2.53): the user's own answer about the `web` Bridge port, asked
   *  apart from the backend consent and changeable in Settings. It outranks
   *  `consent.backendWeb`; refusing it never stops the backend. */
  webPort?: { allowed: boolean; at: string }
}

export interface AgentToolSwitches {
  /** DB8: agents may call consented third-party agent tools. */
  enabled: boolean
  /** DB4: external MCP clients (and the Host credential) may call them too. */
  externalCallers: boolean
  /** Agents may call the tools of Navide's own first-party plugins. On by
   * default: absent or anything but false reads as on. */
  firstParty?: boolean
  /** C3: the user set `enabled` in Settings at least once. A consent card
   * turns the switch on only while this is absent, so a choice the user made
   * is never overridden by allowing one more package. */
  enabledSetByUser?: boolean
}

export interface NativeBackendState {
  schemaVersion: 1
  enabled: boolean
  plugins: Record<string, NativeBackendPluginRecord>
  agentTools?: AgentToolSwitches
  /** 0.2.32: when migratePreInstallConsent ran (ISO 8601). Absent = it has
   * not run on this profile yet. */
  preInstallConsentMigratedAt?: string
}

const FILE_NAME = 'native-backends.json'
const MAX_BYTES = 256 * 1024

function emptyState(enabled = false): NativeBackendState {
  return { schemaVersion: 1, enabled, plugins: {} }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function parseConsent(value: unknown): NativeBackendConsent | undefined {
  if (!isRecord(value)) return undefined
  const { binarySha256, permissionsKey, packageVersion, grantedAt } = value
  if (
    typeof binarySha256 !== 'string' || !/^[0-9a-f]{64}$/.test(binarySha256) ||
    typeof permissionsKey !== 'string' ||
    typeof packageVersion !== 'string' ||
    typeof grantedAt !== 'string'
  ) return undefined
  return {
    binarySha256, permissionsKey, packageVersion, grantedAt,
    ...(value.grantedBy === PRE_INSTALL_CONSENT ? { grantedBy: PRE_INSTALL_CONSENT } : {}),
    ...(value.backendWeb === true ? { backendWeb: true as const } : {}),
  }
}

function parseDecline(value: unknown): NativeBackendDecline | undefined {
  if (!isRecord(value)) return undefined
  const { binarySha256, permissionsKey, packageVersion, declinedAt } = value
  if (
    typeof binarySha256 !== 'string' || !/^[0-9a-f]{64}$/.test(binarySha256) ||
    typeof permissionsKey !== 'string' ||
    typeof packageVersion !== 'string' ||
    typeof declinedAt !== 'string'
  ) return undefined
  return { binarySha256, permissionsKey, packageVersion, declinedAt }
}

function parseAgentToolWrite(value: unknown): AgentToolWriteGrant | undefined {
  if (!isRecord(value)) return undefined
  const { packageVersion, consentGrantedAt, workspaces } = value
  if (typeof packageVersion !== 'string' || typeof consentGrantedAt !== 'string' || !Array.isArray(workspaces)) return undefined
  const paths = [...new Set(workspaces.filter((path): path is string => typeof path === 'string'))].sort()
  return paths.length > 0 ? { packageVersion, consentGrantedAt, workspaces: paths } : undefined
}

function parseState(value: unknown): NativeBackendState {
  if (!isRecord(value) || value.schemaVersion !== 1 || !isRecord(value.plugins)) return emptyState()
  const plugins: Record<string, NativeBackendPluginRecord> = {}
  for (const [pluginId, raw] of Object.entries(value.plugins)) {
    if (!isRecord(raw)) continue
    const record: NativeBackendPluginRecord = {}
    const consent = parseConsent(raw.consent)
    if (consent) record.consent = consent
    if (raw.consentRevoked === true) record.consentRevoked = true
    if (isRecord(raw.installConsent) && typeof raw.installConsent.packageVersion === 'string') {
      record.installConsent = {
        packageVersion: raw.installConsent.packageVersion,
        ...(raw.installConsent.grantedBy === PRE_INSTALL_CONSENT ? { grantedBy: PRE_INSTALL_CONSENT } : {}),
        ...(raw.installConsent.backendWeb === true ? { backendWeb: true as const } : {}),
      }
    }
    const declined = parseDecline(raw.consentDeclined)
    if (declined) record.consentDeclined = declined
    if (raw.disabled === true) record.disabled = true
    if (Array.isArray(raw.workspaceWrite)) {
      const paths = raw.workspaceWrite.filter((path): path is string => typeof path === 'string')
      if (paths.length > 0) record.workspaceWrite = [...new Set(paths)]
    }
    const agentToolWrite = parseAgentToolWrite(raw.agentToolWrite)
    if (agentToolWrite) record.agentToolWrite = agentToolWrite
    if (isRecord(raw.webPort) && typeof raw.webPort.allowed === 'boolean' && typeof raw.webPort.at === 'string') {
      record.webPort = { allowed: raw.webPort.allowed, at: raw.webPort.at }
    }
    if (typeof raw.agentToolsSince === 'string') record.agentToolsSince = raw.agentToolsSince
    if (isRecord(raw.agentToolNamesSince)) {
      const names = Object.entries(raw.agentToolNamesSince).filter(
        (entry): entry is [string, string] => typeof entry[1] === 'string',
      )
      if (names.length > 0) record.agentToolNamesSince = Object.fromEntries(names)
    }
    plugins[pluginId] = record
  }
  const agentTools = isRecord(value.agentTools)
    ? {
        enabled: value.agentTools.enabled === true,
        externalCallers: value.agentTools.externalCallers === true,
        ...(value.agentTools.firstParty === false ? { firstParty: false } : {}),
        ...(value.agentTools.enabledSetByUser === true ? { enabledSetByUser: true } : {}),
      }
    : undefined
  const migratedAt = typeof value.preInstallConsentMigratedAt === 'string' ? value.preInstallConsentMigratedAt : undefined
  return {
    schemaVersion: 1, enabled: value.enabled === true, plugins,
    ...(agentTools ? { agentTools } : {}),
    ...(migratedAt !== undefined ? { preInstallConsentMigratedAt: migratedAt } : {}),
  }
}

export class NativeBackendStore {
  private readonly persistence: OwnerOnlyJsonPersistence
  private readonly file: string
  private state: NativeBackendState
  /** False when the file exists but could not be read: nothing is migrated
   * into it (a save would replace what could not be read). */
  private readable = true
  /** #642 review L2: "off" applies in memory but could not be saved, so the
   * file still reads as on (or is missing) and the next start would be on. */
  private unsavedOff = false

  constructor(directory: string) {
    this.persistence = new OwnerOnlyJsonPersistence(directory, MAX_BYTES, MAX_BYTES)
    this.file = join(directory, FILE_NAME)
    this.state = this.load()
  }

  private load(): NativeBackendState {
    // A fresh profile (no directory, or no file in it) has never decided:
    // the switch is on. Anything unreadable still reads as nothing allowed.
    const directory = this.persistence.ensureDirectory(false)
    if (directory === 'missing') return emptyState(true)
    this.readable = false
    if (directory !== 'ready') return emptyState()
    const read = this.persistence.read(this.file, 'native backend decisions')
    if (read.kind === 'missing') {
      this.readable = true
      return emptyState(true)
    }
    if (read.kind !== 'present') return emptyState()
    this.readable = isRecord(read.value) && read.value.schemaVersion === 1 && isRecord(read.value.plugins)
    return parseState(read.value)
  }

  /**
   * Persist a decision. A decision that allows more takes effect only once it
   * is saved. A decision that allows less (`restricting`) takes effect in
   * memory first, so a failed save still stops the backend for the rest of
   * the session; the save error is still thrown for the UI.
   */
  private save(next: NativeBackendState, restricting = false): void {
    if (restricting) this.state = next
    if (this.persistence.ensureDirectory(true) !== 'ready') {
      throw new Error('native backend decision store is unavailable')
    }
    this.persistence.write(this.file, next)
    this.state = next
  }

  private update(
    pluginId: string,
    change: (record: NativeBackendPluginRecord) => NativeBackendPluginRecord,
    restricting = false,
  ): void {
    const current = this.state.plugins[pluginId] ?? {}
    const nextRecord = change({ ...current })
    const plugins = { ...this.state.plugins }
    if (Object.keys(nextRecord).length === 0) delete plugins[pluginId]
    else plugins[pluginId] = nextRecord
    this.save({ ...this.state, plugins }, restricting)
  }

  snapshot(): NativeBackendState {
    return structuredClone(this.state)
  }

  isEnabled(): boolean {
    return this.state.enabled
  }

  setEnabled(enabled: boolean): void {
    try {
      this.save({ ...this.state, enabled }, !enabled)
    } catch (error) {
      if (!enabled) this.unsavedOff = true
      throw error
    }
    this.unsavedOff = false
  }

  /** True while "off" holds only in memory: its save failed and none since
   * succeeded. */
  offUnsaved(): boolean {
    return this.unsavedOff
  }

  agentToolSwitches(): AgentToolSwitches {
    return {
      enabled: this.state.agentTools?.enabled === true,
      externalCallers: this.state.agentTools?.externalCallers === true,
      firstParty: this.state.agentTools?.firstParty !== false,
      ...(this.state.agentTools?.enabledSetByUser === true ? { enabledSetByUser: true } : {}),
    }
  }

  /** Turning a switch off takes effect in memory even when the save fails. */
  setAgentToolSwitches(change: Partial<AgentToolSwitches>): void {
    const current = this.agentToolSwitches()
    const next = { ...current, ...change }
    // DB4 never outlives DB8: turning agents off also turns external clients
    // off, so turning agents on again never silently re-enables them.
    if (change.enabled === false) next.externalCallers = false
    const restricting = (current.enabled && !next.enabled) || (current.externalCallers && !next.externalCallers) ||
      (current.firstParty !== false && next.firstParty === false)
    this.save({ ...this.state, agentTools: next }, restricting)
  }

  record(pluginId: string): NativeBackendPluginRecord {
    return structuredClone(this.state.plugins[pluginId] ?? {})
  }

  grantConsent(pluginId: string, consent: Omit<NativeBackendConsent, 'grantedAt'>, now = new Date()): void {
    this.update(pluginId, (record) => {
      // A new consent asks the agent write-tool questions again (DB3).
      delete record.agentToolWrite
      delete record.consentRevoked
      delete record.consentDeclined
      return { ...record, consent: { ...consent, grantedAt: now.toISOString() } }
    })
  }

  /** 0.2.32: the user declined this exact content at its first-start dialog.
   * Restricting: it holds for this run even when the save fails. */
  declineConsent(pluginId: string, decline: Omit<NativeBackendDecline, 'declinedAt'>, now = new Date()): void {
    this.update(pluginId, (record) => ({ ...record, consentDeclined: { ...decline, declinedAt: now.toISOString() } }), true)
  }

  /** The user confirmed the install dialog of this version: a new disclosure,
   * so an earlier revocation no longer applies. Since 0.2.53 (G8) every
   * install card states that a native backend with `web` operates signed-in
   * pages, so the install consent says it covered that. */
  noteInstallConsent(pluginId: string, packageVersion: string): void {
    this.update(pluginId, (record) => {
      delete record.consentRevoked
      delete record.consentDeclined
      return { ...record, installConsent: { packageVersion, backendWeb: true } }
    })
  }

  /** G8: the user's answer about the `web` Bridge port (dialog or Settings).
   *  Refusing is restricting: it holds for this run even when the save fails. */
  setWebPort(pluginId: string, allowed: boolean, now = new Date()): void {
    this.update(pluginId, (record) => ({ ...record, webPort: { allowed, at: now.toISOString() } }), !allowed)
  }

  /**
   * 0.2.32, once per profile: count the packages installed before 0.2.31 as
   * consented, as 0.2.31 does for its own installs. Before 0.2.31 no install
   * recorded `installConsent`, and nothing on disk tells such an install from
   * a 0.2.31 one that recorded none; so a package counts when, the first time
   * this runs, it is installed (`installed`: the caller leaves out Developer
   * Mode folders) and has no consent, no install consent, no revocation and
   * no saved decline.
   * Its record gets an install consent marked PRE_INSTALL_CONSENT for that
   * version; the first start then records the consent like any install
   * consent (requestConsent). With the global switch off nothing is granted
   * (the user turned every native backend off: each is asked once it is on).
   * Never runs again once it ran; a file that could not be read is left
   * alone and the migration waits for a readable one. Returns the ids it
   * granted. A failed save throws and the next start tries again.
   */
  migratePreInstallConsent(
    installed: ReadonlyArray<{ pluginId: string; packageVersion: string }>,
    now = new Date(),
  ): string[] {
    if (!this.readable || this.state.preInstallConsentMigratedAt !== undefined) return []
    const plugins = { ...this.state.plugins }
    const granted: string[] = []
    if (this.state.enabled) {
      for (const { pluginId, packageVersion } of installed) {
        const record = plugins[pluginId] ?? {}
        if (record.consent || record.installConsent || record.consentRevoked || record.consentDeclined) continue
        plugins[pluginId] = { ...record, installConsent: { packageVersion, grantedBy: PRE_INSTALL_CONSENT } }
        granted.push(pluginId)
      }
    }
    this.save({ ...this.state, plugins, preInstallConsentMigratedAt: now.toISOString() })
    return granted
  }

  /** DB3: the user allowed agent write-risk tools of this exact package version,
   * under the consent granted at `consentGrantedAt`, in `workspacePath`. */
  allowsAgentToolWrite(pluginId: string, packageVersion: string, consentGrantedAt: string, workspacePath: string): boolean {
    const grant = this.state.plugins[pluginId]?.agentToolWrite
    return Boolean(
      grant &&
      grant.packageVersion === packageVersion &&
      grant.consentGrantedAt === consentGrantedAt &&
      grant.workspaces.includes(workspacePath),
    )
  }

  setAgentToolWrite(pluginId: string, packageVersion: string, consentGrantedAt: string, workspacePath: string): void {
    this.update(pluginId, (record) => {
      const current = record.agentToolWrite
      const same = current?.packageVersion === packageVersion && current.consentGrantedAt === consentGrantedAt
      const workspaces = new Set(same ? current!.workspaces : [])
      workspaces.add(workspacePath)
      record.agentToolWrite = { packageVersion, consentGrantedAt, workspaces: [...workspaces].sort() }
      return record
    })
  }

  /** Drop every DB3 confirmation of the package (update, disable, removal). */
  forgetAgentToolWrites(pluginId: string): void {
    if (!this.state.plugins[pluginId]?.agentToolWrite) return
    this.update(pluginId, (record) => {
      delete record.agentToolWrite
      return record
    }, true)
  }

  revokeConsent(pluginId: string): void {
    this.update(pluginId, (record) => {
      delete record.consent
      delete record.installConsent
      return { ...record, consentRevoked: true }
    })
  }

  setDisabled(pluginId: string, disabled: boolean): void {
    this.update(pluginId, (record) => {
      if (disabled) {
        record.disabled = true
        delete record.agentToolWrite
      } else delete record.disabled
      return record
    }, disabled)
  }

  allowsWorkspaceWrite(pluginId: string, workspacePath: string): boolean {
    return this.state.plugins[pluginId]?.workspaceWrite?.includes(workspacePath) ?? false
  }

  setWorkspaceWrite(pluginId: string, workspacePath: string, allowed: boolean): void {
    this.update(pluginId, (record) => {
      const paths = new Set(record.workspaceWrite ?? [])
      if (allowed) paths.add(workspacePath)
      else paths.delete(workspacePath)
      if (paths.size > 0) record.workspaceWrite = [...paths].sort()
      else delete record.workspaceWrite
      return record
    })
  }

  /** Record the first consent to a tool-declaring version, and for each of
   * `names` (the consented tool set) the first consent that declared it;
   * names no longer declared are dropped. Times already recorded are kept, so
   * an unchanged set saves nothing. Every new time is strictly later than
   * every recorded one, so two packages never tie however fast they are
   * allowed. */
  noteAgentToolsSince(pluginId: string, now = new Date(), names: readonly string[] = []): void {
    const current = this.state.plugins[pluginId]
    const known = current?.agentToolNamesSince ?? {}
    const added = names.filter((name) => known[name] === undefined)
    const dropped = Object.keys(known).some((name) => !names.includes(name))
    if (current?.agentToolsSince !== undefined && added.length === 0 && !dropped) return
    let at = now.getTime()
    for (const record of Object.values(this.state.plugins)) {
      for (const recorded of [record.agentToolsSince, ...Object.values(record.agentToolNamesSince ?? {})]) {
        const since = recorded === undefined ? Number.NaN : Date.parse(recorded)
        if (since >= at) at = since + 1
      }
    }
    const stamp = new Date(at).toISOString()
    this.update(pluginId, (record) => {
      const namesSince = Object.fromEntries(names.map((name) => [name, known[name] ?? stamp]))
      if (names.length > 0) record.agentToolNamesSince = namesSince
      else delete record.agentToolNamesSince
      return { ...record, agentToolsSince: record.agentToolsSince ?? stamp }
    })
  }

  /** The package declares no tools any more: it gives up its DB1 place. */
  clearAgentToolsSince(pluginId: string): void {
    const current = this.state.plugins[pluginId]
    if (current?.agentToolsSince === undefined && current?.agentToolNamesSince === undefined) return
    this.update(pluginId, (record) => {
      delete record.agentToolsSince
      delete record.agentToolNamesSince
      return record
    })
  }

  /** Card K3 (D7): the package was replaced by one from another source
   * (Marketplace ↔ local file). Forget every permission given to the replaced
   * one: its consent, every workspace it may change files in, its agent write
   * answers and its agent tool place. Only the user's own Disabled switch for
   * the id stays, and the install consent of `keepInstallConsentFor`: the
   * replacing version's own install dialog, not the replaced one's consent.
   * Without it (failing closed), the next start is asked. */
  forgetGrants(pluginId: string, keepInstallConsentFor?: string): void {
    const current = this.state.plugins[pluginId]
    const kept = keepInstallConsentFor !== undefined && current?.installConsent?.packageVersion === keepInstallConsentFor
      ? {
          installConsent: {
            packageVersion: keepInstallConsentFor,
            ...(current.installConsent?.backendWeb ? { backendWeb: true as const } : {}),
          },
        }
      : { consentRevoked: true as const }
    // Restricting: even if the file cannot be written, nothing stays granted
    // for the rest of this run. The mark is written even with no record, so
    // the next start asks instead of counting the install as consent.
    this.update(pluginId, () => ({ ...(current?.disabled ? { disabled: true as const } : {}), ...kept }), true)
  }

  /** Uninstall: forget every decision about the plugin. */
  forget(pluginId: string): void {
    if (!this.state.plugins[pluginId]) return
    this.update(pluginId, () => ({}))
  }
}
