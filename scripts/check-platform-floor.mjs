#!/usr/bin/env node
// Assert that nothing in a packaged app asks for a newer OS than the one we
// say we support.
//
// The floors below are the ones docs/en-US/getting-started.md promises. Each
// can be broken silently: a runner image upgrade, a prebuilt binary pulled in
// by a dependency, or a toolchain default moving forward ships an app that
// fails to start on a machine the docs still list. The binaries record what
// they need, so this reads it from every one of them:
//
//   macOS    Mach-O LC_BUILD_VERSION / LC_VERSION_MIN_MACOSX minos
//   Linux    the highest GLIBC_x.y symbol version an ELF file needs
//   Windows  the PE optional header's OS and subsystem versions
//
// Windows 10 22H2's build number (19045) has no PE field; 10.0 is as close as
// a PE header can say it.
//
// Usage: node scripts/check-platform-floor.mjs <macos|linux|windows> <dir>

import { closeSync, lstatSync, openSync, readdirSync, readSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

export const FLOORS = {
  macos: { label: 'macOS', version: [13, 0] },
  linux: { label: 'GLIBC', version: [2, 35] },
  windows: { label: 'Windows', version: [10, 0] },
}

const LC_VERSION_MIN_MACOSX = 0x24
const LC_BUILD_VERSION = 0x32
const PLATFORM_MACOS = 1
const SHT_GNU_VERNEED = 0x6ffffffe

export function compareVersions(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i++) {
    const diff = (a[i] ?? 0) - (b[i] ?? 0)
    if (diff) return diff
  }
  return 0
}

export function formatVersion(version) {
  return version.join('.')
}

function maxVersion(versions) {
  return versions.reduce((best, v) => (best === null || compareVersions(v, best) > 0 ? v : best), null)
}

function machoVersion(packed) {
  return [packed >>> 16, (packed >>> 8) & 0xff, packed & 0xff]
}

// `read(offset, length)` returns a Buffer of at most `length` bytes.
function readExact(read, offset, length) {
  const buf = read(offset, length)
  if (buf.length !== length) throw new Error(`truncated at offset ${offset}`)
  return buf
}

function thinMachoMinos(read, base) {
  const magic = readExact(read, base, 4).readUInt32LE(0)
  const headerSize = magic === 0xfeedfacf ? 32 : magic === 0xfeedface ? 28 : 0
  if (!headerSize) return null
  const header = readExact(read, base, headerSize)
  const ncmds = header.readUInt32LE(16)
  const cmds = readExact(read, base + headerSize, header.readUInt32LE(20))
  const found = []
  let at = 0
  for (let i = 0; i < ncmds && at + 8 <= cmds.length; i++) {
    const cmd = cmds.readUInt32LE(at)
    const size = cmds.readUInt32LE(at + 4)
    if (size < 8) throw new Error('malformed load command')
    if (cmd === LC_BUILD_VERSION && cmds.readUInt32LE(at + 8) === PLATFORM_MACOS) {
      found.push(machoVersion(cmds.readUInt32LE(at + 12)))
    } else if (cmd === LC_VERSION_MIN_MACOSX) {
      found.push(machoVersion(cmds.readUInt32LE(at + 8)))
    }
    at += size
  }
  return maxVersion(found)
}

// Highest macOS version any slice of a Mach-O (thin or universal) requires.
export function machoMinos(read) {
  const head = read(0, 8)
  if (head.length < 8) return null
  const be = head.readUInt32BE(0)
  if (be === 0xcafebabe || be === 0xcafebabf) {
    const count = head.readUInt32BE(4)
    // Java class files share 0xcafebabe; their next word is a version, never
    // a slice count this small.
    if (count === 0 || count > 32) return null
    const wide = be === 0xcafebabf
    const entry = wide ? 32 : 20
    const table = readExact(read, 8, count * entry)
    const slices = []
    for (let i = 0; i < count; i++) {
      const offset = wide ? Number(table.readBigUInt64BE(i * entry + 8)) : table.readUInt32BE(i * entry + 8)
      const minos = thinMachoMinos(read, offset)
      if (minos) slices.push(minos)
    }
    return maxVersion(slices)
  }
  return thinMachoMinos(read, 0)
}

