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

/** The value attribute, inputValue and textValue of every password-like
 *  field, and of every node in `filledNodes`, in a DOMSnapshot, replaced by
 *  SECRET_MASK, and the node value, input value and text value of every node
 *  under one (the text a field draws lives in its shadow tree). Chosen by
 *  field, not by comparing text, so a value the page rewrote is masked too. */
export function maskSnapshotSecrets(snapshot: unknown, filledNodes: ReadonlySet<number>): unknown {
  if (!isRecord(snapshot) || !Array.isArray(snapshot.documents) || !Array.isArray(snapshot.strings)) return snapshot
  const strings: unknown[] = [...snapshot.strings]
  const str = (index: number): string => (typeof strings[index] === 'string' ? strings[index] as string : '')
  let maskIndex = -1
  const mask = (): number => {
    if (maskIndex < 0) {
      maskIndex = strings.length
      strings.push(SECRET_MASK)
    }
    return maskIndex
  }
  const documents = snapshot.documents.map((document: unknown) => {
    if (!isRecord(document) || !isRecord(document.nodes)) return document
    const nodes = document.nodes
    const ids = numbers(nodes.backendNodeId)
    const attributes = Array.isArray(nodes.attributes) ? nodes.attributes : []
    const secret = new Set<number>()
    numbers(nodes.nodeName).forEach((nameIndex, node) => {
      const pairs = numbers(attributes[node])
      const attrs: Record<string, string> = {}
      for (let i = 0; i + 1 < pairs.length; i += 2) attrs[str(pairs[i]).toLowerCase()] = str(pairs[i + 1])
      if (filledNodes.has(ids[node] ?? -1) || isSecretField(str(nameIndex), attrs)) secret.add(node)
    })
    if (secret.size === 0) return document
    const parents = numbers(nodes.parentIndex)
    const under = new Map<number, boolean>()
    // A loop, not recursion: a page can nest nodes deeper than the stack.
    const inSecret = (start: number): boolean => {
      const chain: number[] = []
      const seen = new Set<number>()
      let node = start
      let result = false
      while (node >= 0) {
        const known = under.get(node)
        if (known !== undefined) { result = known; break }
        if (secret.has(node)) { result = true; break }
        if (seen.has(node)) break
        seen.add(node)
        chain.push(node)
        node = parents[node] ?? -1
      }
      for (const visited of chain) under.set(visited, result)
      return result
    }
    const masked: Record<string, unknown> = { ...nodes }
    for (const key of ['inputValue', 'textValue']) {
      const rare = nodes[key]
      if (!isRecord(rare) || !Array.isArray(rare.value)) continue
      const at = numbers(rare.index)
      masked[key] = { ...rare, value: rare.value.map((value, i) => (inSecret(at[i] ?? -1) ? mask() : value)) }
    }
    if (Array.isArray(nodes.nodeValue)) {
      masked.nodeValue = nodes.nodeValue.map((value: unknown, node: number) =>
        (!secret.has(node) && inSecret(node) && typeof value === 'number' && value >= 0 ? mask() : value))
    }
    // The layout tree draws the same text again: layout.text per layout node,
    // and text boxes cut from it (their offsets point into the masked text).
    const layout = document.layout
    let maskedLayout: Record<string, unknown> | null = null
    if (isRecord(layout) && Array.isArray(layout.text)) {
      const owners = numbers(layout.nodeIndex)
      maskedLayout = {
        ...layout,
        text: layout.text.map((value: unknown, i: number) =>
          (typeof value === 'number' && value >= 0 && inSecret(owners[i] ?? -1) ? mask() : value)),
      }
    }
    if (Array.isArray(nodes.attributes)) {
      masked.attributes = nodes.attributes.map((pairs: unknown, node: number) => {
        if (!secret.has(node) || !Array.isArray(pairs)) return pairs
        const indexes = numbers(pairs)
        return pairs.map((value, i) => (i % 2 === 1 && str(indexes[i - 1] ?? -1).toLowerCase() === 'value' ? mask() : value))
      })
    }
    return { ...document, nodes: masked, ...(maskedLayout === null ? {} : { layout: maskedLayout }) }
  })
  return { ...snapshot, strings, documents }
}

/** The backend node ids of every password-like field and filled node. */
export function secretNodeIds(fields: readonly SnapshotField[], filledNodes: ReadonlySet<number>): Set<number> {
  return new Set(fields.filter(field => field.secret || filledNodes.has(field.backendNodeId)).map(field => field.backendNodeId))
}

/** An accessibility tree with the value of every node in `nodeIds` replaced
 *  by SECRET_MASK, and the name and value of every node under one (a text
 *  field's static text child carries its value as a name). */
export function maskAxSecrets(tree: unknown, nodeIds: ReadonlySet<number>): unknown {
  if (!isRecord(tree) || !Array.isArray(tree.nodes)) return tree
  const nodes = tree.nodes
  const byId = new Map<string, Record<string, unknown>>()
  for (const node of nodes) if (isRecord(node) && typeof node.nodeId === 'string') byId.set(node.nodeId, node)
  const field = new Set<unknown>()
  const below = new Set<unknown>()
  // A loop, not recursion: a page can nest nodes deeper than the stack.
  const visit = (start: Record<string, unknown>): void => {
    const stack = [start]
    while (stack.length > 0) {
      const node = stack.pop()!
      if (!Array.isArray(node.childIds)) continue
      for (const id of node.childIds) {
        const child = typeof id === 'string' ? byId.get(id) : undefined
        if (child === undefined || below.has(child)) continue
        below.add(child)
        stack.push(child)
      }
    }
  }
  for (const node of nodes) {
    if (!isRecord(node) || typeof node.backendDOMNodeId !== 'number' || !nodeIds.has(node.backendDOMNodeId)) continue
    field.add(node)
    visit(node)
  }
  const masked = (property: unknown): unknown => (isRecord(property) ? { ...property, value: SECRET_MASK } : property)
  return {
    ...tree,
    nodes: nodes.map((node: unknown) => {
      if (!isRecord(node)) return node
      if (below.has(node)) {
        return { ...node, ...('name' in node ? { name: masked(node.name) } : {}), ...('value' in node ? { value: masked(node.value) } : {}) }
      }
      return field.has(node) && isRecord(node.value) ? { ...node, value: masked(node.value) } : node
    }),
  }
}
