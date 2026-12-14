import type { DeveloperCallResult } from '../../shared/marketplaceDeveloper'
import {
  PLUGIN_ADMIN_ACTION_KINDS,
  type PluginAdminActionAnswer,
  type PluginAdminActionArgs,
  type PluginAdminActionKind,
  type PluginAdminActionResults,
  type PluginAdminTestplaceCode,
  type PluginAgentActionErrorCode,
} from '../../shared/pluginAgentTools'
import { parseRequester, type PluginAgentRequester } from './pluginAgentAction'
import { isValidManifestV2PluginId } from './pluginManifestV2'

/**
 * The window's own handlers, one per admin action (pluginIpc.ts). The
 * backend's change gate decided before any of these requests arrives; these
 * still refuse whatever the window's handlers refuse, with the same errors.
 */
export interface PluginAdminActionDeps {
  /** includeUserStopped false: only the plugins an agent stopped. */
  resumeAll(includeUserStopped: boolean): Promise<{ resumed: string[]; failed: Array<{ id: string; error: string }> }>
  /** The plugins the current global stop would resume, and whether each was the user's stop. */
  globalStopState(): Promise<PluginAdminActionResults['globalStopState']['stopped']>
  setNetworkStrict(pluginId: string, strict: boolean): Promise<{ before: boolean; networkStrict: boolean }>
  setPrerelease(pluginId: string, enabled: boolean): Promise<{ before: boolean; enabled: boolean }>
  setNotifyAgents(pluginId: string, allowed: boolean): Promise<{ before: boolean; notifyAgents: boolean }>
  restart(pluginId: string): Promise<{ packageVersion?: string | null }>
  listPacks(): Promise<PluginAdminActionResults['packList']['packs']>
  removePack(packId: string, members: string[]): Promise<{ removed: boolean }>
  /** What a reload of the developer folder would load, read without changing anything. */
  previewDeveloperReload(pluginId: string): Promise<PluginAdminActionResults['devReloadPreview']>
  /** Reload the folder only if it is still `expectedFolder` and its permissions
   *  digest is still `expectedDigest` (what the approved card showed); a changed
   *  one is consented to by that approval, recorded as the requester's. */
  reloadDeveloperPlugin(
    pluginId: string, expectedDigest: string, expectedFolder: string, requester: PluginAgentRequester,
  ): Promise<{ reloaded: true }>
  removeDeveloperFolder(pluginId: string): Promise<unknown>
  testplaceJoin(code: string): Promise<{ id: string }>
  testplaceLeave(pluginId: string): Promise<unknown>
  /** The same args object the `plugins:testplaceManage` handler takes. */
  testplaceManage(args: { id: string; action: string; codeId?: string | number; version?: string }): Promise<DeveloperCallResult>
}

export interface PluginAdminActionRequest<K extends PluginAdminActionKind = PluginAdminActionKind> {
  action: K
  pluginId: string
  requester: PluginAgentRequester
  args: PluginAdminActionArgs[K]
}

type Failure = { ok: false; error: string; error_code: Extract<PluginAgentActionErrorCode, 'BAD_REQUEST' | 'ACTION_FAILED'> }

const GLOBAL_ACTIONS: ReadonlySet<PluginAdminActionKind> = new Set(['resumeAll', 'globalStopState', 'packList', 'testplaceJoin'])
const BOOLEAN_ARG: Partial<Record<PluginAdminActionKind, string>> = {
  resumeAll: 'includeUserStopped',
  networkStrict: 'strict',
  prerelease: 'enabled',
  notifyAgents: 'allowed',
}
const TESTPLACE_OPS = ['versions', 'codes', 'code-revoke', 'promote']
/** A version promote accepts: the backend's marketplace_testplace_manage check, so a path-like one never reaches the Registry URL. */
const PROMOTE_VERSION = /^[0-9A-Za-z][0-9A-Za-z.+-]{0,127}$/
const CODE_CREATE_REFUSED = 'a test code is created on the Marketplace page, where it is shown to you once'
const TESTPLACE_CODE_KEYS: Array<keyof PluginAdminTestplaceCode> = ['id', 'state', 'max_testers', 'testers', 'created_at']

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function hasExactKeys(record: Record<string, unknown>, keys: readonly string[]): boolean {
  const own = Object.keys(record)
  return own.length === keys.length && keys.every((key) => own.includes(key))
}

