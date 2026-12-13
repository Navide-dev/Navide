// `developer:*` IPC and the Host's answers to the developer status tools
// (plan mcp-navide-0-2-27, W3). Settings > Navide Marketplace > Developer and
// the forms an agent opens or fills call these; the MCP status tools reach the
// same functions through `marketplace.developer.request`.
//
// What crosses to the renderer or the backend is states, Registry bodies and
// the user's own application, never a token or the signing key: those stay in
// DeveloperVault and are used only inside DeveloperAccount.
//
// A package to publish is read once into a stage (like K3's installFromFile):
// the form shows that copy's id, version, digest and disclosure, and Submit
// signs and uploads exactly those bytes, whatever happens to the file later.
// Stages are files under Navide's data folder (PackageStagingStore, review
// MED-5 / S8 Q3), re-read and digest-checked at Submit; there is no count
// limit, and a stage goes once it is published or STAGE_TTL_MS after it was
// made.
import { readFileSync, statSync } from 'node:fs'
import { basename, isAbsolute } from 'node:path'
import type { IpcMainInvokeEvent } from 'electron'
import { computeDisclosure } from '../../shared/pluginDisclosure'
import type { MarketplaceDeveloperQuery } from '../../shared/pluginAgentTools'
import { redactDeveloperSecrets, registryError, type DeveloperAccount, type DeveloperSignInScope } from './developerAccount'
import type { DeveloperCallResult, DeveloperMembers, DeveloperPublicState, StagedPackage } from '../../shared/marketplaceDeveloper'
import { isManifestV2 } from './pluginManifest'
import { PackageStagingStore } from './pluginStagingStore'

export type DeveloperQueryAnswer =
  | { ok: true; result: Record<string, unknown> & { kind: string } }
  | { ok: false; error: string; error_code: string }

export interface InspectedPackage {
  id: string
  version: string
  publisher: string
  digest: string
  manifest: unknown
}

export interface DeveloperIpcDeps {
  handle: (channel: string, listener: (event: IpcMainInvokeEvent, ...args: unknown[]) => unknown) => void
  authorize: (event: IpcMainInvokeEvent) => boolean
  account: DeveloperAccount
  /** The same checks a local install runs (zip, manifest, backend executable, takedowns). */
  inspectPackage: (bytes: Uint8Array) => InspectedPackage
  /** A file dialog over the asking main window; null when cancelled. */
  pickPackageFile: (event: IpcMainInvokeEvent) => Promise<string | null>
  hostTarget: () => string
  /** Folder for staged packages, under Navide's data folder. */
  stagingRoot: string
}

const TARGET = /^[a-z0-9][a-z0-9-]{0,63}$/
const SEMVER = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/
const NAME_PART = /^[a-z0-9][a-z0-9-]*$/
/** A Navide Cloud account id as the Registry stores it (self_service.MAX_MEMBER_ID_LENGTH). */
const MEMBER_ID = /^[^\s/]{1,128}$/
/** How long a staged package waits for Submit; after that the form says it
 * expired and the package is chosen again. */
const STAGE_TTL_MS = 60 * 60 * 1000
/** How long the status tool waits for the Navide Cloud sync before answering. */
const STATUS_SYNC_WAIT_MS = 10_000

function callResult(res: { status: number; body: unknown }, ok: (status: number) => boolean): DeveloperCallResult {
  if (ok(res.status)) return { ok: true, status: res.status, body: res.body }
  const { code, message, doc } = registryError(res.body)
  return { ok: false, status: res.status, code, message, doc }
}

function errorCodeFor(res: DeveloperCallResult & { ok: false }): string {
  if (res.status === 401) return 'NOT_SIGNED_IN'
  if (res.code === 'QUALIFICATION_REQUIRED') return 'QUALIFICATION_REQUIRED'
  if (res.status === 404) return 'NOT_FOUND'
  return 'REGISTRY_UNAVAILABLE'
}

/** A refusal any Registry call can give: too many tries, or a request it
 *  refused with its own short reason. null for any other answer. */
