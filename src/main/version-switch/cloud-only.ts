import { spawnSync } from 'node:child_process'

/** macOS st_flags bit for a file whose content is only in the cloud (File Provider). */
export const SF_DATALESS = 0x40000000

export type RunStat = (cmd: string, args: string[]) => { status: number | null; stdout: string }

const runStat: RunStat = (cmd, args) => {
  const r = spawnSync(cmd, args, { encoding: 'utf-8', timeout: 5000 })
  return { status: r.status, stdout: r.stdout ?? '' }
}

/**
 * Whether a file's content is only in the cloud (iCloud Drive, Google Drive,
 * OneDrive and the like on macOS), so reading it would download it. Only the
 * file's flags are read, which never starts a download. Anything else, or an
 * answer that cannot be read, counts as a file on disk.
 */
export function isCloudOnlyFile(
  path: string,
  options: { platform?: NodeJS.Platform; run?: RunStat } = {},
): boolean {
  if ((options.platform ?? process.platform) !== 'darwin') return false
  const result = (options.run ?? runStat)('/usr/bin/stat', ['-f', '%Xf', path])
  if (result.status !== 0) return false
  const text = result.stdout.trim()
  if (!/^[0-9a-f]+$/i.test(text)) return false
  return (Number.parseInt(text, 16) & SF_DATALESS) !== 0
}