/** A `plugins.agent_action.request` that names one of the admin actions. */
export function isPluginAdminAction(value: unknown): boolean {
  return isRecord(value) && (PLUGIN_ADMIN_ACTION_KINDS as readonly unknown[]).includes(value.action)
}

class BadRequest extends Error {}

function parseArgs(action: PluginAdminActionKind, args: Record<string, unknown>): PluginAdminActionArgs[PluginAdminActionKind] {
  const flag = BOOLEAN_ARG[action]
  if (flag) {
    if (!hasExactKeys(args, [flag]) || typeof args[flag] !== 'boolean') throw new BadRequest()
    return { [flag]: args[flag] } as PluginAdminActionArgs[PluginAdminActionKind]
  }
  if (action === 'packRemove') {
    const { members } = args
    if (!hasExactKeys(args, ['members']) || !Array.isArray(members) || !members.every(isValidManifestV2PluginId)) {
      throw new BadRequest()
    }
    return { members: [...members] }
  }
  if (action === 'devReload') {
    const { expectedDigest, expectedFolder } = args
    if (!hasExactKeys(args, ['expectedDigest', 'expectedFolder']) || typeof expectedDigest !== 'string'
      || !/^[0-9a-f]{64}$/.test(expectedDigest) || typeof expectedFolder !== 'string' || !expectedFolder) {
      throw new BadRequest()
    }
    return { expectedDigest, expectedFolder }
  }
  if (action === 'testplaceJoin') {
    if (!hasExactKeys(args, ['code']) || typeof args.code !== 'string' || !args.code) throw new BadRequest()
    return { code: args.code }
  }
  if (action === 'testplaceManage') {
    const { op, codeId } = args
    // A created code is shown once and the Registry keeps only its hash, so
    // one an agent created could never be seen by anyone.
    if (op === 'code-create') throw new BadRequest(CODE_CREATE_REFUSED)
    if (typeof op !== 'string' || !TESTPLACE_OPS.includes(op)) throw new BadRequest()
    if (op === 'code-revoke') {
      const validId = (typeof codeId === 'string' && codeId.trim() !== '') || (typeof codeId === 'number' && Number.isSafeInteger(codeId))
      if (!hasExactKeys(args, ['op', 'codeId']) || !validId) throw new BadRequest()
      return { op, codeId: codeId as string | number }
    }
    if (op === 'promote') {
      const { version } = args
      if (!hasExactKeys(args, ['op', 'version']) || typeof version !== 'string' || !PROMOTE_VERSION.test(version)) throw new BadRequest()
      return { op, version }
    }
    if (!hasExactKeys(args, ['op'])) throw new BadRequest()
    return { op: op as 'versions' | 'codes' }
  }
  if (!hasExactKeys(args, [])) throw new BadRequest()
  return {} as Record<string, never>
}

/** Exact keys `{request_id, action, plugin_id, requester, args}`; throws
 *  BadRequest (its message, when it has one, is what the agent is told). */
function parseOrThrow(value: unknown): PluginAdminActionRequest {
  if (!isRecord(value) || !hasExactKeys(value, ['request_id', 'action', 'plugin_id', 'requester', 'args'])) throw new BadRequest()
  const { action, plugin_id: pluginId, args } = value
  if (!(PLUGIN_ADMIN_ACTION_KINDS as readonly unknown[]).includes(action)) throw new BadRequest()
  const kind = action as PluginAdminActionKind
  if (typeof pluginId !== 'string') throw new BadRequest()
  if (GLOBAL_ACTIONS.has(kind) ? pluginId !== '' : !isValidManifestV2PluginId(pluginId)) throw new BadRequest()
  const requester = parseRequester(value.requester)
  if (!requester || !isRecord(args)) throw new BadRequest()
  return { action: kind, pluginId, requester, args: parseArgs(kind, args) }
}

/** The admin request, or null when it is malformed. */
export function parsePluginAdminActionRequest(value: unknown): PluginAdminActionRequest | null {
  try {
    return parseOrThrow(value)
  } catch {
    return null
  }
}

