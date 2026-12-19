import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'
import { describe, expect, it } from 'vitest'

// On Windows on ARM a per-machine installation of the arm64 app goes to
// Program Files, not Program Files (x86): build/installerArm64PerMachine.nsh
// replaces electron-builder's setInstallModePerAllUsers in the arm64-only
// installer with its own body plus the arm64 lines electron-builder added
// upstream (#10699).
const buildDir = join(__dirname, '..', '..', 'build')
const nsh = readFileSync(join(buildDir, 'installer.nsh'), 'utf8')
const override = readFileSync(join(buildDir, 'installerArm64PerMachine.nsh'), 'utf8')

const requireFromBuilder = createRequire(require.resolve('electron-builder/package.json'))
const templates = join(dirname(requireFromBuilder.resolve('app-builder-lib/package.json')), 'templates', 'nsis')
const multiUser = readFileSync(join(templates, 'multiUser.nsh'), 'utf8')

const ARM64_LINES = [
  '# on Windows on ARM the installer installs the arm64 app, a 64-bit app too',
  '!ifdef APP_ARM64',
  '${if} ${IsNativeARM64}',
  'StrCpy $0 "$PROGRAMFILES64"',
  '${endif}',
  '!endif'
]

// The lines of one !macro definition, trimmed, blank lines dropped.
function macroBody(source: string, name: string): string[] {
  const start = source.indexOf(`!macro ${name}\n`)
  const end = source.indexOf('!macroend', start)
  expect(start).toBeGreaterThanOrEqual(0)
  return source
    .slice(start, end)
    .split('\n')
    .map((line) => line.trim())
    .filter((line) => line !== '')
}

describe('build/installer.nsh', () => {
  it('includes the arm64 per-machine folder fix only in an installer for arm64 without x64', () => {
    const hook = macroBody(nsh, 'customWelcomePage')
    expect(hook).toEqual([
      '!macro customWelcomePage',
      '!ifdef APP_ARM64',
      '!ifndef APP_64',
      '!include "${NAVIDE_INSTALLER_NSH_DIR}\\installerArm64PerMachine.nsh"',
      '!endif',
      '!endif'
    ])
    expect(nsh).toContain('!define NAVIDE_INSTALLER_NSH_DIR "${__FILEDIR__}"')
  })
})

describe('build/installerArm64PerMachine.nsh', () => {
  it('replaces setInstallModePerAllUsers and nothing else', () => {
    expect(override).toMatch(/^!macroundef setInstallModePerAllUsers$/m)
    expect(override.match(/^!macro(undef)? /gm)).toEqual(['!macroundef ', '!macro '])
    expect(override).not.toContain('setInstallModePerUser')
  })

  // When electron-builder changes the macro (or ships the fix), this fails:
  // carry its new body over, or drop the override.
  it("is electron-builder's setInstallModePerAllUsers with the arm64 lines after the x64 ones", () => {
    const upstream = macroBody(multiUser, 'setInstallModePerAllUsers')
    expect(upstream).not.toContain('${if} ${IsNativeARM64}')
    const x64End = upstream.indexOf('!endif', upstream.indexOf('!ifdef APP_64'))
    expect(upstream.slice(x64End - 4, x64End + 1)).toEqual([
      '!ifdef APP_64',
      '${if} ${RunningX64}',
      'StrCpy $0 "$PROGRAMFILES64"',
      '${endif}',
      '!endif'
    ])
    const expected = [...upstream.slice(0, x64End + 1), ...ARM64_LINES, ...upstream.slice(x64End + 1)]
    expect(macroBody(override, 'setInstallModePerAllUsers')).toEqual(expected)
  })
})
