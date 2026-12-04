// One tooltip for every icon button: the action's name, its shortcut in a key
// cap, and an optional one-line explanation. It replaces the native `title`,
// which waits about a second, never appears on keyboard focus, and cannot show
// a key cap. The shortcut is read from the live bindings each time the tip
// opens, so a key the user re-bound in Settings → Shortcuts shows at once.
import type { Directive, DirectiveBinding } from 'vue'
import { formatKeySpec } from '@navide/plugin-ui/shared'
import { helpKey } from './helpKeys'

export interface IconTip {
  label: string
  /** Keybinding command id whose current key is shown. */
  command?: string
  /** A fixed key spec ('mod+o') for keys that are not rebindable rules. */
  keySpec?: string
  /** Optional second line. */
  desc?: string
}

export type IconTipValue = IconTip | string | null | undefined

export const ICON_TIP_DELAY_MS = 400
const TIP_CLASS = 'navide-icon-tip'

// Above every dialog (the highest sits at --z-modal + 400) so a tip shows on
// buttons inside one, and just under the notification band.
const STYLE = `
.${TIP_CLASS}{position:fixed;z-index:calc(var(--z-toast, 3000) - 1);max-width:min(320px,calc(100vw - 16px));
padding:5px 8px;border-radius:6px;border:1px solid var(--border-default,#30363d);
background:var(--bg-overlay,#161b22);color:var(--text-bright,#e6edf3);
font:12px/1.4 -apple-system,BlinkMacSystemFont,"PingFang TC","Segoe UI",sans-serif;
box-shadow:0 4px 14px rgba(0,0,0,.28);pointer-events:none}
:root:lang(ja-JP) .${TIP_CLASS}{font-family:-apple-system,BlinkMacSystemFont,"Hiragino Sans","Yu Gothic UI","Segoe UI",sans-serif}
:root:lang(zh-CN) .${TIP_CLASS}{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei","Noto Sans SC","Segoe UI",sans-serif}
.${TIP_CLASS}[hidden]{display:none}
.${TIP_CLASS} .nit-row{display:flex;align-items:center;gap:8px;white-space:nowrap}
.${TIP_CLASS} .nit-label{font-weight:600}
.${TIP_CLASS} .nit-key{margin-left:auto;padding:0 5px;border:1px solid var(--border-default,#30363d);
border-radius:4px;background:var(--bg-muted,#21262d);color:var(--text-secondary,#8b949e);
font:11px/16px ui-monospace,SFMono-Regular,Menlo,monospace}
.${TIP_CLASS} .nit-desc{margin-top:2px;color:var(--text-secondary,#8b949e)}`

function normalize(value: IconTipValue): IconTip | null {
  if (!value) return null
  return typeof value === 'string' ? { label: value } : value
}

/** The key currently bound to `command`, or '' when it has none. */
export function commandKey(command: string): string {
  const key = helpKey(command)
  return key === '—' ? '' : key
}

/** The key cap text for a tip, or '' when the action has no key. */
export function iconTipKey(tip: IconTip): string {
  if (tip.keySpec) return formatKeySpec(tip.keySpec)
  return tip.command ? commandKey(tip.command) : ''
}

interface DocState {
  tip: HTMLDivElement | null
  owner: HTMLElement | null
  timer: ReturnType<typeof setTimeout> | null
}
const docs = new WeakMap<Document, DocState>()
const values = new WeakMap<HTMLElement, IconTip | null>()
const cleanups = new WeakMap<HTMLElement, () => void>()
let tipSeq = 0

function stateOf(doc: Document): DocState {
  let s = docs.get(doc)
  if (!s) {
    s = { tip: null, owner: null, timer: null }
    docs.set(doc, s)
  }
  return s
}

function ensureTip(doc: Document, s: DocState): HTMLDivElement {
  if (s.tip && s.tip.isConnected) return s.tip
  if (!doc.getElementById(`${TIP_CLASS}-style`)) {
    const style = doc.createElement('style')
    style.id = `${TIP_CLASS}-style`
    style.textContent = STYLE
    doc.head.appendChild(style)
  }
  const tip = doc.createElement('div')
  tip.className = TIP_CLASS
  tip.id = `${TIP_CLASS}-${++tipSeq}`
  tip.setAttribute('role', 'tooltip')
  tip.hidden = true
  doc.body.appendChild(tip)
  s.tip = tip
  return tip
}