function pick<T extends string>(record: unknown, keys: readonly T[]): Record<T, unknown> {
  const source = isRecord(record) ? record : {}
  return Object.fromEntries(keys.map((key) => [key, source[key] ?? null])) as Record<T, unknown>
}

async function testplaceManageResult(
  deps: PluginAdminActionDeps,
  pluginId: string,
  args: PluginAdminActionArgs['testplaceManage'],
): Promise<unknown> {
  const called = await deps.testplaceManage({
    id: pluginId,
    action: args.op,
    ...('codeId' in args ? { codeId: args.codeId } : {}),
    ...('version' in args ? { version: args.version } : {}),
  })
  if (!called.ok) throw new Error(`${called.code ?? `HTTP_${called.status}`}: ${called.message}`)
  const body = called.body
  switch (args.op) {
    case 'versions':
      return body
    case 'codes': {
      const rows = isRecord(body) && Array.isArray(body.codes) ? body.codes : []
      return { codes: rows.map((row) => pick(row, TESTPLACE_CODE_KEYS)) }
    }
    case 'code-revoke':
      return pick(body, ['id', 'state'])
    case 'promote':
      return pick(body, ['version', 'promotion_status'])
  }
}

async function run(request: PluginAdminActionRequest, deps: PluginAdminActionDeps): Promise<unknown> {
  const { pluginId } = request
  const args = request.args as Record<string, unknown>
  switch (request.action) {
    case 'resumeAll': {
      const { resumed, failed } = await deps.resumeAll(args.includeUserStopped as boolean)
      return { resumed, failed: failed.map((entry) => entry.id).filter((id) => id !== '') }
    }
    case 'globalStopState':
      return { stopped: await deps.globalStopState() }
    case 'networkStrict':
      return deps.setNetworkStrict(pluginId, args.strict as boolean)
    case 'prerelease':
      return deps.setPrerelease(pluginId, args.enabled as boolean)
    case 'notifyAgents':
      return deps.setNotifyAgents(pluginId, args.allowed as boolean)
    case 'restart':
      return { packageVersion: (await deps.restart(pluginId)).packageVersion ?? null }
    case 'packList':
      return { packs: await deps.listPacks() }
    case 'packRemove':
      return { removed: (await deps.removePack(pluginId, args.members as string[])).removed }
    case 'devReloadPreview': {
      const { changed, permissionsDigest, folder, trusted, capabilities, risk } = await deps.previewDeveloperReload(pluginId)
      return { changed, permissionsDigest, folder, trusted, capabilities, risk }
    }
    case 'devReload':
      return {
        reloaded: (await deps.reloadDeveloperPlugin(
          pluginId, args.expectedDigest as string, args.expectedFolder as string, request.requester,
        )).reloaded,
      }
    case 'devRemove':
      await deps.removeDeveloperFolder(pluginId)
      return {}
    case 'testplaceJoin':
      return { id: (await deps.testplaceJoin(args.code as string)).id }
    case 'testplaceLeave':
      await deps.testplaceLeave(pluginId)
      return {}
    case 'testplaceManage':
      return testplaceManageResult(deps, pluginId, request.args as PluginAdminActionArgs['testplaceManage'])
  }
}

/**
 * Carry out one plugins admin action the backend's change gate already
 * decided, through the same function as the window's own handler.
 */
export async function answerPluginAdminAction(
  value: unknown,
  deps: PluginAdminActionDeps | undefined,
): Promise<PluginAdminActionAnswer | Failure> {
  let request: PluginAdminActionRequest
  try {
    request = parseOrThrow(value)
  } catch (error) {
    return { ok: false, error: (error as Error).message || 'plugin admin action is malformed', error_code: 'BAD_REQUEST' }
  }
  if (!deps) return { ok: false, error: 'Navide cannot do this now', error_code: 'ACTION_FAILED' }
  const { action, pluginId } = request
  let result: unknown
  try {
    result = await run(request, deps)
  } catch (error) {
    return { ok: false, error: error instanceof Error ? error.message : String(error), error_code: 'ACTION_FAILED' }
  }
  return { ok: true, admin: true, action, pluginId, result } as PluginAdminActionAnswer
}
