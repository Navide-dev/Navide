// Links in the Formatted view: the same URL and file-path detection the
// terminal's ⌘-click uses (@navide/plugin-ui terminalLinks), applied to text
// instead of xterm rows. A URL opens in the browser; a path opens through the
// terminal's own path flow (stat the candidate, then the mini-IDE or a plan).
import { findFileLinkMatches, findUrlMatches, shedCjkPieces } from '@navide/plugin-ui'

export type LinkSegment =
  | { kind: 'text'; text: string }
  | { kind: 'url'; text: string; href: string }
  | { kind: 'path'; text: string }

// Prose glued to a rooted path ("見/Users/a") and sentence punctuation after it.
const LEADING_PROSE_RE = /^[^\x00-\x7F]+(?=[/~])/
const TRAILING_PUNCT_RE = /[.,;:!?)\]}'"]+$/
// "and/or", "1/2", "2026/12/01": slashes in prose, not paths.
const DIGITS_ONLY_RE = /^[\d/.:-]+$/

/** Whether a detected path is worth a link in prose: home- or dot-relative,
 *  a drive path, or one whose name has a dot or that is two folders deep
 *  ("/b" in "</b>" is neither). */
function looksLikePath(p: string): boolean {
  if (DIGITS_ONLY_RE.test(p)) return false
  if (/^(?:~\/|\.{1,2}\/|[A-Za-z]:[\\/])/.test(p)) return true
  const name = p.split('/').filter(Boolean).pop() ?? ''
  return name.includes('.') || (p.match(/\//g)?.length ?? 0) >= 2
}

function pathPieces(match: { text: string; index: number }): Array<{ text: string; index: number }> {
  const shed = shedCjkPieces(match.text)
  const pieces = shed.length ? shed : [{ index: 0, text: match.text }]
  const out: Array<{ text: string; index: number }> = []
  for (const piece of pieces) {
    let { text } = piece
    let index = match.index + piece.index
    const lead = text.match(LEADING_PROSE_RE)?.[0].length ?? 0
    text = text.slice(lead)
    index += lead
    // Keep a ':12' line suffix: only punctuation at the very end goes.
    text = text.replace(TRAILING_PUNCT_RE, '')
    if (text && looksLikePath(text)) out.push({ text, index })
  }
  return out
}

/** `text` split into plain text, URLs and file paths, in order. */
export function linkSegments(text: string): LinkSegment[] {
  const found: Array<{ index: number; seg: LinkSegment }> = []
  const urls = findUrlMatches(text)
  for (const u of urls) found.push({ index: u.index, seg: { kind: 'url', text: u.text, href: u.href } })
  const inUrl = (start: number, end: number) => urls.some((u) => start < u.index + u.text.length && end > u.index)
  for (const m of findFileLinkMatches(text)) {
    for (const p of pathPieces(m)) {
      if (!inUrl(p.index, p.index + p.text.length)) found.push({ index: p.index, seg: { kind: 'path', text: p.text } })
    }
  }
  if (!found.length) return [{ kind: 'text', text }]
  found.sort((a, b) => a.index - b.index)
  const out: LinkSegment[] = []
  let at = 0
  for (const { index, seg } of found) {
    if (index < at) continue
    if (index > at) out.push({ kind: 'text', text: text.slice(at, index) })
    out.push(seg)
    at = index + seg.text.length
  }
  if (at < text.length) out.push({ kind: 'text', text: text.slice(at) })
  return out
}

/** Nodes for one segment: a URL as an <a>, a path as a span.rich-path. */
export function segmentNode(doc: Document, seg: LinkSegment): Node {
  if (seg.kind === 'text') return doc.createTextNode(seg.text)
  if (seg.kind === 'url') {
    const a = doc.createElement('a')
    a.setAttribute('href', seg.href)
    a.setAttribute('rel', 'noopener noreferrer')
    a.textContent = seg.text
    return a
  }
  const span = doc.createElement('span')
  span.className = 'rich-path'
  span.dataset.path = seg.text
  span.textContent = seg.text
  return span
}

const SKIP_SELECTOR = 'a, button, .rich-code-bar, .rich-path'

/** Rendered HTML with the URLs and paths in its text made into links. Text
 *  already inside a link, a button or a code block's bar is left alone. */
export function linkifyHtml(html: string): string {
  if (typeof document === 'undefined' || !html) return html
  // A <template>'s content is inert: nothing in it runs or loads.
  const tpl = document.createElement('template')
  tpl.innerHTML = html
  const walker = document.createTreeWalker(tpl.content, NodeFilter.SHOW_TEXT)
  const nodes: Text[] = []
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const t = n as Text
    if (t.parentElement?.closest(SKIP_SELECTOR)) continue
    if (/[/.]/.test(t.data)) nodes.push(t)
  }
  for (const node of nodes) {
    const segs = linkSegments(node.data)
    if (segs.length === 1 && segs[0].kind === 'text') continue
    const frag = document.createDocumentFragment()
    for (const seg of segs) frag.appendChild(segmentNode(document, seg))
    node.replaceWith(frag)
  }
  return tpl.innerHTML
}

/** The link a click in the view landed on: an http(s) <a> or a path span. */
export function linkTarget(target: EventTarget | null): HTMLElement | null {
  return (target as HTMLElement | null)?.closest?.<HTMLElement>('a, .rich-path') ?? null
}
