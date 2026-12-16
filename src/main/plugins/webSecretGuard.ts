/** Sign-in fields of agent-driven web views, for the credential vault: the
 * Host finds them with its own DOMSnapshot, which page script cannot tamper
 * with and which reaches into every shadow root (closed ones too) and every
 * frame of this target, and types into them through an isolated world. */

const WORLD_NAME = 'navide-secret-guard'
const SECRET_AUTOCOMPLETE = ['current-password', 'new-password']

export const SECRET_MASK = '••••••'
/** Values shorter than this are replaced only where they are a whole string:
 *  replacing every "ab" inside other text would wreck the result. */
const MIN_SUBSTRING_SECRET = 4

/** Methods that run script in the page. */
export const SECRET_SCRIPT_METHODS: ReadonlySet<string> = new Set([
  'Runtime.evaluate',
  'Runtime.callFunctionOn',
])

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

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/** `value` with every secret replaced by SECRET_MASK, deep through arrays and
 *  objects (keys included). */
export function redactSecrets<T>(value: T, secrets: readonly string[]): T {
  if (secrets.length === 0) return value
  const whole = new Set(secrets)
  const long = secrets.filter(secret => secret.length >= MIN_SUBSTRING_SECRET)
    .sort((a, b) => b.length - a.length)
    .map(escapeRegExp)
  const pattern = long.length === 0 ? null : new RegExp(long.join('|'), 'g')
  const text = (input: string): string => {
    if (whole.has(input)) return SECRET_MASK
    return pattern === null ? input : input.replace(pattern, SECRET_MASK)
  }
  const walk = (node: unknown): unknown => {
    if (typeof node === 'string') return text(node)
    if (Array.isArray(node)) return node.map(walk)
    if (typeof node === 'object' && node !== null) {
      const out: Record<string, unknown> = {}
      for (const [key, child] of Object.entries(node)) out[text(key)] = walk(child)
      return out
    }
    return node
  }
  return walk(value) as T
}

/** Whether any field still holds one of `values`. */
export function holdsAny(fields: readonly SnapshotField[], values: ReadonlySet<string>): boolean {
  return fields.some(field => field.value !== '' && values.has(field.value))
}

const CLEAR_FUNCTION = 'function () { this.value = ""; ' +
  'this.dispatchEvent(new Event("input", { bubbles: true })); ' +
  'this.dispatchEvent(new Event("change", { bubbles: true })) }'

/** Empty every password-like field that holds a value, over the Host's own
 *  CDP session: each field is reached in an isolated world of its frame, and
 *  input/change events tell the page its value changed. Returns how many
 *  fields were emptied; throws SecretScanError when one cannot be reached. */
export async function clearSecretFields(send: SendCommand, fields: readonly SnapshotField[]): Promise<number> {
  const filled = fields.filter(field => field.secret && field.value !== '')
  const worlds = new Map<string, number>()
  for (const field of filled) {
    let executionContextId = worlds.get(field.frameId)
    if (executionContextId === undefined) {
      const world = await send('Page.createIsolatedWorld', { frameId: field.frameId, worldName: WORLD_NAME, grantUniveralAccess: false })
      const id = isRecord(world) ? world.executionContextId : undefined
      if (typeof id !== 'number') throw new SecretScanError('clear-no-world')
      executionContextId = id
      worlds.set(field.frameId, id)
    }
    const resolved = await send('DOM.resolveNode', { backendNodeId: field.backendNodeId, executionContextId })
    const objectId = isRecord(resolved) && isRecord(resolved.object) ? resolved.object.objectId : undefined
    if (typeof objectId !== 'string') throw new SecretScanError('clear-no-node')
    try {
      await send('Runtime.callFunctionOn', { objectId, functionDeclaration: CLEAR_FUNCTION, silent: true })
    } finally {
      await send('Runtime.releaseObject', { objectId }).catch(() => undefined)
    }
  }
  return filled.length
}
