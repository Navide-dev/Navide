import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { downloadTable, HEADING, withDownloadTable } from '../../scripts/release-download-table.mjs'

describe('release download table', () => {
  it('links every published installer on the dl.navide.dev mirror', () => {
    const table = downloadTable('v0.2.52')
    const links = [...table.matchAll(/\]\((https:[^)]+)\)/g)].map((m) => m[1])
    expect(links).toEqual([
      'https://dl.navide.dev/releases/v0.2.52/Navide-0.2.52-win-x64.exe',
      'https://dl.navide.dev/releases/v0.2.52/Navide-0.2.52-x86_64.AppImage',
      'https://dl.navide.dev/releases/v0.2.52/Navide-0.2.52-amd64.deb',
      'https://dl.navide.dev/releases/v0.2.52/Navide-0.2.52-win-arm64.exe',
      'https://dl.navide.dev/releases/v0.2.52/Navide-0.2.52-arm64.dmg',
      'https://dl.navide.dev/releases/v0.2.52/Navide-0.2.52-arm64.zip',
      'https://navide.dev',
    ])
    expect(table.startsWith(HEADING)).toBe(true)
  })

  it('follows the artifact names electron-builder is configured to write', () => {
    const pkg = readFileSync('package.json', 'utf8')
    expect(pkg).toContain('"artifactName": "Navide-${version}-${arch}.${ext}"')
    expect(pkg).toContain('"artifactName": "Navide-${version}-win-${arch}.${ext}"')
  })

  it('rejects anything but a release tag', () => {
    expect(() => downloadTable('0.2.52')).toThrow('not a release tag')
  })

  it('puts the table above existing notes and replaces an earlier one', () => {
    const notes = '## Highlights\n\n- New thing\n'
    const once = withDownloadTable(notes, 'v0.2.51')
    expect(once).toBe(`${downloadTable('v0.2.51')}\n${notes}`)
    const again = withDownloadTable(once.replace(/0\.2\.51/g, '0.2.50'), 'v0.2.51')
    expect(again).toBe(once)
    expect(again.split(HEADING)).toHaveLength(2)
  })
})
