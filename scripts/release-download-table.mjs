#!/usr/bin/env node
// The download table at the top of every GitHub Release page.
//
// Every link points at the dl.navide.dev mirror, not at GitHub's asset URLs:
// some users cannot reach GitHub downloads, and the release is only made
// public after the mirror job has copied the files there. The file names
// follow package.json's electron-builder `artifactName`s.
//
// publish-release-assets.sh puts the table above the generated notes when it
// creates the draft. When the notes are rewritten by hand afterwards, put it
// back on top with:
//
//   gh release view vX.Y.Z --json body --jq .body > notes.md
//   node scripts/release-download-table.mjs vX.Y.Z --into notes.md
//   gh release edit vX.Y.Z --notes-file notes.md
//
// Usage: node scripts/release-download-table.mjs vX.Y.Z [--into <notes.md>]

import { readFileSync, writeFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

export const HEADING = '## Download / 下載'

export function downloadTable(tag) {
  if (!/^v\d+\.\d+\.\d+$/.test(tag)) throw new Error(`not a release tag: ${tag}`)
  const version = tag.slice(1)
  const link = (label, suffix) => `[${label}](https://dl.navide.dev/releases/${tag}/Navide-${version}-${suffix})`
  return [
    HEADING,
    '',
    'Downloads are served from Navide\'s own mirror, dl.navide.dev. The same files are also listed under Assets below.',
    '以下載點都在 Navide 自己的下載站 dl.navide.dev，同一批檔案也列在本頁下方的 Assets。',
    '',
    '| Architecture | Windows | macOS | Linux |',
    '|---|---|---|---|',
    `| x86-64 (64-bit) | ${link('EXE', 'win-x64.exe')} | | ${link('AppImage', 'x86_64.AppImage')} · ${link('DEB', 'amd64.deb')} |`,
    `| ARM64 | ${link('EXE', 'win-arm64.exe')} | ${link('DMG', 'arm64.dmg')} · ${link('ZIP', 'arm64.zip')} | |`,
    '',
    'Windows builds are not code-signed yet. / Windows 版目前還沒有程式碼簽章。 · [navide.dev](https://navide.dev)',
    '',
    '---',
    '',
  ].join('\n')
}

// `body` with the table on top: an earlier table (up to its closing `---`)
// is replaced rather than stacked.
export function withDownloadTable(body, tag) {
  let rest = body.replace(/\r\n/g, '\n')
  if (rest.startsWith(HEADING)) {
    const end = rest.indexOf('\n---\n')
    rest = end === -1 ? '' : rest.slice(end + '\n---\n'.length)
  }
  return `${downloadTable(tag)}\n${rest.replace(/^\n+/, '')}`
}

function main() {
  const [tag, flag, file] = process.argv.slice(2)
  try {
    if (flag === '--into' && file) {
      writeFileSync(file, withDownloadTable(readFileSync(file, 'utf8'), tag))
    } else if (flag === undefined) {
      process.stdout.write(downloadTable(tag))
    } else {
      throw new Error('usage: release-download-table.mjs vX.Y.Z [--into <notes.md>]')
    }
  } catch (error) {
    console.error(error.message)
    process.exit(2)
  }
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) main()
