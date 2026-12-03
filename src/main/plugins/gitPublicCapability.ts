import { GIT_CAPABILITY_METHODS, GIT_OPERATION_FIELDS, type GitCapabilityMethod, type GitOperation } from '../../../packages/plugin-contracts/src/gitCapabilities'
import { isWorkspaceContainedPath, resolvePathForContainment } from './workspacePathPolicy'
import { resolve } from 'node:path'

export const PUBLIC_GIT_METHODS = Object.keys(GIT_CAPABILITY_METHODS) as GitCapabilityMethod[]

export function validatePublicGitRequest(address: string, value: unknown): value is Record<string, unknown> {
  if (!Object.hasOwn(GIT_CAPABILITY_METHODS, address) || !value || typeof value !== 'object' || Array.isArray(value)) return false
  const operation = GIT_CAPABILITY_METHODS[address as GitCapabilityMethod]
  const fields: Record<string, string> = { ...GIT_OPERATION_FIELDS[operation], repositoryPath: 'string' }
  return Object.entries(value).every(([key, field]) => {
    if (!Object.hasOwn(fields, key)) return false
    if (field === undefined) return true
    const type = fields[key]
    return type === 'strings' ? Array.isArray(field) && field.every(item => typeof item === 'string')
      : typeof field === type && (type !== 'number' || Number.isFinite(field))
  })
}

const REMOTE_GIT_OPERATIONS = new Set(['fetch', 'pull', 'push', 'push_force', 'push_upstream', 'sync', 'pull_rebase', 'clone'])

/** Host deadline for one backend Git request. Remote and AI operations (and the
 * interactive credential wait inside them) legitimately outlive a generic 10s
 * deadline; expiring here first reports failure for work the backend may still
 * complete, so this must stay at or above the backend's own subprocess limits. */
export function gitRequestTimeoutMs(operation: string): number {
  return operation === 'generate_message' ? 75_000 : REMOTE_GIT_OPERATIONS.has(operation) ? 65_000
    : operation === 'connect_to_remote' ? 60_000 : 20_000
}

export function publicGitRequest(address: string, args: Record<string, unknown>, workspacePath: string): {
  operation: GitOperation
  type: string
  payload: Record<string, unknown>
  timeoutMs: number
} {
  if (!validatePublicGitRequest(address, args)) throw new Error('invalid Git capability request')
  const operation = GIT_CAPABILITY_METHODS[address as GitCapabilityMethod]
  const { repositoryPath = '.', selectionGrant: _selectionGrant, ...payload } = args
  if (!isWorkspaceContainedPath(workspacePath, String(repositoryPath))) throw new Error('repository escapes the Host workspace binding')
  const root = resolvePathForContainment(resolve(workspacePath, String(repositoryPath)))
  if (!root) throw new Error('repository cannot be safely resolved')
  payload.workspace_path = root
  return {
    operation,
    type: `git.${operation}`,
    payload,
    timeoutMs: gitRequestTimeoutMs(operation),
  }
}

/** Codes a public Git or Git-sidebar failure keeps for its caller; any other
 *  code reaches the plugin as INTERNAL_ERROR. */
const KEPT_GIT_ERROR_CODES: ReadonlySet<string> = new Set([
  'CREDENTIAL_REQUIRED', 'TIMEOUT', 'CAPABILITY_DENIED', 'WORKSPACE_SCOPE_VIOLATION',
  'USER_CANCELLED', 'INVALID_ARGUMENT', 'BACKEND_UNAVAILABLE', 'BACKEND_ERROR', 'BAD_REQUEST', 'METHOD_NOT_FOUND',
])

/** A public Git request the Host or backend refused, with a code the plugin
 *  can act on (G5: the Git panel offers "open Git accounts" on
 *  CREDENTIAL_REQUIRED). The message is what a first-party caller saw on the
 *  private bridge; a third-party caller gets a fixed one, so backend text
 *  never reaches it. */
export class GitCapabilityError extends Error {
  constructor(readonly code: string, message: string) {
    super(message)
    this.name = 'GitCapabilityError'
  }
}

export function gitCapabilityError(
  error: { code?: string; message?: string } | null | undefined,
  firstParty: boolean,
): GitCapabilityError {
  const code = error?.code && KEPT_GIT_ERROR_CODES.has(error.code) ? error.code : 'INTERNAL_ERROR'
  const message = firstParty
    ? error?.message || 'Git request failed'
    : code === 'CREDENTIAL_REQUIRED'
      ? 'No workspace-bound Git credential is available for this remote'
      : code === 'USER_CANCELLED' ? 'The user declined the request' : 'Git request failed'
  return new GitCapabilityError(code, message)
}
