/** Sign-in fields of agent-driven web views, for the credential vault: the
 * Host finds them with its own DOMSnapshot, which page script cannot tamper
 * with and which reaches into every shadow root (closed ones too) and every
 * frame of this target, and types into them through an isolated world. */

const WORLD_NAME = 'navide-secret-guard'
const SECRET_AUTOCOMPLETE = ['current-password', 'new-password']

/** The Host's DOMSnapshot params (no styles: only nodes, attributes, values). */
export const GUARD_SNAPSHOT_PARAMS: Readonly<Record<string, unknown>> = Object.freeze({
  computedStyles: [],
  includePaintOrder: false,
  includeDOMRects: false,
})

export type SendCommand = (method: string, params?: Record<string, unknown>) => Promise<unknown>

export class SecretScanError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'SecretScanError'
  }
}

/** Whether an element (by name and attributes) is a password-like field. */
export function isSecretField(nodeName: string, attributes: Readonly<Record<string, string>>): boolean {
  if (nodeName.toUpperCase() !== 'INPUT') return false
  if ((attributes.type ?? '').trim().toLowerCase() === 'password') return true
  const tokens = (attributes.autocomplete ?? '').toLowerCase().split(/\s+/)
  return SECRET_AUTOCOMPLETE.some(token => tokens.includes(token))
}

export interface SnapshotField {
  frameId: string
  /** The URL of the document the field is in. */
  documentUrl: string
  backendNodeId: number
  nodeName: string
  /** Lower-cased attributes (name -> value). */
  attributes: Record<string, string>
  secret: boolean
  value: string
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function numbers(value: unknown): number[] {
  return Array.isArray(value) ? value.map(item => (typeof item === 'number' ? item : -1)) : []
}

/** Every input and textarea of a DOMSnapshot, with its value. */
export function snapshotFields(snapshot: unknown): SnapshotField[] {
  if (!isRecord(snapshot) || !Array.isArray(snapshot.documents) || !Array.isArray(snapshot.strings)) return []
  const strings = snapshot.strings.map(item => (typeof item === 'string' ? item : ''))
  const str = (index: number): string => strings[index] ?? ''
  const fields: SnapshotField[] = []
  for (const document of snapshot.documents) {
    if (!isRecord(document) || !isRecord(document.nodes)) continue
    const nodes = document.nodes
    const names = numbers(nodes.nodeName)
    const ids = numbers(nodes.backendNodeId)
    const attributes = Array.isArray(nodes.attributes) ? nodes.attributes : []
    const values = new Map<number, string>()
    if (isRecord(nodes.inputValue)) {
      const at = numbers(nodes.inputValue.index)
      const value = numbers(nodes.inputValue.value)
      at.forEach((node, index) => values.set(node, str(value[index] ?? -1)))
    }
    const frameId = typeof document.frameId === 'number' ? str(document.frameId) : ''
    const documentUrl = typeof document.documentURL === 'number' ? str(document.documentURL) : ''
    names.forEach((nameIndex, node) => {
      const name = str(nameIndex).toUpperCase()
      if (name !== 'INPUT' && name !== 'TEXTAREA') return
      const pairs = numbers(attributes[node])
      const attrs: Record<string, string> = {}
      for (let i = 0; i + 1 < pairs.length; i += 2) attrs[str(pairs[i]).toLowerCase()] = str(pairs[i + 1])
      fields.push({
        frameId, documentUrl, backendNodeId: ids[node] ?? -1, nodeName: name, attributes: attrs,
        secret: isSecretField(name, attrs), value: values.get(node) ?? '',
      })
    })
  }
  return fields
}

const USERNAME_TYPES = new Set(['', 'text', 'email', 'tel'])

function autocompleteTokens(field: SnapshotField): string[] {
  return (field.attributes.autocomplete ?? '').toLowerCase().split(/\s+/).filter(Boolean)
}

function inputType(field: SnapshotField): string {
  return (field.attributes.type ?? '').trim().toLowerCase()
}

/** The sign-in fields to fill on a page whose documents are `fields` (in
 *  document order), only in documents of exactly `origin`: the password field
 *  (a sign-in one before a new-password one), and the user name field before
 *  it in the same document, when there is one. Null without a password field. */
export function signInFields(fields: readonly SnapshotField[], origin: string): { username: SnapshotField | null; password: SnapshotField } | null {
  const sameOrigin = (field: SnapshotField): boolean => {
    try {
      return new URL(field.documentUrl).origin === origin
    } catch {
      return false
    }
  }
  const usable = fields.filter(field => sameOrigin(field) && field.nodeName === 'INPUT'
    && field.attributes.disabled === undefined && field.attributes.readonly === undefined)
  const passwords = usable.filter(field => inputType(field) === 'password')
  const password = passwords.find(field => !autocompleteTokens(field).includes('new-password')) ?? passwords[0]
  if (!password) return null
  const before = usable.slice(0, usable.indexOf(password))
    .filter(field => field.frameId === password.frameId && USERNAME_TYPES.has(inputType(field)))
  const named = [...before].reverse().find(field => autocompleteTokens(field).some(token => token === 'username' || token === 'email'))
  const username = named ?? before.at(-1) ?? null
  return { username, password }
}

/** Put `text` into one field over the Host's own CDP session: the field is
 *  focused and selected in an isolated world, then the text goes in as an
 *  insertion, so page script never receives it as a string from the Host. */
export async function typeIntoField(send: SendCommand, field: SnapshotField, text: string): Promise<void> {
  const world = await send('Page.createIsolatedWorld', { frameId: field.frameId, worldName: WORLD_NAME, grantUniveralAccess: false })
  const executionContextId = isRecord(world) ? world.executionContextId : undefined
  if (typeof executionContextId !== 'number') throw new SecretScanError('fill-no-world')
  const resolved = await send('DOM.resolveNode', { backendNodeId: field.backendNodeId, executionContextId })
  const objectId = isRecord(resolved) && isRecord(resolved.object) ? resolved.object.objectId : undefined
  if (typeof objectId !== 'string') throw new SecretScanError('fill-no-node')
  try {
    // Input.insertText goes to whatever has focus: type only once the field
    // itself holds it.
    const focused = await send('Runtime.callFunctionOn', {
      objectId,
      functionDeclaration: 'function () { this.focus(); if (typeof this.select === "function") this.select(); ' +
        'return this.isConnected && !this.disabled && !this.readOnly && this.getRootNode().activeElement === this }',
      returnByValue: true,
      silent: true,
    })
    if (!isRecord(focused) || !isRecord(focused.result) || focused.result.value !== true) throw new SecretScanError('fill-not-focused')
    await send('Input.insertText', { text })
  } finally {
    await send('Runtime.releaseObject', { objectId }).catch(() => undefined)
  }
}
