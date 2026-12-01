import { spawn } from 'node:child_process'
import { readFileSync, writeFileSync } from 'node:fs'

// Windows only. Defender checks each native file of the backend the first time
// it is mapped, and the backend's imports map them one after another: the
// first start after an install or update waited ~34s for that on a VM. The
// installer already starts the backend's --prewarm mode in the background;
// this covers a first start that comes before it finished (or without it),
// by running it alongside the backend once per app version. It maps the files
// several at a time and runs nothing of theirs (see backend/.../prewarm.py).
// Never waited on, and any failure is ignored: it only ever saves time.

/** Starts `<backend> --prewarm` detached unless this version already did; true when started. */
export function prewarmBackendOnce(
  binaryPath: string,
  markerPath: string,
  version: string,
  spawnFn: typeof spawn = spawn
): boolean {
  try {
    if (readFileSync(markerPath, 'utf8').trim() === version) return false
  } catch {
    // No marker yet: a first start.
  }
  try {
    const child = spawnFn(binaryPath, ['--prewarm'], { detached: true, stdio: 'ignore', windowsHide: true })
    child.on('error', () => {})
    child.unref()
    writeFileSync(markerPath, version)
    return true
  } catch {
    return false
  }
}
