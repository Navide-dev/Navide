/** Password-field guard for agent-driven web views.
 *
 * Once the user (or the credential vault) has put a secret into a page, the
 * agent's debugger must not get it back. The Host enforces that below the
 * plugin, on every bridge `cdp` call:
 *
 * - script (`Runtime.evaluate`, `Runtime.callFunctionOn`) is refused while a
 *   password field in the page holds a value: script could read it or send it
 *   anywhere, so nothing short of not running it is safe;
 * - results that can carry field values (script results, DOM snapshots, the
 *   accessibility tree) have every secret seen in the document replaced;
 * - screenshots are taken with those fields drawn as discs, even a field the
 *   page switched to `type=text` for "show password".
 *
 * Fields are found with the Host's own DOMSnapshot, which page script cannot
 * tamper with and which reaches into every shadow root (closed ones too) and
 * every frame of this target. Frames in another process (cross-origin
 * iframes) are out of the agent's debugger too: it only sees this target. */

export const SECRET_MASK = '••••••'
/** Values shorter than this are replaced only where they are a whole string:
 *  replacing every "ab" inside other text would wreck the result. */
const MIN_SUBSTRING_SECRET = 4
const SCAN_TIMEOUT_MS = 1500
const WORLD_NAME = 'navide-secret-guard'
const SECRET_AUTOCOMPLETE = ['current-password', 'new-password']

/** Fields treated as secrets: password inputs, and inputs the page marks as a
 *  password (they keep the mark when "show password" turns them into text). */
export const SECRET_FIELD_SELECTOR = [
  'input[type="password" i]',
  ...SECRET_AUTOCOMPLETE.map(token => `input[autocomplete~="${token}" i]`),
].join(',')

/** Methods whose result may contain a field's value. */
export const SECRET_READ_METHODS: ReadonlySet<string> = new Set([
  'Runtime.evaluate',
  'Runtime.callFunctionOn',
  'DOMSnapshot.captureSnapshot',
  'Accessibility.getFullAXTree',
  'DOM.resolveNode',
])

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

async function timed<T>(promise: Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    return await Promise.race([
      promise,
      new Promise<never>((_resolve, reject) => {
        timer = setTimeout(() => reject(new SecretScanError('secret-scan-timeout')), SCAN_TIMEOUT_MS)
      }),
    ])
  } finally {
    clearTimeout(timer)
  }
}

/** Fields holding a secret: password-like ones, and any field holding a value
 *  already seen in one (the page may have turned a password field into a
 *  text field, without a password `autocomplete`, to show it). */
async function secretFields(send: SendCommand, known: readonly string[]): Promise<SnapshotField[]> {
  const seen = new Set(known)
  const fields = snapshotFields(await send('DOMSnapshot.captureSnapshot', { ...GUARD_SNAPSHOT_PARAMS }))
  return fields.filter(field => field.secret || (field.value !== '' && seen.has(field.value)))
}

/** The current values of every password-like field in this target, `known`
 *  (values seen earlier in this document) included where a field still holds
 *  one. Throws SecretScanError when the page cannot be read in time. */
export async function collectSecrets(send: SendCommand, known: readonly string[] = []): Promise<string[]> {
  return timed((async () => {
    const values = new Set<string>()
    for (const field of await secretFields(send, known)) if (field.value) values.add(field.value)
    return [...values]
  })())
}

const MASK_FUNCTION = `function () {
  const before = [this.style.getPropertyValue('-webkit-text-security'), this.style.getPropertyPriority('-webkit-text-security')]
  this.style.setProperty('-webkit-text-security', 'disc', 'important')
  return before
}`

const UNMASK_FUNCTION = `function (value, priority) {
  if (value) this.style.setProperty('-webkit-text-security', value, priority)
  else this.style.removeProperty('-webkit-text-security')
}`

interface Masked { objectId: string; before: unknown[] }

/** Draw every secret field as discs while `capture` runs. Each field is
 *  reached in an isolated world of its own frame (shadow roots included). */
export async function withFieldsMasked<T>(send: SendCommand, capture: () => Promise<T>, known: readonly string[] = []): Promise<T> {
  const masked: Masked[] = []
  try {
    await timed(maskFields(send, known, masked))
  } catch (error) {
    await unmask(send, masked)
    throw error
  }
  try {
    return await capture()
  } finally {
    await unmask(send, masked)
  }
}

