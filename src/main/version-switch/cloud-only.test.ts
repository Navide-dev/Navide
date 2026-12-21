import { describe, expect, it, vi } from 'vitest'
import { isCloudOnlyFile } from './cloud-only'

describe('isCloudOnlyFile', () => {
  it('reads the dataless flag from stat on macOS, never the file', () => {
    const run = vi.fn(() => ({ status: 0, stdout: '40000060\n' }))
    expect(isCloudOnlyFile('/p/.agent-team/navide.db', { platform: 'darwin', run })).toBe(true)
    expect(run).toHaveBeenCalledWith('/usr/bin/stat', ['-f', '%Xf', '/p/.agent-team/navide.db'])
  })

  it('treats a file on disk, an unreadable answer and other platforms as not cloud-only', () => {
    expect(isCloudOnlyFile('/p', { platform: 'darwin', run: () => ({ status: 0, stdout: '0\n' }) })).toBe(false)
    expect(isCloudOnlyFile('/p', { platform: 'darwin', run: () => ({ status: 0, stdout: '20\n' }) })).toBe(false)
    expect(isCloudOnlyFile('/p', { platform: 'darwin', run: () => ({ status: 1, stdout: '' }) })).toBe(false)
    expect(isCloudOnlyFile('/p', { platform: 'darwin', run: () => ({ status: 0, stdout: 'garbage' }) })).toBe(false)
    const run = vi.fn(() => ({ status: 0, stdout: '40000000' }))
    expect(isCloudOnlyFile('/p', { platform: 'win32', run })).toBe(false)
    expect(run).not.toHaveBeenCalled()
  })
})
