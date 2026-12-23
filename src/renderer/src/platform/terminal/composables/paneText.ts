import { ref, type Ref } from 'vue'
import { onSettingsChanged, settingsGet, settingsSet } from '@navide/plugin-ui/shared'

/**
 * Pane text (Settings ▸ Appearance ▸ Pane text): two groups of text settings
 * for CLI panes.
 *
 * - Conversation text: the rich view's prose (replies, the user's prompts,
 *   step and prompt cards). Applied as CSS custom properties on the rich view.
 * - Code & terminal: the xterm terminal and the rich view's code and
 *   monospace rows. Its size is the terminal zoom (useTerminalFontSize).
 *
 * Every value is optional: unset (the default) leaves the view exactly as the
 * theme draws it. Values live in the settings store, so they sync across
 * windows and the settings MCP tools can change them.
 */
export const PANE_TEXT_KEYS = {
  chatFontSize: 'paneText.chat.fontSize',
  chatFontFamily: 'paneText.chat.fontFamily',
  chatColor: 'paneText.chat.color',
  chatBackground: 'paneText.chat.background',
  codeFontSize: 'paneText.code.fontSize',
  codeFontFamily: 'paneText.code.fontFamily',
  codeColor: 'paneText.code.color',
  codeBackground: 'paneText.code.background',
} as const

/** The rich view's body text (--font-md in semantic.css). */
export const DEFAULT_CHAT_FONT_SIZE = 14

/** The terminal's own font stack, used when no code font is chosen. */
export const TERMINAL_FONT_STACK = 'Menlo, Monaco, "Courier New", monospace'

/** A whole positive pixel size, or `fallback`. */
export function cleanFontSize(value: unknown, fallback: number): number {
  const n = typeof value === 'string' && value.trim() !== '' ? Number(value) : value
  if (typeof n !== 'number' || !Number.isFinite(n)) return fallback
  const size = Math.round(n)
  return size > 0 ? size : fallback
}

/** `#rrggbb` (lower case), or '' when the value is not one. */
export function cleanHexColor(value: unknown): string {
  return typeof value === 'string' && /^#[0-9a-fA-F]{6}$/.test(value.trim()) ? value.trim().toLowerCase() : ''
}

/** A single font family name, or ''. Characters that could break out of a
 *  CSS value (quotes, braces, semicolons, angle brackets, control
 *  characters) make the name invalid rather than being stripped. */
export function cleanFontName(value: unknown): string {
  if (typeof value !== 'string') return ''
  const name = value.trim()
  if (!name || name.length > 100 || /["'\\;{}<>\u0000-\u001f\u007f]/.test(name)) return ''
  return name
}

/** CSS font-family for a chosen conversation font ('' when none). */
export function chatFontStack(name: string): string {
  return name ? `"${name}", var(--font-ui, sans-serif)` : ''
}

/** CSS font-family for a chosen code font, or the terminal's own stack. */
export function codeFontStack(name: string): string {
  return name ? `"${name}", ${TERMINAL_FONT_STACK}` : TERMINAL_FONT_STACK
}

type TextKey = Exclude<keyof typeof PANE_TEXT_KEYS, 'chatFontSize' | 'codeFontSize'>

const CLEAN: Record<TextKey, (v: unknown) => string> = {
  chatFontFamily: cleanFontName,
  chatColor: cleanHexColor,
  chatBackground: cleanHexColor,
  codeFontFamily: cleanFontName,
  codeColor: cleanHexColor,
  codeBackground: cleanHexColor,
}

function read(key: TextKey): string {
  return CLEAN[key](settingsGet<unknown>(PANE_TEXT_KEYS[key], ''))
}

function readChatSize(): number {
  return cleanFontSize(settingsGet<unknown>(PANE_TEXT_KEYS.chatFontSize, null), DEFAULT_CHAT_FONT_SIZE)
}

export const chatFontSize = ref(readChatSize())

/** '' means unset: follow the theme / the default font. */
export const paneText: Record<TextKey, Ref<string>> = {
  chatFontFamily: ref(read('chatFontFamily')),
  chatColor: ref(read('chatColor')),
  chatBackground: ref(read('chatBackground')),
  codeFontFamily: ref(read('codeFontFamily')),
  codeColor: ref(read('codeColor')),
  codeBackground: ref(read('codeBackground')),
}

/** Set one text value; '' (or anything invalid) clears it. */
export function setPaneText(key: TextKey, value: string): void {
  const clean = CLEAN[key](value)
  if (clean === paneText[key].value) return
  paneText[key].value = clean
  settingsSet(PANE_TEXT_KEYS[key], clean || null)
}

export function setChatFontSize(next: number): void {
  if (!Number.isFinite(next) || next <= 0) return
  const size = Math.round(next)
  if (size <= 0 || size === chatFontSize.value) return
  chatFontSize.value = size
  settingsSet(PANE_TEXT_KEYS.chatFontSize, size === DEFAULT_CHAT_FONT_SIZE ? null : size)
}

export function chatZoomIn(): void { setChatFontSize(chatFontSize.value + 1) }
export function chatZoomOut(): void { setChatFontSize(chatFontSize.value - 1) }
export function chatZoomReset(): void { setChatFontSize(DEFAULT_CHAT_FONT_SIZE) }

let synced = false

/** Follow changes made in other windows (and by agents). Idempotent. */
export function installPaneTextSync(): void {
  if (synced) return
  synced = true
  onSettingsChanged((keys) => {
    if (keys.includes(PANE_TEXT_KEYS.chatFontSize)) chatFontSize.value = readChatSize()
    for (const key of Object.keys(CLEAN) as TextKey[]) {
      if (keys.includes(PANE_TEXT_KEYS[key])) paneText[key].value = read(key)
    }
  })
}
