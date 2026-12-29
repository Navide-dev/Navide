import { BrowserWindow, clipboard, ipcMain, Menu, type ContextMenuParams, type MenuItemConstructorOptions, type WebContents } from 'electron'
import { hostStrings, type HostStringTable, type SupportedLocale } from './hostLocale'

/** Renderer → main request to open the terminal's own context menu. */
export const TERMINAL_CONTEXT_MENU_CHANNEL = 'terminal:context-menu'

/** What a menu item does when clicked, injected so templates stay testable. */
export interface ContextMenuActions {
  copy(text: string): void
  cut(text: string): void
  paste(): void
  selectAll(): void
}

type ContextMenuTarget = Pick<WebContents, 'on'>

interface ContextMenuStrings {
  copy: string
  cut: string
  paste: string
  selectAll: string
}

/** The words the app's own menus use for the same actions. */
const STRINGS: HostStringTable<ContextMenuStrings> = {
  'zh-TW': { copy: '複製', cut: '剪下', paste: '貼上', selectAll: '全選' },
  'en-US': { copy: 'Copy', cut: 'Cut', paste: 'Paste', selectAll: 'Select All' },
  'ja-JP': { copy: 'コピー', cut: '切り取り', paste: '貼り付け', selectAll: 'すべて選択' },
  'zh-CN': { copy: '复制', cut: '剪切', paste: '粘贴', selectAll: '全选' },
  'ko-KR': { copy: '복사', cut: '잘라내기', paste: '붙여넣기', selectAll: '모두 선택' },
  'de-DE': { copy: 'Kopieren', cut: 'Ausschneiden', paste: 'Einfügen', selectAll: 'Alle auswählen' },
  'fr-FR': { copy: 'Copier', cut: 'Couper', paste: 'Coller', selectAll: 'Tout sélectionner' },
  'es-ES': { copy: 'Copiar', cut: 'Cortar', paste: 'Pegar', selectAll: 'Seleccionar todo' },
  'pt-BR': { copy: 'Copiar', cut: 'Recortar', paste: 'Colar', selectAll: 'Selecionar tudo' },
  'ru-RU': { copy: 'Копировать', cut: 'Вырезать', paste: 'Вставить', selectAll: 'Выбрать все' },
  'vi-VN': { copy: 'Sao chép', cut: 'Cắt', paste: 'Dán', selectAll: 'Chọn tất cả' }
}

/**
 * Build the template for a right-click on ordinary page content.
 *
 * Copy/Cut write the pasteboard directly instead of using `role: 'copy'` so
 * the item never depends on the native responder chain resolving to the right
 * WebContents — plugin content lives in a child WebContentsView, and the menu
 * has to work there too.
 *
 * An empty template means "no menu": right-clicking inert chrome should stay
 * inert rather than pop an all-disabled menu.
 */
export function buildContextMenuTemplate(
  params: Pick<ContextMenuParams, 'selectionText' | 'isEditable'>,
  actions: ContextMenuActions,
  locale: SupportedLocale = 'en-US'
): MenuItemConstructorOptions[] {
  const text = hostStrings(STRINGS, locale)
  const selection = params.selectionText
  const template: MenuItemConstructorOptions[] = []

  if (selection) template.push({ label: text.copy, click: () => actions.copy(selection) })
  if (params.isEditable) {
    if (selection) template.push({ label: text.cut, click: () => actions.cut(selection) })
    template.push({ label: text.paste, click: () => actions.paste() })
  }
  if (template.length === 0) return []

  template.push({ type: 'separator' }, { label: text.selectAll, click: () => actions.selectAll() })
  return template
}

/**
 * Build the template for a right-click inside a terminal pane.
 *
 * xterm paints its own selection layer and sets `user-select: none` on
 * `.xterm`, so `params.selectionText` is always empty there and Select All has
 * nothing to act on. The renderer passes `term.getSelection()` instead.
 */
export function buildTerminalContextMenuTemplate(
  selection: string,
  actions: Pick<ContextMenuActions, 'copy' | 'paste'>,
  locale: SupportedLocale = 'en-US'
): MenuItemConstructorOptions[] {
  const text = hostStrings(STRINGS, locale)
  const template: MenuItemConstructorOptions[] = []
  if (selection) template.push({ label: text.copy, click: () => actions.copy(selection) })
  template.push({ label: text.paste, click: () => actions.paste() })
  return template
}

function webContentsActions(contents: WebContents): ContextMenuActions {
  return {
    copy: (text) => clipboard.writeText(text),
    cut: (text) => {
      clipboard.writeText(text)
      contents.delete()
    },
    paste: () => contents.paste(),
    selectAll: () => contents.selectAll()
  }
}

/**
 * Give every WebContents a right-click menu.
 *
 * Electron ships no default context menu, so without this right-click is inert
 * across the whole app — including as a fallback when a copy shortcut fails.
 * Chromium only emits `context-menu` when the renderer left the event's default
 * behaviour intact, so panes that already build their own menu (and call
 * preventDefault) are unaffected.
 */
export function installContextMenu(contents: ContextMenuTarget, locale: () => SupportedLocale = () => 'en-US'): void {
  contents.on('context-menu', (_event, params) => {
    const target = contents as WebContents
    const template = buildContextMenuTemplate(params, webContentsActions(target), locale())
    if (template.length === 0) return
    const window = BrowserWindow.fromWebContents(target)
    Menu.buildFromTemplate(template).popup(window ? { window } : {})
  })
}

/** Serve terminal right-clicks, which carry their selection from the renderer. */
export function registerTerminalContextMenu(locale: () => SupportedLocale = () => 'en-US'): void {
  ipcMain.on(TERMINAL_CONTEXT_MENU_CHANNEL, (event, selection: unknown) => {
    const contents = event.sender
    const actions = webContentsActions(contents)
    const template = buildTerminalContextMenuTemplate(
      typeof selection === 'string' ? selection : '',
      actions,
      locale()
    )
    const window = BrowserWindow.fromWebContents(contents)
    Menu.buildFromTemplate(template).popup(window ? { window } : {})
  })
}
