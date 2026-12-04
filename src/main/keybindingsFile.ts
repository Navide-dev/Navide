import { randomBytes } from 'node:crypto'
import { realpath, rename, unlink, writeFile } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'

/**
 * Replaces keybindings.json in one step: the content goes to a temporary file
 * beside it, which is then renamed over it. A crash or a full disk mid-write
 * leaves the user's previous file whole instead of a truncated one. A
 * keybindings.json that is a symlink (dotfiles) stays one: the file it points
 * to is the one replaced.
 */
export async function writeKeybindingsFileAtomic(filePath: string, content: string): Promise<void> {
  const target = await realpath(filePath).catch(() => filePath)
  const tmp = join(dirname(target), `.${basename(target)}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`)
  try {
    await writeFile(tmp, content, 'utf-8')
    await rename(tmp, target)
  } catch (error) {
    await unlink(tmp).catch(() => undefined)
    throw error
  }
}
