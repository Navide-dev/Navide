/**
 * What copying from the Formatted view puts on the clipboard: the text as the
 * terminal holds it, not as the browser flattens the rendered page. A reply
 * selected whole copies its original Markdown; a part of one copies its text
 * with the structure Markdown spells out — list markers and their numbers,
 * nesting indent, quote markers, table pipes — and a code block's code as
 * written. Labels the view adds (who spoke, a code block's bar) are left out.
 */

/** Elements whose text is the view's own, never the conversation's. */
const SKIP = '.rich-code-bar, .rich-prompt-who, .rich-bar, button, [data-copy-skip]'
const BLOCKS = new Set(['P', 'PRE', 'UL', 'OL', 'LI', 'BLOCKQUOTE', 'TABLE', 'TR', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'HR', 'DIV', 'SECTION'])

/** Original text for an element the selection covers whole, or null to
 *  serialize what is rendered. */
export type RawFor = (el: HTMLElement) => string | null

interface Part {
  text: string
  block: boolean
  /** A list item: joined to its siblings by one newline, not a blank line. */
  item?: boolean
}

function covers(range: Range, node: Node): boolean {
  const whole = node.ownerDocument!.createRange()
  whole.selectNodeContents(node)
  return (
    range.compareBoundaryPoints(Range.START_TO_START, whole) <= 0 &&
    range.compareBoundaryPoints(Range.END_TO_END, whole) >= 0
  )
}

function textOf(range: Range, node: Text): string {
  let s = node.data
  const start = node === range.startContainer ? range.startOffset : 0
  const end = node === range.endContainer ? range.endOffset : s.length
  s = s.slice(start, end)
  return s
}

function join(parts: Part[]): string {
  let out = ''
  let prev: Part | null = null
  for (const p of parts) {
    // Markup's line breaks between tags are not text.
    if (!p.text || (!p.block && /^\s*\n\s*$/.test(p.text))) continue
    if (prev && (p.block || prev.block)) {
      out = out.replace(/\s+$/, '')
      out += (p.item && prev.item ? '\n' : '\n\n') + (prev.block && !p.block ? p.text.replace(/^\s+/, '') : p.text)
    } else {
      out += p.text
    }
    prev = p
  }
  return out
}

function walk(range: Range, node: Node, depth: number, rawFor: RawFor): Part {
  if (node.nodeType === Node.TEXT_NODE) {
    if (!range.intersectsNode(node)) return { text: '', block: false }
    return { text: textOf(range, node as Text), block: false }
  }
  if (node.nodeType !== Node.ELEMENT_NODE || !range.intersectsNode(node)) return { text: '', block: false }
  const el = node as HTMLElement
  if (el.matches(SKIP)) return { text: '', block: false }
  const tag = el.tagName
  const block = BLOCKS.has(tag)
  if (covers(range, el)) {
    const raw = rawFor(el)
    if (raw !== null) return { text: raw, block: true }
  }
  if (tag === 'BR') return { text: '\n', block: false }
  if (tag === 'HR') return { text: '---', block: true }
  if (tag === 'PRE') {
    // Code as written: every character, no re-indent.
    let code = ''
    const tw = el.ownerDocument.createTreeWalker(el, NodeFilter.SHOW_TEXT)
    for (let t = tw.nextNode(); t; t = tw.nextNode()) if (range.intersectsNode(t)) code += textOf(range, t as Text)
    return { text: code.replace(/\n$/, ''), block: true }
  }
  const childDepth = tag === 'UL' || tag === 'OL' ? depth + 1 : depth
  if (tag === 'LI') {
    const list = el.parentElement
    let marker = '- '
    if (list?.tagName === 'OL') {
      const start = Number(list.getAttribute('start') ?? 1) || 1
      marker = `${start + [...list.children].indexOf(el)}. `
    }
    const indent = '  '.repeat(Math.max(0, depth - 1))
    const pad = indent + ' '.repeat(marker.length)
    const own: Part[] = []
    const nested: string[] = []
    for (const c of el.childNodes) {
      const part = walk(range, c, depth, rawFor)
      if (c.nodeName === 'UL' || c.nodeName === 'OL') nested.push(part.text)
      else own.push(part)
    }
    const body = join(own).trim().replace(/\n(?=[^\n])/g, `\n${pad}`)
    const text = [body ? indent + marker + body : '', ...nested].filter(Boolean).join('\n')
    return { text, block: true, item: true }
  }
  const parts = [...el.childNodes].map((c) => walk(range, c, childDepth, rawFor))
  const text = join(parts)
  if (tag === 'UL' || tag === 'OL') return { text, block: true }
  if (tag === 'BLOCKQUOTE') return { text: text.trim().replace(/^/gm, '> '), block: true }
  if (tag === 'TR') {
    const cells = [...el.children].map((c) => walk(range, c, depth, rawFor).text.trim()).filter((c, i, all) => c || all.some(Boolean))
    return { text: cells.length ? `| ${cells.join(' | ')} |` : '', block: true, item: true }
  }
  if (tag === 'TABLE' || tag === 'THEAD' || tag === 'TBODY') {
    const rows: string[] = []
    el.querySelectorAll('tr').forEach((tr) => {
      const t = walk(range, tr, depth, rawFor).text
      if (t) rows.push(t)
    })
    return { text: rows.join('\n'), block: true }
  }
  if (/^H[1-6]$/.test(tag)) return { text: text.trim(), block: true }
  return { text, block }
}

/** The clipboard text for `range` inside `root`. */
export function richCopyText(range: Range, root: HTMLElement, rawFor: RawFor = () => null): string {
  if (range.collapsed) return ''
  return join([...root.childNodes].map((c) => walk(range, c, 0, rawFor))).trim()
}
