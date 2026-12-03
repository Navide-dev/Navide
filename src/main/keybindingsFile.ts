import { randomBytes } from 'node:crypto'
import { rename, unlink, writeFile } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'

/**
 * Replaces keybindings.json in one step: the content goes to a temporary file
 * beside it, which is then renamed over it. A crash or a full disk mid-write
 * leaves the user's previous file whole instead of a truncated one.
 */
export async function writeKeybindingsFileAtomic(filePath: string, content: string): Promise<void> {
  const tmp = join(dirname(filePath), `.${basename(filePath)}.${process.pid}.${randomBytes(4).toString('hex')}.tmp`)
  try {
    await writeFile(tmp, content, 'utf-8')
    await rename(tmp, filePath)
  } catch (error) {
    await unlink(tmp).catch(() => undefined)
    throw error
  }
}