// Highest GLIBC_x.y[.z] version an ELF file's version-needs table asks for.
export function elfGlibc(read) {
  const ident = read(0, 16)
  if (ident.length < 16 || ident.readUInt32BE(0) !== 0x7f454c46) return null
  const is64 = ident[4] === 2
  if (ident[5] !== 1) throw new Error('big-endian ELF is not supported')
  const header = readExact(read, 0, is64 ? 64 : 52)
  const shoff = is64 ? Number(header.readBigUInt64LE(0x28)) : header.readUInt32LE(0x20)
  const shentsize = header.readUInt16LE(is64 ? 0x3a : 0x2e)
  const shnum = header.readUInt16LE(is64 ? 0x3c : 0x30)
  if (!shoff || !shnum) return null
  const table = readExact(read, shoff, shentsize * shnum)
  const section = (i) => {
    const at = i * shentsize
    return is64
      ? { type: table.readUInt32LE(at + 4), offset: Number(table.readBigUInt64LE(at + 24)), size: Number(table.readBigUInt64LE(at + 32)), link: table.readUInt32LE(at + 40) }
      : { type: table.readUInt32LE(at + 4), offset: table.readUInt32LE(at + 16), size: table.readUInt32LE(at + 20), link: table.readUInt32LE(at + 24) }
  }
  const versions = []
  for (let i = 0; i < shnum; i++) {
    const verneed = section(i)
    if (verneed.type !== SHT_GNU_VERNEED) continue
    const strtab = section(verneed.link)
    const strings = readExact(read, strtab.offset, strtab.size)
    const data = readExact(read, verneed.offset, verneed.size)
    const name = (offset) => strings.toString('latin1', offset, strings.indexOf(0, offset))
    for (let need = 0, guard = 0; guard < 4096; guard++) {
      const count = data.readUInt16LE(need + 2)
      for (let aux = need + data.readUInt32LE(need + 8), j = 0; j < count; j++) {
        const match = /^GLIBC_(\d+)\.(\d+)(?:\.(\d+))?$/.exec(name(data.readUInt32LE(aux + 8)))
        if (match) versions.push(match.slice(1).filter(Boolean).map(Number))
        const next = data.readUInt32LE(aux + 12)
        if (!next) break
        aux += next
      }
      const next = data.readUInt32LE(need + 12)
      if (!next) break
      need += next
    }
  }
  return maxVersion(versions)
}

// The newer of a PE image's OS version and subsystem version.
export function peVersion(read) {
  const dos = read(0, 0x40)
  if (dos.length < 0x40 || dos.readUInt16LE(0) !== 0x5a4d) return null
  const pe = dos.readUInt32LE(0x3c)
  const sig = read(pe, 4)
  if (sig.length < 4 || sig.readUInt32LE(0) !== 0x00004550) return null
  const optional = readExact(read, pe + 24, 52)
  const magic = optional.readUInt16LE(0)
  if (magic !== 0x10b && magic !== 0x20b) throw new Error('unknown PE optional header')
  return maxVersion([
    [optional.readUInt16LE(40), optional.readUInt16LE(42)],
    [optional.readUInt16LE(48), optional.readUInt16LE(50)],
  ])
}

const PARSERS = { macos: machoMinos, linux: elfGlibc, windows: peVersion }

function fileReader(fd) {
  return (offset, length) => {
    const buf = Buffer.alloc(length)
    return buf.subarray(0, readSync(fd, buf, 0, length, offset))
  }
}

function* regularFiles(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) yield* regularFiles(path)
    else if (entry.isFile()) yield path
  }
}

// Every binary under `dir` with the version it requires, plus unreadable ones.
export function scanTree(platform, dir) {
  const parse = PARSERS[platform]
  const binaries = []
  const errors = []
  for (const path of regularFiles(dir)) {
    if (lstatSync(path).size < 64) continue
    const fd = openSync(path, 'r')
    try {
      const version = parse(fileReader(fd))
      if (version) binaries.push({ file: relative(dir, path), version })
    } catch (error) {
      errors.push({ file: relative(dir, path), message: error.message })
    } finally {
      closeSync(fd)
    }
  }
  return { binaries, errors }
}

function main() {
  const [platform, dir] = process.argv.slice(2)
  const floor = FLOORS[platform]
  if (!floor || !dir) {
    console.error('usage: node scripts/check-platform-floor.mjs <macos|linux|windows> <dir>')
    process.exit(2)
  }
  const { binaries, errors } = scanTree(platform, dir)
  for (const { file, message } of errors) console.error(`${file}: ${message}`)
  if (!binaries.length) {
    console.error(`No ${floor.label} binaries with a version requirement under ${dir}; refusing to pass.`)
    process.exit(2)
  }
  const above = binaries.filter((b) => compareVersions(b.version, floor.version) > 0)
  const highest = binaries.reduce((a, b) => (compareVersions(b.version, a.version) > 0 ? b : a))
  console.log(`${binaries.length} binaries checked; highest ${floor.label} ${formatVersion(highest.version)} (${highest.file}); floor ${formatVersion(floor.version)}`)
  for (const { file, version } of above) {
    console.error(`${file}: needs ${floor.label} ${formatVersion(version)}, above the supported ${formatVersion(floor.version)}`)
  }
  process.exit(above.length || errors.length ? 1 : 0)
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) main()
