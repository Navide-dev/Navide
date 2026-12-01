import { spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { compareVersions, elfGlibc, machoMinos, peVersion, scanTree } from '../../scripts/check-platform-floor.mjs'

const script = resolve('scripts/check-platform-floor.mjs')
const roots: string[] = []
afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

const reader = (buf: Buffer) => (offset: number, length: number) => buf.subarray(offset, offset + length)
const packed = (major: number, minor: number) => (major << 16) | (minor << 8)

// A thin 64-bit Mach-O carrying the given load commands.
function macho(cmds: Buffer[]): Buffer {
  const body = Buffer.concat(cmds)
  const header = Buffer.alloc(32)
  header.writeUInt32LE(0xfeedfacf, 0)
  header.writeUInt32LE(cmds.length, 16)
  header.writeUInt32LE(body.length, 20)
  return Buffer.concat([header, body, Buffer.alloc(32)])
}

function buildVersion(platform: number, minos: number): Buffer {
  const cmd = Buffer.alloc(24)
  cmd.writeUInt32LE(0x32, 0)
  cmd.writeUInt32LE(24, 4)
  cmd.writeUInt32LE(platform, 8)
  cmd.writeUInt32LE(minos, 12)
  return cmd
}

function versionMin(version: number): Buffer {
  const cmd = Buffer.alloc(16)
  cmd.writeUInt32LE(0x24, 0)
  cmd.writeUInt32LE(16, 4)
  cmd.writeUInt32LE(version, 8)
  return cmd
}

function fat(slices: Buffer[]): Buffer {
  const header = Buffer.alloc(8 + slices.length * 20)
  header.writeUInt32BE(0xcafebabe, 0)
  header.writeUInt32BE(slices.length, 4)
  let offset = header.length
  slices.forEach((slice, i) => {
    header.writeUInt32BE(offset, 8 + i * 20 + 8)
    header.writeUInt32BE(slice.length, 8 + i * 20 + 12)
    offset += slice.length
  })
  return Buffer.concat([header, ...slices])
}

// A 64-bit little-endian ELF whose only sections are .gnu.version_r and the
// string table it points at, needing `versions` from each listed library.
function elf(needs: Record<string, string[]>): Buffer {
  const names: string[] = ['']
  const nameOffset = (s: string) => {
    let at = 0
    for (const n of names) {
      if (n === s) return at
      at += n.length + 1
    }
    names.push(s)
    return at
  }
  const entries: Buffer[] = []
  const libs = Object.entries(needs)
  libs.forEach(([lib, versions], li) => {
    const need = Buffer.alloc(16)
    need.writeUInt16LE(1, 0)
    need.writeUInt16LE(versions.length, 2)
    need.writeUInt32LE(nameOffset(lib), 4)
    need.writeUInt32LE(16, 8)
    need.writeUInt32LE(li === libs.length - 1 ? 0 : 16 + versions.length * 16, 12)
    entries.push(need)
    versions.forEach((v, vi) => {
      const aux = Buffer.alloc(16)
      aux.writeUInt32LE(nameOffset(v), 8)
      aux.writeUInt32LE(vi === versions.length - 1 ? 0 : 16, 12)
      entries.push(aux)
    })
  })
  const verneed = Buffer.concat(entries)
  const strtab = Buffer.from(names.join('\0') + '\0', 'latin1')
  const header = Buffer.alloc(64)
  header.writeUInt32BE(0x7f454c46, 0)
  header[4] = 2
  header[5] = 1
  const verneedAt = 64
  const strtabAt = verneedAt + verneed.length
  const shoff = strtabAt + strtab.length
  header.writeBigUInt64LE(BigInt(shoff), 0x28)
  header.writeUInt16LE(64, 0x3a)
  header.writeUInt16LE(3, 0x3c)
  const sections = Buffer.alloc(64 * 3)
  const section = (i: number, type: number, offset: number, size: number, link: number) => {
    sections.writeUInt32LE(type, i * 64 + 4)
    sections.writeBigUInt64LE(BigInt(offset), i * 64 + 24)
    sections.writeBigUInt64LE(BigInt(size), i * 64 + 32)
    sections.writeUInt32LE(link, i * 64 + 40)
  }
  section(1, 0x6ffffffe, verneedAt, verneed.length, 2)
  section(2, 3, strtabAt, strtab.length, 0)
  return Buffer.concat([header, verneed, strtab, sections])
}

function pe(os: [number, number], subsystem: [number, number]): Buffer {
  const buf = Buffer.alloc(0x200)
  buf.writeUInt16LE(0x5a4d, 0)
  buf.writeUInt32LE(0x80, 0x3c)
  buf.writeUInt32LE(0x00004550, 0x80)
  const opt = 0x80 + 24
  buf.writeUInt16LE(0x20b, opt)
  buf.writeUInt16LE(os[0], opt + 40)
  buf.writeUInt16LE(os[1], opt + 42)
  buf.writeUInt16LE(subsystem[0], opt + 48)
  buf.writeUInt16LE(subsystem[1], opt + 50)
  return buf
}

describe('version parsing', () => {
  it('reads macOS minos from LC_BUILD_VERSION and LC_VERSION_MIN_MACOSX, ignoring other platforms', () => {
    expect(machoMinos(reader(macho([buildVersion(1, packed(13, 0))])))).toEqual([13, 0, 0])
    expect(machoMinos(reader(macho([versionMin(packed(11, 3))])))).toEqual([11, 3, 0])
    // platform 2 is iOS: not a macOS requirement.
    expect(machoMinos(reader(macho([buildVersion(2, packed(17, 0))])))).toBeNull()
  })

  it('takes the newest slice of a universal binary', () => {
    const universal = fat([macho([buildVersion(1, packed(11, 0))]), macho([buildVersion(1, packed(14, 2))])])
    expect(machoMinos(reader(universal))).toEqual([14, 2, 0])
  })

  it('reads the highest GLIBC version an ELF needs, across libraries', () => {
    const file = elf({ 'libc.so.6': ['GLIBC_2.17', 'GLIBC_2.34', 'GLIBC_PRIVATE'], 'libm.so.6': ['GLIBC_2.29'], 'libgcc_s.so.1': ['GCC_7.0.0'] })
    expect(elfGlibc(reader(file))).toEqual([2, 34])
    expect(elfGlibc(reader(elf({ 'libgcc_s.so.1': ['GCC_3.0'] })))).toBeNull()
  })

  it('reads the newer of the PE OS and subsystem versions', () => {
    expect(peVersion(reader(pe([6, 0], [10, 0])))).toEqual([10, 0])
    expect(peVersion(reader(pe([10, 1], [6, 2])))).toEqual([10, 1])
  })

  it('ignores files that are not of the platform format', () => {
    const text = reader(Buffer.from('#!/bin/sh\necho hi\n'.padEnd(128, ' ')))
    expect(machoMinos(text)).toBeNull()
    expect(elfGlibc(text)).toBeNull()
    expect(peVersion(text)).toBeNull()
  })

  it('compares versions numerically, treating missing parts as zero', () => {
    expect(compareVersions([2, 35], [2, 35, 0])).toBe(0)
    expect(compareVersions([2, 9], [2, 35])).toBeLessThan(0)
    expect(compareVersions([13, 0, 1], [13, 0])).toBeGreaterThan(0)
  })
})

describe('check-platform-floor CLI', () => {
  function tree(files: Record<string, Buffer>): string {
    const root = mkdtempSync(join(tmpdir(), 'platform-floor-'))
    roots.push(root)
    for (const [name, data] of Object.entries(files)) {
      mkdirSync(join(root, name, '..'), { recursive: true })
      writeFileSync(join(root, name), data)
    }
    return root
  }
  const run = (platform: string, dir: string) => spawnSync(process.execPath, [script, platform, dir], { encoding: 'utf8' })

  it('passes when every binary is at or below the floor', () => {
    const root = tree({ 'bin/a': elf({ 'libc.so.6': ['GLIBC_2.35'] }), 'lib/b.so': elf({ 'libc.so.6': ['GLIBC_2.17'] }), 'README': Buffer.alloc(100, 0x20) })
    const result = run('linux', root)
    expect(result.status).toBe(0)
    expect(result.stdout).toContain('2 binaries checked; highest GLIBC 2.35')
    expect(scanTree('linux', root).binaries).toHaveLength(2)
  })

  it('fails and names the file that needs a newer OS', () => {
    const root = tree({ 'Contents/MacOS/App': macho([buildVersion(1, packed(13, 0))]), 'Contents/Frameworks/x.dylib': macho([buildVersion(1, packed(14, 0))]) })
    const result = run('macos', root)
    expect(result.status).toBe(1)
    // The script names files in the host's own path form (backslashes on Windows).
    expect(result.stderr).toContain(`${join('Contents', 'Frameworks', 'x.dylib')}: needs macOS 14.0.0, above the supported 13.0`)
  })

  it('fails a Windows tree with a binary above 10.0', () => {
    const result = run('windows', tree({ 'Navide.exe': pe([10, 0], [10, 0]), 'x.dll': pe([6, 0], [11, 0]) }))
    expect(result.status).toBe(1)
    expect(result.stderr).toContain('x.dll: needs Windows 11.0')
  })

  it('refuses to pass a tree with no binaries of the platform', () => {
    const result = run('windows', tree({ 'a': elf({ 'libc.so.6': ['GLIBC_2.17'] }) }))
    expect(result.status).toBe(2)
  })
})
