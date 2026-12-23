import { createHash } from 'node:crypto'
import { chmodSync, closeSync, mkdirSync, openSync, renameSync, rmSync, writeSync } from 'node:fs'
import { join } from 'node:path'
import { catalogGithubUrl, catalogSiteUrl, type CatalogAsset } from '../../shared/releaseCatalog'
import { freeBytesAt, SPACE_MARGIN_BYTES } from './backup'

/**
 * Download one installer and accept it only if its sha512 matches the
 * catalog. The download site goes first and GitHub second; the site failing
 * in any way (404 and 403 for older versions not mirrored yet, a network
 * error, a damaged file) moves on to GitHub. The URLs come from the catalog's
 * own URL builders, never from the entry, so a catalog cannot point a
 * download anywhere else. Nothing is kept unless it verified.
 */

export interface StreamResponse {
  status: number
  contentLength: number | null
  body: AsyncIterable<Uint8Array>
}

export type FetchStream = (url: string, signal?: AbortSignal) => Promise<StreamResponse>

export interface DownloadProgress {
  transferredBytes: number
  totalBytes: number
  source: 'site' | 'github'
}

export type DownloadResult =
  | { ok: true; path: string; source: 'site' | 'github' }
  | { ok: false; failure: 'download-failed' | 'checksum-mismatch' | 'insufficient-space'; message: string; cancelled?: false }
  | { ok: false; cancelled: true; message: string }

class Cancelled extends Error {}

export async function downloadVerifiedInstaller(options: {
  version: string
  asset: CatalogAsset
  destDir: string
  fetchStream: FetchStream
  freeBytes?: (path: string) => number
  onProgress?: (progress: DownloadProgress) => void
  signal?: AbortSignal
}): Promise<DownloadResult> {
  const { version, asset, destDir, fetchStream, signal } = options
  const needed = asset.size + SPACE_MARGIN_BYTES
  const free = (options.freeBytes ?? freeBytesAt)(destDir)
  if (free < needed) {
    return { ok: false, failure: 'insufficient-space', message: `need ${needed} bytes, ${free} free` }
  }

  mkdirSync(destDir, { recursive: true, mode: 0o700 })
  chmodSync(destDir, 0o700)
  const finalPath = join(destDir, asset.fileName)
  const partPath = `${finalPath}.part`
  const sources: Array<{ url: string; source: 'site' | 'github' }> = [
    { url: catalogSiteUrl(version, asset.fileName), source: 'site' },
    { url: catalogGithubUrl(version, asset.fileName), source: 'github' },
  ]
  const problems: string[] = []
  let mismatch = false

  for (const { url, source } of sources) {
    try {
      if (signal?.aborted) throw new Cancelled()
      const response = await fetchStream(url, signal)
      if (response.status !== 200) {
        problems.push(`${url}: HTTP ${response.status}`)
        continue
      }
      const hash = createHash('sha512')
      let transferred = 0
      const fd = openSync(partPath, 'w')
      try {
        for await (const chunk of response.body) {
          if (signal?.aborted) throw new Cancelled()
          // More than the catalog says is already wrong: stop reading now.
          if (transferred + chunk.length > asset.size) {
            transferred += chunk.length
            break
          }
          writeSync(fd, chunk)
          hash.update(chunk)
          transferred += chunk.length
          options.onProgress?.({ transferredBytes: transferred, totalBytes: asset.size, source })
          if (signal?.aborted) throw new Cancelled()
        }
      } finally {
        closeSync(fd)
      }
      if (transferred !== asset.size || hash.digest('base64') !== asset.sha512) {
        mismatch = true
        rmSync(partPath, { force: true })
        problems.push(`${url}: sha512 or size does not match`)
        continue
      }
      renameSync(partPath, finalPath)
      return { ok: true, path: finalPath, source }
    } catch (error) {
      rmSync(partPath, { force: true })
      if (error instanceof Cancelled || signal?.aborted) return { ok: false, cancelled: true, message: 'cancelled' }
      problems.push(`${url}: ${error instanceof Error ? error.message : String(error)}`)
    }
  }
  return {
    ok: false,
    failure: mismatch ? 'checksum-mismatch' : 'download-failed',
    message: problems.join('; '),
  }
}
