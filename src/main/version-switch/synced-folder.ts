import { posix, win32 } from 'node:path'

/**
 * Whether a path sits in a folder a cloud service syncs (iCloud Drive and its
 * Desktop & Documents option, OneDrive, Dropbox, Google Drive). Used only to
 * warn: backups would be uploaded along with the folder.
 */
export function isInSyncedFolder(
  path: string,
  context: {
    platform: NodeJS.Platform
    home: string
    env: Record<string, string | undefined>
    exists: (path: string) => boolean
  },
): boolean {
  const p = context.platform === 'win32' ? win32 : posix
  const { home, env } = context
  const roots: string[] = [p.join(home, 'Dropbox'), p.join(home, 'Google Drive')]
  if (context.platform === 'darwin') {
    roots.push(p.join(home, 'Library', 'Mobile Documents'), p.join(home, 'Library', 'CloudStorage'))
    // iCloud's "Desktop & Documents Folders" option syncs these two in place.
    if (context.exists(p.join(home, 'Library', 'Mobile Documents', 'com~apple~CloudDocs', 'Desktop'))) {
      roots.push(p.join(home, 'Desktop'), p.join(home, 'Documents'))
    }
  }
  if (context.platform === 'win32') {
    for (const key of ['OneDrive', 'OneDriveConsumer', 'OneDriveCommercial']) {
      if (env[key]) roots.push(env[key] as string)
    }
  }
  const norm = (value: string): string => {
    const resolved = p.resolve(value)
    return context.platform === 'linux' ? resolved : resolved.toLowerCase()
  }
  const target = norm(path)
  return roots.some((root) => {
    const r = norm(root)
    return target === r || target.startsWith(r + p.sep)
  })
}
