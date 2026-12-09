// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { i18n } from '@navide/plugin-ui/foundation'
import { linkifyHtml, linkSegments, pathChip } from '../richLinks'

const kinds = (text: string) => linkSegments(text).filter((s) => s.kind !== 'text').map((s) => [s.kind, s.text])

describe('linkSegments', () => {
  it('finds URLs and paths in order, keeping the text between them', () => {
    const segs = linkSegments('see https://a.dev/x and src/lib/a.ts:12 now')
    expect(segs.map((s) => s.text).join('')).toBe('see https://a.dev/x and src/lib/a.ts:12 now')
    expect(kinds('see https://a.dev/x and src/lib/a.ts:12 now')).toEqual([['url', 'https://a.dev/x'], ['path', 'src/lib/a.ts:12']])
  })

  it('cuts a URL at full-width punctuation and CJK', () => {
    expect(kinds('網址 https://navide.dev/docs，請看')).toEqual([['url', 'https://navide.dev/docs']])
  })

  it('sheds prose and punctuation glued to a path', () => {
    expect(kinds('檔案在/Users/a/out/v1/。')).toEqual([['path', '/Users/a/out/v1/']])
    expect(kinds('open ~/x/y.md.')).toEqual([['path', '~/x/y.md']])
  })

  it('leaves slashes in prose and tags alone', () => {
    expect(kinds('and/or 1/2 2026/12/01 </b> /tmp')).toEqual([])
  })

  it('does not take a URL\'s path for a file path', () => {
    expect(kinds('https://a.dev/b/c.html')).toEqual([['url', 'https://a.dev/b/c.html']])
  })
})

describe('pathChip', () => {
  it('shows a file by its name and a type from its extension', () => {
    expect(pathChip('src/lib/a.ts:12')).toEqual({ name: 'a.ts:12', kind: 'file', type: 'code' })
    expect(pathChip('/Users/a/out/v1/short.mp4')).toMatchObject({ name: 'short.mp4', type: 'media' })
    expect(pathChip('~/shots/after.png')).toMatchObject({ name: 'after.png', type: 'media' })
    expect(pathChip('docs/README.md')).toMatchObject({ name: 'README.md', type: 'doc' })
    expect(pathChip('config/app.json')).toMatchObject({ name: 'app.json', type: 'data' })
    expect(pathChip('C:\\work\\notes.bin')).toMatchObject({ name: 'notes.bin', kind: 'file', type: 'file' })
  })

  it('shows a folder for a trailing slash or a name without an extension', () => {
    expect(pathChip('src/renderer/')).toEqual({ name: 'renderer', kind: 'folder', type: 'folder' })
    expect(pathChip('/Users/a/worktrees/navide')).toEqual({ name: 'navide', kind: 'folder', type: 'folder' })
  })

  it('shows a known file without an extension, or a dotfile, as a file', () => {
    for (const p of ['Makefile', 'build/dockerfile', 'Containerfile', '/repo/LICENSE', 'docs/README', 'CHANGELOG',
      'Procfile', 'GEMFILE', 'Rakefile', 'Vagrantfile', 'ci/Jenkinsfile', 'src/.gitignore', '~/app/.env']) {
      expect(pathChip(p).kind, p).toBe('file')
    }
    expect(pathChip('src/Makefile:3')).toEqual({ name: 'Makefile:3', kind: 'file', type: 'file' })
    expect(pathChip('/repo/Makefiles').kind).toBe('folder')
  })
})

describe('linkifyHtml file chips', () => {
  const parse = (html: string) => new DOMParser().parseFromString(linkifyHtml(html), 'text/html')

  it('turns a path in prose into a chip: icon and name, full path on hover', () => {
    const el = parse('<p>wrote src/lib/a.ts:12 now</p>').querySelector<HTMLElement>('.rich-path')!
    expect(el.classList.contains('rich-path-chip')).toBe(true)
    expect(el.dataset.path).toBe('src/lib/a.ts:12')
    expect(el.dataset.type).toBe('code')
    expect(el.querySelector('.rich-path-icon')?.getAttribute('aria-hidden')).toBe('true')
    expect(el.querySelector('.rich-path-name')?.textContent).toBe('a.ts:12')
    expect(el.getAttribute('title')).toBe(`src/lib/a.ts:12\n${i18n.global.t('pane.rich.open-path')}`)
    expect(i18n.global.t('pane.rich.open-path')).not.toBe('pane.rich.open-path')
  })

  it('turns a path in inline code into a chip too', () => {
    const el = parse('<p>see <code>src/lib/a.ts</code></p>').querySelector('code .rich-path-chip')
    expect(el?.querySelector('.rich-path-name')?.textContent).toBe('a.ts')
  })

  it('keeps a path inside a code block as written', () => {
    const doc = parse('<pre><code>cat /Users/a/out/x.txt</code></pre>')
    expect(doc.querySelector('.rich-path-chip')).toBeNull()
    expect(doc.querySelector('pre code')?.textContent).toBe('cat /Users/a/out/x.txt')
    expect(doc.querySelector<HTMLElement>('pre .rich-path')?.dataset.path).toBe('/Users/a/out/x.txt')
  })
})