function registryReason(status: number, message: string | undefined): string | null {
  if (status === 429) return 'Too many tries. Try again in a bit.'
  if (status !== 400) return null
  const why = (message ?? '').trim().slice(0, 200)
  return why ? `the Navide Marketplace refused this request: ${why}` : 'the Navide Marketplace refused this request'
}

/** Why the Registry did not take a version, in words for the user (never its code). */
function publishRefusal(res: DeveloperCallResult & { ok: false }): string {
  const shared = registryReason(res.status, res.message)
  if (shared) return shared
  if (res.status === 401) return 'the user has not turned on publishing rights in Navide yet'
  if (res.status === 403) return 'the Navide Marketplace did not let this account publish that plugin'
  if (res.status === 409) return 'that version is already published; raise the version and package it again'
  return 'the Navide Marketplace could not be reached; try again later'
}

/** Why the Registry did not yank a version, in words for the user (never its code). */
function yankRefusal(res: DeveloperCallResult & { ok: false }): string {
  const shared = registryReason(res.status, res.message)
  if (shared) return shared
  if (res.status === 401) return 'the user has not turned on publishing rights in Navide yet'
  if (res.status === 403) return 'the Navide Marketplace did not let this account yank that plugin'
  if (res.status === 404) return 'the Navide Marketplace does not list that plugin version'
  if (res.status === 409) return 'that version is already yanked'
  return 'the Navide Marketplace could not be reached; try again later'
}

/** Why the Registry did not take an application, in words for the user (never its code). */
function applicationRefusal(res: DeveloperCallResult & { ok: false }): string {
  const shared = registryReason(res.status, res.message)
  if (shared) return shared
  if (res.status === 401) return 'the user has not signed in to the Navide Marketplace developer account yet'
  return 'the Navide Marketplace could not be reached; try again later'
}

/** Why the Registry did not change a member, in words for the user (never its code). */
function memberRefusal(res: DeveloperCallResult & { ok: false }, adding: boolean): string {
  const shared = registryReason(res.status, res.message)
  if (shared) return shared
  if (res.status === 401) return 'the user has not turned on publishing rights in Navide yet'
  if (res.status === 403) return `the Navide Marketplace did not let this account ${adding ? 'add' : 'remove'} members`
  if (res.code === 'QUALIFICATION_REQUIRED') return 'that Navide Cloud account is not an approved developer yet'
  if (res.status === 404) return 'that Navide Cloud account is not a member of this publisher'
  if (res.status === 409) return 'the Navide Marketplace did not accept that Navide Cloud account'
  return 'the Navide Marketplace could not be reached; try again later'
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {}
}

/** The application as the status tool and the form read it (the Registry's own field names). */
export function applicationView(body: unknown): Record<string, unknown> | null {
  const record = asRecord(body)
  if (typeof record.status !== 'string') return null
  return {
    status: record.status,
    fields: asRecord(record.fields),
    field_sources: asRecord(record.field_sources),
    source: typeof record.source === 'string' ? record.source : null,
    reason: typeof record.reason === 'string' ? record.reason : null,
    submitted_at: record.submitted_at ?? null,
    decided_at: record.decided_at ?? null,
    // Namespaces the Registry took back from this account (W2): only these three fields, as given.
    namespaces: (Array.isArray(record.namespaces) ? record.namespaces : []).map((item) => {
      const row = asRecord(item)
      return { namespace: row.namespace ?? null, frozen_at: row.frozen_at ?? null, frozen_reason: row.frozen_reason ?? null }
    }),
  }
}

/** One version row of /api/publisher/me/versions, without the scan reports. */
export function versionView(item: unknown): Record<string, unknown> {
  const row = asRecord(item)
  return {
    namespace: row.namespace ?? null,
    name: row.name ?? null,
    version: row.version ?? null,
    channel: row.channel ?? null,
    targets: Array.isArray(row.targets) ? row.targets : [],
    status: row.status ?? null,
    yanked: row.yanked === true,
    reason: typeof row.reason === 'string' ? row.reason : null,
    submitted_at: row.submitted_at ?? null,
    reviewed_at: row.reviewed_at ?? null,
  }
}