async function maskFields(send: SendCommand, known: readonly string[], masked: Masked[]): Promise<void> {
  const worlds = new Map<string, number | null>()
  for (const field of await secretFields(send, known)) {
    if (!worlds.has(field.frameId)) {
      const world = await send('Page.createIsolatedWorld', { frameId: field.frameId, worldName: WORLD_NAME, grantUniveralAccess: false })
        .catch(() => null)
      const id = isRecord(world) ? world.executionContextId : undefined
      worlds.set(field.frameId, typeof id === 'number' ? id : null)
    }
    const executionContextId = worlds.get(field.frameId)
    if (executionContextId == null) throw new SecretScanError('mask-no-world')
    const resolved = await send('DOM.resolveNode', { backendNodeId: field.backendNodeId, executionContextId })
    const objectId = isRecord(resolved) && isRecord(resolved.object) ? resolved.object.objectId : undefined
    if (typeof objectId !== 'string') throw new SecretScanError('mask-no-node')
    const reply = await send('Runtime.callFunctionOn', { objectId, functionDeclaration: MASK_FUNCTION, returnByValue: true, silent: true })
    const before = isRecord(reply) && isRecord(reply.result) && Array.isArray(reply.result.value) ? reply.result.value : ['', '']
    masked.push({ objectId, before })
  }
}

async function unmask(send: SendCommand, masked: Masked[]): Promise<void> {
  for (const { objectId, before } of masked.splice(0)) {
    await send('Runtime.callFunctionOn', {
      objectId,
      functionDeclaration: UNMASK_FUNCTION,
      arguments: [0, 1].map(index => ({ value: typeof before[index] === 'string' ? before[index] : '' })),
      silent: true,
    }).catch(() => undefined)
    await send('Runtime.releaseObject', { objectId }).catch(() => undefined)
  }
}

function attributeMap(list: unknown): Record<string, string> {
  const attrs: Record<string, string> = {}
  if (!Array.isArray(list)) return attrs
  for (let i = 0; i + 1 < list.length; i += 2) {
    const name = list[i]
    const value = list[i + 1]
    if (typeof name === 'string' && typeof value === 'string') attrs[name.toLowerCase()] = value
  }
  return attrs
}

/** Whether the page point (view coordinates) is on a password-like field:
 *  the node Chromium's own hit test finds there, inside shadow roots and
 *  same-process frames alike. */
export async function pointOnSecretField(send: SendCommand, x: number, y: number): Promise<boolean> {
  return timed((async () => {
    const hit = await send('DOM.getNodeForLocation', {
      x: Math.round(Number.isFinite(x) ? x : 0),
      y: Math.round(Number.isFinite(y) ? y : 0),
      includeUserAgentShadowDOM: false,
      ignorePointerEventsNone: true,
    })
    const backendNodeId = isRecord(hit) ? hit.backendNodeId : undefined
    if (typeof backendNodeId !== 'number') return false
    const described = await send('DOM.describeNode', { backendNodeId })
    const node = isRecord(described) && isRecord(described.node) ? described.node : null
    if (node === null || typeof node.nodeName !== 'string') return false
    return isSecretField(node.nodeName, attributeMap(node.attributes))
  })())
}

/** The focused element, through open shadow roots and same-origin frames:
 *  the frames script the agent ran in the top document can reach. */
const FOCUSED_SECRET = `(() => {
  const selector = ${JSON.stringify(SECRET_FIELD_SELECTOR)}
  let node = document.activeElement
  for (let depth = 0; node && depth < 32; depth += 1) {
    if (node.matches?.(selector)) return true
    if (node.shadowRoot?.activeElement) { node = node.shadowRoot.activeElement; continue }
    if (node.tagName === 'IFRAME' || node.tagName === 'FRAME') {
      let inner = null
      try { inner = node.contentDocument } catch { inner = null }
      if (inner?.activeElement) { node = inner.activeElement; continue }
    }
    return false
  }
  return false
})()`

/** Whether the focused element is a password-like field. */
export async function focusOnSecretField(send: SendCommand): Promise<boolean> {
  return timed((async () => {
    const tree = await send('Page.getFrameTree')
    const frameTree = isRecord(tree) && isRecord(tree.frameTree) ? tree.frameTree : null
    const frameId = frameTree && isRecord(frameTree.frame) ? frameTree.frame.id : undefined
    if (typeof frameId !== 'string') throw new SecretScanError('no-frame')
    const world = await send('Page.createIsolatedWorld', { frameId, worldName: WORLD_NAME, grantUniveralAccess: false })
    const contextId = isRecord(world) ? world.executionContextId : undefined
    if (typeof contextId !== 'number') throw new SecretScanError('no-world')
    const reply = await send('Runtime.evaluate', { expression: FOCUSED_SECRET, contextId, returnByValue: true, silent: true })
    return isRecord(reply) && isRecord(reply.result) && reply.result.value === true
  })())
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