function place(tip: HTMLElement, el: HTMLElement): void {
  const win = el.ownerDocument.defaultView
  const vw = win?.innerWidth ?? 0
  const vh = win?.innerHeight ?? 0
  const r = el.getBoundingClientRect()
  const w = tip.offsetWidth
  const h = tip.offsetHeight
  const left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), Math.max(8, vw - w - 8))
  const below = r.bottom + 6
  const top = below + h > vh - 8 && r.top - 6 - h >= 8 ? r.top - 6 - h : below
  tip.style.left = `${Math.round(left)}px`
  tip.style.top = `${Math.round(top)}px`
}

function hide(doc: Document): void {
  const s = stateOf(doc)
  if (s.timer) clearTimeout(s.timer)
  s.timer = null
  if (s.owner) s.owner.removeAttribute('aria-describedby')
  s.owner = null
  if (s.tip) s.tip.hidden = true
}

function show(el: HTMLElement): void {
  const doc = el.ownerDocument
  const value = values.get(el)
  if (!value) return
  const s = stateOf(doc)
  const tip = ensureTip(doc, s)
  tip.replaceChildren()
  const row = doc.createElement('div')
  row.className = 'nit-row'
  const label = doc.createElement('span')
  label.className = 'nit-label'
  label.textContent = value.label
  row.appendChild(label)
  const key = iconTipKey(value)
  if (key) {
    const kbd = doc.createElement('kbd')
    kbd.className = 'nit-key'
    kbd.textContent = key
    row.appendChild(kbd)
  }
  tip.appendChild(row)
  if (value.desc) {
    const desc = doc.createElement('div')
    desc.className = 'nit-desc'
    desc.textContent = value.desc
    tip.appendChild(desc)
  }
  tip.hidden = false
  s.owner = el
  el.setAttribute('aria-describedby', tip.id)
  place(tip, el)
}

function setValue(el: HTMLElement, binding: DirectiveBinding<IconTipValue>): void {
  const value = normalize(binding.value)
  values.set(el, value)
  // The tip names the button for sight; the label names it for a screen
  // reader, unless the template already gave it one.
  if (value && !el.hasAttribute('aria-label')) el.dataset.iconTipLabel = '1'
  if (el.dataset.iconTipLabel) {
    if (value) el.setAttribute('aria-label', value.label)
    else el.removeAttribute('aria-label')
  }
  const s = stateOf(el.ownerDocument)
  if (s.owner === el) {
    if (value) show(el)
    else hide(el.ownerDocument)
  }
}

export const vIconTip: Directive<HTMLElement, IconTipValue> = {
  mounted(el, binding) {
    setValue(el, binding)
    const doc = el.ownerDocument
    const s = stateOf(doc)
    const onEnter = (): void => {
      if (s.timer) clearTimeout(s.timer)
      s.timer = setTimeout(() => {
        s.timer = null
        show(el)
      }, ICON_TIP_DELAY_MS)
    }
    const onLeave = (): void => {
      if (s.owner === el || s.timer) hide(doc)
    }
    // A click focuses the button too; only keyboard focus opens the tip at
    // once, the pointer already has the hover delay.
    let pressed = false
    const onDown = (): void => {
      pressed = true
      onLeave()
    }
    const onFocus = (): void => {
      if (!pressed) show(el)
      pressed = false
    }
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') onLeave()
    }
    el.addEventListener('mouseenter', onEnter)
    el.addEventListener('mouseleave', onLeave)
    el.addEventListener('mousedown', onDown)
    el.addEventListener('focus', onFocus)
    el.addEventListener('blur', onLeave)
    el.addEventListener('keydown', onKey)
    doc.addEventListener('scroll', onLeave, true)
    cleanups.set(el, () => {
      el.removeEventListener('mouseenter', onEnter)
      el.removeEventListener('mouseleave', onLeave)
      el.removeEventListener('mousedown', onDown)
      el.removeEventListener('focus', onFocus)
      el.removeEventListener('blur', onLeave)
      el.removeEventListener('keydown', onKey)
      doc.removeEventListener('scroll', onLeave, true)
    })
  },
  updated(el, binding) {
    setValue(el, binding)
  },
  beforeUnmount(el) {
    const doc = el.ownerDocument
    if (stateOf(doc).owner === el) hide(doc)
    cleanups.get(el)?.()
    cleanups.delete(el)
    values.delete(el)
  }
}
