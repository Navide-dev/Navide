import { readFileSync, renameSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import {
  parseReleaseCatalog,
  RELEASE_CATALOG_GITHUB_URL,
  RELEASE_CATALOG_URL,
  type CatalogListResult,
  type ReleaseCatalog,
} from '../../shared/releaseCatalog'

/**
 * Where the version list comes from: the download site, then GitHub, then the
 * last list read successfully. NAVIDE_RELEASE_CATALOG_URL replaces both live
 * sources (a local test catalog, file:// or https://), is never cached, and
 * changes nothing else: the parser still drops any installer that is not at
 * its official address.
 */

export type FetchText = (url: string) => Promise<{ status: number; body: string }>

export type LoadedCatalog = Omit<CatalogListResult, 'currentVersion' | 'platform'>

async function readSource(url: string, fetchText: FetchText): Promise<ReleaseCatalog | string> {
  let body: string
  try {
    if (url.startsWith('file://')) {
      body = readFileSync(fileURLToPath(url), 'utf-8')
    } else {
      const response = await fetchText(url)
      if (response.status !== 200) return `HTTP ${response.status}`
      body = response.body
    }
  } catch (error) {
    return error instanceof Error ? error.message : String(error)
  }
  const parsed = parseReleaseCatalog(body)
  return parsed.ok ? parsed.catalog : `${parsed.error}: ${parsed.detail}`
}

function readCache(cachePath: string): ReleaseCatalog | null {
  try {
    const parsed = parseReleaseCatalog(readFileSync(cachePath, 'utf-8'))
    return parsed.ok ? parsed.catalog : null
  } catch {
    return null
  }
}

function writeCache(cachePath: string, catalog: ReleaseCatalog): void {
  try {
    const tmp = `${cachePath}.tmp`
    writeFileSync(tmp, JSON.stringify(catalog))
    renameSync(tmp, cachePath)
  } catch {
    // The cache is a convenience; a list that was read is still good.
  }
}

export async function loadReleaseCatalog(options: {
  env: Record<string, string | undefined>
  fetchText: FetchText
  cachePath: string
}): Promise<LoadedCatalog> {
  const override = options.env.NAVIDE_RELEASE_CATALOG_URL
  if (override && !/^(https|file):\/\//i.test(override)) {
    return { ok: false, error: 'network', message: 'NAVIDE_RELEASE_CATALOG_URL must be an https:// or file:// URL' }
  }
  const sources: Array<{ url: string; source: 'site' | 'github' }> = override
    ? [{ url: override, source: 'site' }]
    : [
        { url: RELEASE_CATALOG_URL, source: 'site' },
        { url: RELEASE_CATALOG_GITHUB_URL, source: 'github' },
      ]
  const problems: string[] = []
  for (const { url, source } of sources) {
    const result = await readSource(url, options.fetchText)
    if (typeof result !== 'string') {
      // A test list must never stand in for the real one later.
      if (!override) writeCache(options.cachePath, result)
      return { ok: true, catalog: result, source }
    }
    problems.push(`${url}: ${result}`)
  }
  const message = problems.join('; ')
  const cached = readCache(options.cachePath)
  if (cached) return { ok: true, catalog: cached, source: 'cache', error: 'network', message }
  return { ok: false, error: 'network', message }
}
