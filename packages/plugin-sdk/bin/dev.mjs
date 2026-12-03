// `navide-plugin dev <directory>`: develop a Navide plugin from its folder in
// the running Navide, without packaging or installing it.
//
// The CLI grants nothing and is never the Host. It checks the folder, prints
// what the manifest declares, and hands the folder to Navide through a
// navide://dev link; Navide shows its ordinary Developer Mode consent dialog
// for that folder, and the user approves it in the main window. From then on
// the real Host enforces the manifest exactly as for an installed plugin, and
// Navide's own folder watcher reloads it when its files change.
import { spawnSync } from 'node:child_process'
import { lstatSync, realpathSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'

/** Written last by a build; Navide then reloads only after a newer copy of it. */
export const BUILD_MARKER = '.navide-build-complete'
/** How long the optional status check waits for the folder to load. */
export const STATUS_WAIT_MS = 120_000

/** Longest navide://dev link the App accepts (shared/deepLink MAX_PUBLISH_LINK_LENGTH). */
export const MAX_DEV_LINK_LENGTH = 4096
/** Longest decoded folder path the App accepts (shared/deepLink MAX_PUBLISH_PATH_LENGTH). */
export const MAX_DEV_PATH_LENGTH = 1024

/** The navide://dev link for a folder (the App accepts a local absolute path only). */
export function navideDevLink(directory) {
  const path = realpathSync(resolve(directory))
  if (!lstatSync(path).isDirectory()) throw new Error(`'${directory}' is not a folder`)
  return devLinkFor(path)
}

/** The link for an absolute local path, refused when Navide would not open it. */
export function devLinkFor(path) {
  if (/^[\\/]{2}/.test(path)) throw new Error('a network folder cannot be loaded; copy it to a local disk')
  const link = `navide://dev?path=${encodeURIComponent(path)}`
  // Navide refuses a longer link or path without opening anything, so say so here.
  if (link.length > MAX_DEV_LINK_LENGTH || path.length > MAX_DEV_PATH_LENGTH) {
    throw new Error(
      `the folder path is too long for Navide to open: the link is ${link.length} characters encoded (at most ${MAX_DEV_LINK_LENGTH}) ` +
      `and the path ${path.length} characters (at most ${MAX_DEV_PATH_LENGTH}); move the folder to a shorter path`,
    )
  }
  return link
}

/** What the manifest declares, as lines: shown only, nothing is granted here. */
export function disclosureLines(manifest) {
  const lines = [`${manifest.id}@${manifest.version} declares:`]
  const permissions = manifest.permissions && typeof manifest.permissions === 'object' ? manifest.permissions : {}
  const names = Object.keys(permissions).sort()
  if (names.length === 0) lines.push('  permissions: none')
  for (const name of names) lines.push(`  permission ${name}: ${JSON.stringify(permissions[name])}`)
  lines.push(manifest.backend ? `  backend: ${manifest.backend.entry} (runs in Navide's sandbox after its native backend consent)` : '  backend: none')
  lines.push(
    'Navide asks for your consent to these in its main window. This command grants nothing;',
    'a change to permissions or backend later asks again, a change to other files does not.',
  )
  return lines
}

/** Run the developer's build command once; on success write the build marker. */
export function runBuild(directory, command, spawn = spawnSync) {
  const result = spawn(command, { cwd: directory, shell: true, stdio: 'inherit' })
  if (result.error) throw new Error(`the build command could not start: ${result.error.message}`)
  if (result.status !== 0) throw new Error(`the build command failed (exit ${result.status ?? result.signal})`)
  writeFileSync(join(directory, BUILD_MARKER), `${new Date().toISOString()}\n`)
}

/**
 * The optional status channel: Navide's MCP endpoint with the external
 * credential the user turned on (Settings → MCP), given as NAVIDE_MCP_URL.
 * Loopback http only (127.0.0.1, localhost or [::1]), so the credential never leaves this machine. Returns
 * null when it is not configured.
 */
export function statusEndpoint(env = process.env) {
  const raw = env.NAVIDE_MCP_URL
  if (!raw) return null
  let url
  try {
    url = new URL(raw)
  } catch {
    throw new Error('NAVIDE_MCP_URL is not a URL')
  }
  if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) {
    throw new Error('NAVIDE_MCP_URL must be a loopback http address (127.0.0.1, localhost or [::1]), as Settings → MCP shows')
  }
  if (url.searchParams.get('client') !== 'external' || !url.searchParams.get('t')) {
    throw new Error('NAVIDE_MCP_URL must be the external client URL from Settings → MCP (…?client=external&t=…)')
  }
  return url.toString()
}

/** One plugins_list_installed call; the developer folder entry of `pluginId`, or null. */
export async function loadedDeveloperFolder(endpoint, pluginId, fetchImpl = fetch) {
  const response = await fetchImpl(endpoint, {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json, text/event-stream' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name: 'plugins_list_installed', arguments: {} } }),
  })
  if (!response.ok) throw new Error(`Navide's MCP endpoint answered ${response.status}`)
  const body = await response.json()
  if (body?.error) throw new Error(`Navide's MCP endpoint refused: ${body.error.message ?? 'error'}`)
  const result = body?.result ?? {}
  let out = result.structuredContent
  if (!out && Array.isArray(result.content) && typeof result.content[0]?.text === 'string') {
    try {
      out = JSON.parse(result.content[0].text)
    } catch {
      out = null
    }
  }
  if (out?.ok !== true) throw new Error(`Navide could not list its plugins${out?.error ? `: ${out.error}` : ''}`)
  const items = Array.isArray(out.items) ? out.items : []
  // A third-party entry's strings may arrive fenced; match within them.
  return items.find((item) =>
    typeof item?.id === 'string' && item.id.includes(pluginId) &&
    typeof item?.source === 'string' && item.source.includes('developer-unpacked')) ?? null
}

/** Wait for the folder to show up loaded, printing the outcome. Never throws. */
export async function waitForLoad(endpoint, pluginId, options = {}) {
  const { log = console.log, fetchImpl = fetch, waitMs = STATUS_WAIT_MS, intervalMs = 1000, now = Date.now, sleep } = options
  const pause = sleep ?? ((ms) => new Promise((done) => setTimeout(done, ms)))
  const deadline = now() + waitMs
  for (;;) {
    try {
      const entry = await loadedDeveloperFolder(endpoint, pluginId, fetchImpl)
      if (entry) {
        log(`${pluginId} is loaded from the folder${entry.enabled === false ? ' (disabled)' : ''}. Navide reloads it when its files change.`)
        return true
      }
    } catch (error) {
      log(`Status check unavailable: ${error instanceof Error ? error.message : String(error)}`)
      return false
    }
    if (now() >= deadline) {
      log(`${pluginId} is not loaded yet. Approve it in Navide's main window (Settings → Navide Plugins), or run this command again.`)
      return false
    }
    await pause(intervalMs)
  }
}