/** /api/publisher/me/members as the page and the status tool read it: ids, roles and dates only. */
export function membersView(body: unknown): DeveloperMembers {
  const record = asRecord(body)
  const role = record.your_role === 'owner' || record.your_role === 'publisher' ? record.your_role : null
  const items = (Array.isArray(record.members) ? record.members : []).map((item) => {
    const row = asRecord(item)
    return {
      member_id: typeof row.member_id === 'string' ? row.member_id : '',
      role: row.role === 'owner' ? 'owner' as const : 'publisher' as const,
      added_at: typeof row.added_at === 'string' ? row.added_at : null,
    }
  })
  return { your_role: role, items }
}

/** Whether `url` is a Registry on this computer (O3): the host name is exactly
 *  localhost, ::1 or an IPv4 address in 127.0.0.0/8, after the WHATWG URL
 *  parser normalised it. Anything else, or anything unparsable, is the
 *  Navide Marketplace proper: fail closed. */
export function isLoopbackRegistryUrl(url: string): boolean {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return false
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false
  const host = parsed.hostname.toLowerCase()
  if (host === 'localhost' || host === '[::1]') return true
  const octets = /^127\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host)
  return octets !== null && octets.slice(1).every((part) => Number(part) <= 255)
}

/** O3: publish straight from a path, used only for a loopback Registry. */
export type PublishFromPath = (path: string, target: string) => Promise<
  { staged: StagedPackage; result: DeveloperCallResult & { digest?: string } }
>

/** An agent's publish from a confirmation card: read the package for the
 *  card, then publish it only if it is still the package the card showed. */
export interface PublishForAgent {
  inspect(path: string): StagedPackage
  /** null when the package is no longer the one the card showed. */
  publishChecked(path: string, target: string, digest: string): Promise<Awaited<ReturnType<PublishFromPath>> | null>
}

