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
 *   accessibility tree) have every current password value replaced;
 * - screenshots are taken with password-like fields drawn as discs, even a
 *   field the page switched to `type=text` for "show password".
 *
 * Fields are read in an isolated world per frame, where the page cannot
 * replace the DOM getters. Frames in another process (cross-origin iframes)
 * are out of the agent's reach too: its debugger only sees this target. */

export const SECRET_MASK = '••••••'
/** Values shorter than this are replaced only where they are a whole string:
 *  replacing every "ab" inside other text would wreck the result. */
const MIN_SUBSTRING_SECRET = 4
const SCAN_TIMEOUT_MS = 1500
const WORLD_NAME = 'navide-secret-guard'

/** Fields treated as secrets: password inputs, and inputs the page marks as a
 *  password (they keep the mark when "show password" turns them into text). */
export const SECRET_FIELD_SELECTOR = [
  'input[type="password" i]',
  'input[autocomplete~="current-password" i]',
  'input[autocomplete~="new-password" i]',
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

export type SendCommand = (method: string, params?: Record<string, unknown>) => Promise<unknown>

export class SecretScanError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'SecretScanError'
  }
}

const COLLECT = `(() => {
  const out = []
  for (const field of document.querySelectorAll(${JSON.stringify(SECRET_FIELD_SELECTOR)})) {
    if (typeof field.value === 'string' && field.value.length > 0) out.push(field.value)
  }
  return out
})()`

const MASK = `(() => {
  const masked = []
  for (const field of document.querySelectorAll(${JSON.stringify(SECRET_FIELD_SELECTOR)})) {
    masked.push([field, field.style.getPropertyValue('-webkit-text-security'), field.style.getPropertyPriority('-webkit-text-security')])
    field.style.setProperty('-webkit-text-security', 'disc', 'important')
  }
  globalThis.__navideMasked = masked
  return masked.length
})()`

const UNMASK = `(() => {
  for (const [field, value, priority] of globalThis.__navideMasked ?? []) {
    if (value) field.style.setProperty('-webkit-text-security', value, priority)
    else field.style.removeProperty('-webkit-text-security')
  }
  globalThis.__navideMasked = []
  return true
})()`

function frameIds(tree: unknown): string[] {
  const ids: string[] = []
  const walk = (node: unknown): void => {
    if (typeof node !== 'object' || node === null) return
    const frame = (node as { frame?: { id?: unknown } }).frame
    if (typeof frame?.id === 'string') ids.push(frame.id)
    const children = (node as { childFrames?: unknown }).childFrames
    if (Array.isArray(children)) children.forEach(walk)
  }
  walk((tree as { frameTree?: unknown } | null)?.frameTree)
  return ids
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

/** One isolated-world context per frame of this target. */
async function isolatedContexts(send: SendCommand): Promise<number[]> {
  const ids = frameIds(await send('Page.getFrameTree'))
  const contexts: number[] = []
  for (const frameId of ids) {
    try {
      const world = await send('Page.createIsolatedWorld', { frameId, worldName: WORLD_NAME, grantUniveralAccess: false })
      const id = (world as { executionContextId?: unknown } | null)?.executionContextId
      if (typeof id === 'number') contexts.push(id)
    } catch {
      // A frame that went away between the tree and the world has no fields.
    }
  }
  return contexts
}

async function evaluateIn(send: SendCommand, contextId: number, expression: string): Promise<unknown> {
  const reply = await send('Runtime.evaluate', { expression, contextId, returnByValue: true, silent: true })
  return (reply as { result?: { value?: unknown } } | null)?.result?.value
}

/** The current values of every password-like field in this target's frames.
 *  Throws SecretScanError when the page cannot be read in time. */
export async function collectSecrets(send: SendCommand): Promise<string[]> {
  return timed((async () => {
    const values = new Set<string>()
    for (const contextId of await isolatedContexts(send)) {
      try {
        const found = await evaluateIn(send, contextId, COLLECT)
        if (Array.isArray(found)) for (const value of found) if (typeof value === 'string' && value) values.add(value)
      } catch {
        // A context destroyed by a navigation holds no fields any more.
      }
    }
    return [...values]
  })())
}

/** Draw every password-like field as discs while `capture` runs. */
export async function withFieldsMasked<T>(send: SendCommand, capture: () => Promise<T>): Promise<T> {
  const contexts = await timed(isolatedContexts(send))
  const masked: number[] = []
  for (const contextId of contexts) {
    try {
      await evaluateIn(send, contextId, MASK)
      masked.push(contextId)
    } catch {
      /* A context destroyed by a navigation draws nothing. */
    }
  }
  try {
    return await capture()
  } finally {
    for (const contextId of masked) await evaluateIn(send, contextId, UNMASK).catch(() => undefined)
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
