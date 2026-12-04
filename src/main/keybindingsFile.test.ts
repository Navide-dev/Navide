import { lstatSync, mkdtempSync, readdirSync, readFileSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { writeKeybindingsFileAtomic } from './keybindingsFile'

describe('writeKeybindingsFileAtomic', () => {
  it('replaces the file and leaves no temporary file behind', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-'))
    const file = join(dir, 'keybindings.json')
    writeFileSync(file, '[]\n')
    await writeKeybindingsFileAtomic(file, '[{"key":"f9","command":"a.b"}]\n')
    expect(readFileSync(file, 'utf-8')).toBe('[{"key":"f9","command":"a.b"}]\n')
    expect(readdirSync(dir)).toEqual(['keybindings.json'])
  })

  it('writes through a symlinked file and keeps the link', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-'))
    const dotfiles = mkdtempSync(join(tmpdir(), 'kb-dotfiles-'))
    const real = join(dotfiles, 'keybindings.json')
    writeFileSync(real, '[]\n')
    const link = join(dir, 'keybindings.json')
    symlinkSync(real, link)
    await writeKeybindingsFileAtomic(link, '[{"key":"f9","command":"a.b"}]\n')
    expect(lstatSync(link).isSymbolicLink()).toBe(true)
    expect(readFileSync(real, 'utf-8')).toBe('[{"key":"f9","command":"a.b"}]\n')
    expect(readdirSync(dotfiles)).toEqual(['keybindings.json'])
    expect(readdirSync(dir)).toEqual(['keybindings.json'])
  })

  it('creates the file when there is none yet', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-'))
    await writeKeybindingsFileAtomic(join(dir, 'keybindings.json'), '[]\n')
    expect(readFileSync(join(dir, 'keybindings.json'), 'utf-8')).toBe('[]\n')
  })

  it('keeps the previous file whole when the replace fails', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'kb-'))
    // A directory where the file should be: the rename fails after the write.
    const target = join(dir, 'keybindings.json')
    const { mkdirSync } = await import('node:fs')
    mkdirSync(join(target, 'inner'), { recursive: true })
    await expect(writeKeybindingsFileAtomic(target, '[]\n')).rejects.toThrow()
    expect(readdirSync(dir)).toEqual(['keybindings.json'])
    expect(readdirSync(target)).toEqual(['inner'])
  })
})
