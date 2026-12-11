/** Read a held (adopted) workspace's project for restore after a relaunch.
 *
 *  The restore loop runs from onMounted, which can be before the backend is
 *  connected, and a cold start keeps the backend busy enough that one peek can
 *  time out. A single failed peek used to skip the workspace outright, so its
 *  panes did not come back at all — not even as placeholders — although its
 *  records were intact on disk. Wait for the backend, then retry. */
export async function peekHeldWorkspace<T>(opts: {
  peek: () => Promise<T | null>
  waitReady: () => Promise<void>
  sleep?: (ms: number) => Promise<void>
  attempts?: number
  delayMs?: number
}): Promise<T | null> {
  const attempts = opts.attempts ?? 3
  const delayMs = opts.delayMs ?? 2000
  const sleep = opts.sleep ?? ((ms: number) => new Promise<void>((r) => setTimeout(r, ms)))
  for (let i = 0; i < attempts; i++) {
    await opts.waitReady()
    const result = await opts.peek()
    if (result !== null) return result
    if (i < attempts - 1) await sleep(delayMs * (i + 1))
  }
  return null
}
