// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'
import { linkSegments } from '../richLinks'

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