export function createDeveloperQueryHandler(
  account: DeveloperAccount,
  publishFromPath?: PublishFromPath,
  registryUrl?: () => string,
  publishForAgent?: PublishForAgent,
): (query: unknown) => Promise<DeveloperQueryAnswer> {
  return async (raw) => {
    const query = asRecord(raw) as Partial<MarketplaceDeveloperQuery> & Record<string, unknown>
    if (query.kind === 'publish-inspect' || query.kind === 'publish-checked') {
      if (!publishForAgent) return { ok: false, error: 'publishing is not available', error_code: 'UNAVAILABLE' }
      const path = typeof query.path === 'string' ? query.path : ''
      const target = typeof query.target === 'string' ? query.target : ''
      if (target && !TARGET.test(target)) {
        return { ok: false, error: 'target must be a platform target such as darwin-arm64', error_code: 'BAD_REQUEST' }
      }
      try {
        if (query.kind === 'publish-inspect') {
          const staged = publishForAgent.inspect(path)
          return {
            ok: true,
            result: {
              kind: 'publish-inspect', id: staged.id, version: staged.version, digest: staged.digest,
              target: target || staged.defaultTarget, disclosure: staged.disclosure,
            },
          }
        }
        const digest = typeof query.digest === 'string' ? query.digest : ''
        const checked = await publishForAgent.publishChecked(path, target, digest)
        if (!checked) return { ok: true, result: { kind: 'publish-checked', published: false, changed: true } }
        const { staged, result } = checked
        if (!result.ok) return { ok: false, error: publishRefusal(result), error_code: errorCodeFor(result) }
        return { ok: true, result: { kind: 'publish-checked', published: true, id: staged.id, version: staged.version } }
      } catch (error) {
        const text = redactDeveloperSecrets(error instanceof Error ? error.message : String(error))
        return { ok: false, error: text, error_code: 'BAD_REQUEST' }
      }
    }
    if (query.kind === 'publish-direct') {
      // Only the Host decides whether the Registry is this computer's; the agent cannot say so.
      const url = registryUrl?.() ?? ''
      if (!publishFromPath || !isLoopbackRegistryUrl(url)) {
        return { ok: true, result: { kind: 'publish-direct', loopback: false } }
      }
      const path = typeof query.path === 'string' ? query.path : ''
      const target = typeof query.target === 'string' ? query.target : ''
      try {
        const { staged, result } = await publishFromPath(path, target)
        return {
          ok: true,
          result: {
            kind: 'publish-direct', loopback: true, published: result.ok, id: staged.id, version: staged.version,
            digest: staged.digest, status: result.status,
            ...(result.ok ? {} : { error_code: result.code, error: result.message }),
          },
        }
      } catch (error) {
        return {
          ok: true,
          result: {
            kind: 'publish-direct', loopback: true, published: false,
            error: redactDeveloperSecrets(error instanceof Error ? error.message : String(error)),
          },
        }
      }
    }
    if (query.kind === 'developer-sign-in') {
      const scope = query.scope === 'publish' ? 'publish' : query.scope === 'account' ? 'account' : null
      if (!scope) return { ok: false, error: 'scope must be account or publish', error_code: 'BAD_REQUEST' }
      const namespace = typeof query.namespace === 'string' ? query.namespace : ''
      if (scope === 'publish' && !NAME_PART.test(namespace)) {
        return { ok: false, error: 'name the namespace to publish under', error_code: 'BAD_REQUEST' }
      }
      // Only through Navide Cloud: a browser sign-in needs the user at this computer.
      if (!(await account.cloudAccount())) {
        return {
          ok: false,
          error: 'the user must first sign in to Navide Cloud in Navide on this computer; after that this can be finished from a chat',
          error_code: 'NOT_SIGNED_IN',
        }
      }
      // Started, not awaited (the user already said yes on the card); the
      // status tool shows the outcome.
      void account.signIn(scope, { namespace: scope === 'publish' ? namespace : undefined }).catch(() => undefined)
      return { ok: true, result: { kind: 'developer-sign-in', started: true } }
    }
    if (query.kind === 'developer-key-register') {
      try {
        const state = await account.registerKey({ replace: query.replace === true })
        // Never the fingerprint or the key: only whether it is registered.
        return {
          ok: true,
          result: { kind: 'developer-key-register', registered: state.keyRegistered,
            key_exists: !state.keyRegistered && state.keyConflictFingerprint !== null },
        }
      } catch (error) {
        const text = error instanceof Error ? error.message : String(error)
        const status = Number(/\((\d{3})\b/.exec(text)?.[1] ?? 0)
        // The Registry's words about a key can carry its fingerprint: never repeated.
        if (status === 400) {
          return { ok: false, error: 'The Navide Marketplace did not accept this key.', error_code: 'REGISTRY_UNAVAILABLE' }
        }
        const shared = registryReason(status, '')
        if (shared) return { ok: false, error: shared, error_code: 'REGISTRY_UNAVAILABLE' }
        return /\(401\b/.test(text)
          ? { ok: false, error: 'the user has not turned on publishing rights in Navide yet', error_code: 'NOT_SIGNED_IN' }
          : { ok: false, error: 'the Navide Marketplace did not register the key; try again later', error_code: 'REGISTRY_UNAVAILABLE' }
      }
    }
    if (query.kind === 'publish-yank') {
      const { namespace, name, version } = query
      if (typeof namespace !== 'string' || !NAME_PART.test(namespace) || typeof name !== 'string' ||
        !NAME_PART.test(name) || typeof version !== 'string' || !SEMVER.test(version)) {
        return { ok: false, error: 'a yank needs a Navide plugin id and a version', error_code: 'BAD_REQUEST' }
      }
      const res = callResult(await account.yank(namespace, name, version), (s) => s === 200)
      if (!res.ok) return { ok: false, error: yankRefusal(res), error_code: errorCodeFor(res) }
      return { ok: true, result: { kind: 'publish-yank', yanked: true } }
    }
    if (query.kind === 'developer-application-submit') {
      // The user confirmed these fields on the change gate's card; who wrote
      // each one is kept as the Registry spells it (field_sources).
      const fields: Record<string, string | boolean> = {}
      for (const [key, value] of Object.entries(asRecord(query.fields))) {
        if (typeof value === 'string' || typeof value === 'boolean') fields[key] = value
      }
      const sources: Record<string, 'user' | 'agent-draft'> = {}
      for (const [key, value] of Object.entries(asRecord(query.field_sources))) {
        if (key in fields) sources[key] = value === 'agent-draft' ? 'agent-draft' : 'user'
      }
      const res = callResult(await account.submitApplication(fields, sources), (s) => s === 201)
      if (!res.ok) return { ok: false, error: applicationRefusal(res), error_code: errorCodeFor(res) }
      return { ok: true, result: { kind: 'developer-application-submit', submitted: true } }
    }
    if (query.kind === 'developer-member-add' || query.kind === 'developer-member-remove') {
      const adding = query.kind === 'developer-member-add'
      const id = typeof query.member_id === 'string' ? query.member_id.trim() : ''
      if (!MEMBER_ID.test(id)) return { ok: false, error: 'give a Navide Cloud account id', error_code: 'BAD_REQUEST' }
      const res = adding
        ? callResult(await account.addMember(id), (s) => s === 201)
        : callResult(await account.removeMember(id), (s) => s === 200)
      if (!res.ok) return { ok: false, error: memberRefusal(res, adding), error_code: errorCodeFor(res) }
      return { ok: true, result: { kind: query.kind, members: membersView(res.body) } }
    }
    if (query.kind === 'developer-status') {
      // 0.2.51: the developer account follows Navide Cloud, so bring it up to
      // date here rather than only when the Developer page is opened.
      // Bounded, so a slow Cloud link cannot outlast the tool's own wait.
      await Promise.race([
        account.syncCloudAccount().catch(() => undefined),
        new Promise((resolve) => setTimeout(resolve, STATUS_SYNC_WAIT_MS)),
      ])
    }
    const state = account.state()
    if (query.kind === 'developer-status') {
      if (!state.signedIn.account && !state.signedIn.publisher) {
        const cloud = await account.cloudAccount()
        return cloud
          ? {
              ok: false,
              error: 'the user is signed in to Navide Cloud, but Navide could not get the Marketplace developer account through it right now; it retries on its own, or the user signs in to Navide Cloud again',
              error_code: 'NOT_SIGNED_IN',
            }
          : {
              ok: false,
              error: 'the user has not signed in to Navide Cloud in Navide (the account button in the title bar); the Marketplace developer account follows that one sign-in',
              error_code: 'NOT_SIGNED_IN',
            }
      }
      const res = callResult(await account.application(), (s) => s === 200)
      if (!res.ok) return { ok: false, error: res.message || `the Registry answered ${res.status}`, error_code: errorCodeFor(res) }
      // Read-only: who may publish under the signed-in namespace (null without a publisher sign-in).
      const membersRes = state.signedIn.publisher ? callResult(await account.members(), (s) => s === 200) : null
      return {
        ok: true,
        result: {
          kind: 'developer-status',
          signed_in: { account: state.signedIn.account, publisher: state.signedIn.publisher },
          via_navide_cloud: state.cloudMemberId !== null,
          publish_auto_renew: state.publishAutoRenew,
          namespace: state.namespace,
          key_registered: state.keyRegistered,
          // Whether another key is registered; never its fingerprint.
          key_conflict: state.keyConflictFingerprint !== null,
          application: applicationView(res.body),
          members: membersRes?.ok ? membersView(membersRes.body) : null,
        },
      }
    }
    if (query.kind === 'publish-status') {
      const id = typeof query.id === 'string' ? query.id : ''
      const res = callResult(await account.versions(), (s) => s === 200)
      if (!res.ok) return { ok: false, error: res.message || `the Registry answered ${res.status}`, error_code: errorCodeFor(res) }
      const body = asRecord(res.body)
      const items = (Array.isArray(body.items) ? body.items : [])
        .map(versionView)
        .filter((row) => !id || `${row.namespace}.${row.name}` === id)
      return { ok: true, result: { kind: 'publish-status', namespace: body.namespace ?? state.namespace, items } }
    }
    return { ok: false, error: 'developer query is malformed', error_code: 'BAD_REQUEST' }
  }
}

export function registerDeveloperIpc(deps: DeveloperIpcDeps): {
  stages: PackageStagingStore<StagedPackage>
  publishFromPath: PublishFromPath
  publishForAgent: PublishForAgent
} {
  const { account } = deps
  const stages = new PackageStagingStore<StagedPackage>(deps.stagingRoot, STAGE_TTL_MS, 'PUBLISH_STAGE_EXPIRED')
  const guard = (event: IpcMainInvokeEvent): void => {
    if (!deps.authorize(event)) throw new Error('unauthorized developer request')
  }
  const on = (channel: string, listener: (event: IpcMainInvokeEvent, ...args: unknown[]) => unknown): void =>
    deps.handle(channel, (event, ...args) => {
      guard(event)
      return listener(event, ...args)
    })

  on('developer:state', (): DeveloperPublicState => account.state())
  on('developer:signIn', (_event, scope): Promise<DeveloperPublicState> => {
    if (scope !== 'account' && scope !== 'publish') throw new Error('scope must be account or publish')
    return account.signIn(scope as DeveloperSignInScope)
  })
  // 0.2.43 #2b: reuse the Navide Cloud sign-in for the account scope; never opens a browser.
  on('developer:syncCloudAccount', (): Promise<DeveloperPublicState> => account.syncCloudAccount())
  // Navide Cloud's sign-out calls this first, so the Registry revokes the tokens Navide holds.
  on('developer:signOut', (): Promise<DeveloperPublicState> => account.signOut())
  on('developer:registerKey', (_event, raw): Promise<DeveloperPublicState> =>
    account.registerKey({ replace: asRecord(raw).replace === true }))
  on('developer:application', async (): Promise<DeveloperCallResult> =>
    callResult(await account.application(), (s) => s === 200))
  on('developer:submitApplication', async (_event, raw): Promise<DeveloperCallResult> => {
    const input = asRecord(raw)
    const fields: Record<string, string | boolean> = {}
    for (const [key, value] of Object.entries(asRecord(input.fields))) {
      if (typeof value === 'string' || typeof value === 'boolean') fields[key] = value
    }
    const sources: Record<string, 'user' | 'agent-draft'> = {}
    for (const [key, value] of Object.entries(asRecord(input.fieldSources))) {
      if (key in fields) sources[key] = value === 'agent-draft' ? 'agent-draft' : 'user'
    }
    return callResult(await account.submitApplication(fields, sources), (s) => s === 201)
  })
  on('developer:versions', async (): Promise<DeveloperCallResult> => {
    const res = callResult(await account.versions(), (s) => s === 200)
    if (!res.ok) return res
    const body = asRecord(res.body)
    return { ...res, body: { namespace: body.namespace ?? null, items: (Array.isArray(body.items) ? body.items : []).map(versionView) } }
  })
  on('developer:members', async (): Promise<DeveloperCallResult> => {
    const res = callResult(await account.members(), (s) => s === 200)
    return res.ok ? { ...res, body: membersView(res.body) } : res
  })
  // Adding or removing a member here is the user's own action in the main
  // window. An agent reaches the same Registry calls only through the change
  // gate (developer-member-add/-remove above): the user's instruction or their
  // yes on its card.
  const memberId = (raw: unknown): string => {
    const id = asRecord(raw).memberId
    if (typeof id !== 'string' || !MEMBER_ID.test(id.trim())) throw new Error('give a Navide Cloud account id')
    return id.trim()
  }
  on('developer:addMember', async (_event, raw): Promise<DeveloperCallResult> => {
    const res = callResult(await account.addMember(memberId(raw)), (s) => s === 201)
    return res.ok ? { ...res, body: membersView(res.body) } : res
  })
  on('developer:removeMember', async (_event, raw): Promise<DeveloperCallResult> => {
    const res = callResult(await account.removeMember(memberId(raw)), (s) => s === 200)
    return res.ok ? { ...res, body: membersView(res.body) } : res
  })
  const stagePath = (path: string): StagedPackage => {
    if (!isAbsolute(path) || !path.toLowerCase().endsWith('.vsix')) throw new Error('choose a .vsix package')
    // Only a regular file is read (never a FIFO or a device), once.
    if (!statSync(path).isFile()) throw new Error('the package path is not a regular file')
    const bytes = new Uint8Array(readFileSync(path))
    const inspected = deps.inspectPackage(bytes)
    const manifest = inspected.manifest as { backend?: unknown }
    const hasBackend = !!manifest?.backend
    const staged: StagedPackage = {
      stageId: '',
      path,
      fileName: basename(path),
      id: inspected.id,
      version: inspected.version,
      publisher: inspected.publisher,
      digest: inspected.digest,
      size: bytes.byteLength,
      defaultTarget: hasBackend ? deps.hostTarget() : 'universal',
      hasBackend,
      disclosure: isManifestV2(manifest as never) ? computeDisclosure(manifest as never) : null,
    }
    staged.stageId = stages.stage(bytes, staged).id
    return staged
  }
  const view = (staged: StagedPackage): StagedPackage => ({ ...staged })
  /** Read a package once into a stage; `path` from a form (an agent's draft or a link), else a file dialog. */
  on('developer:stagePackage', async (event, rawPath): Promise<StagedPackage | null> => {
    let path = typeof rawPath === 'string' && rawPath ? rawPath : null
    if (path === null) path = await deps.pickPackageFile(event)
    if (path === null) return null
    return view(stagePath(path))
  })
  const publishStaged = async (stageId: string, rawTarget: unknown): Promise<DeveloperCallResult & { digest?: string }> => {
    // Re-read from disk and digest-checked; an expired stage throws PUBLISH_STAGE_EXPIRED.
    const entry = stages.take(stageId)
    if (!entry || !entry.bytes) throw new Error('the package is no longer staged; choose it again')
    const staged = entry.meta
    const target = typeof rawTarget === 'string' && rawTarget ? rawTarget : staged.defaultTarget
    if (!TARGET.test(target)) throw new Error('target must be a platform target such as darwin-arm64')
    const res = await account.publish(entry.bytes, staged.fileName, target)
    const result = callResult(res, (s) => s === 201)
    if (result.ok) stages.discard(stageId)
    return { ...result, digest: res.digest }
  }
  on('developer:publish', async (_event, raw): Promise<DeveloperCallResult & { digest?: string }> => {
    const input = asRecord(raw)
    if (typeof input.stageId !== 'string') throw new Error('the package is no longer staged; choose it again')
    return publishStaged(input.stageId, input.target)
  })
  on('developer:yank', async (_event, raw): Promise<DeveloperCallResult> => {
    const input = asRecord(raw)
    const { namespace, name, version } = input
    if (typeof namespace !== 'string' || !NAME_PART.test(namespace) || typeof name !== 'string' || !name ||
      typeof version !== 'string' || !SEMVER.test(version)) {
      throw new Error('a yank needs a Navide plugin id and a version')
    }
    return callResult(await account.yank(namespace, name, version), (s) => s === 200)
  })
  const publishFromPath: PublishFromPath = async (path, target) => {
    const staged = stagePath(path)
    return { staged: view(staged), result: await publishStaged(staged.stageId, target) }
  }
  const publishForAgent: PublishForAgent = {
    inspect(path) {
      const staged = stagePath(path)
      stages.discard(staged.stageId)
      return view(staged)
    },
    async publishChecked(path, target, digest) {
      const staged = stagePath(path)
      if (staged.digest !== digest) {
        stages.discard(staged.stageId)
        return null
      }
      return { staged: view(staged), result: await publishStaged(staged.stageId, target) }
    },
  }
  return { stages, publishFromPath, publishForAgent }
}
