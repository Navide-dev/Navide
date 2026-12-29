import { hostStrings, type HostStringTable, type SupportedLocale } from './hostLocale'

/**
 * The main-process dialog shown when the user (or a plugin button) asks for a
 * built-in Navide plugin they disabled. Main has no i18n of its own (see
 * menuStrings.ts); the wording follows the renderer's
 * settings.extensions.builtinDisabledTooltip and the glossary.
 */
const STRINGS: HostStringTable<{ title: string; message: (name: string) => string }> = {
  'en-US': {
    title: 'Navide plugin disabled',
    message: (name) => `Navide plugin ${name} is disabled. Enable it in Settings → Navide Plugins.`,
  },
  'zh-TW': {
    title: 'Navide 外掛已停用',
    message: (name) => `Navide 外掛 ${name} 已停用，請在「設定 → Navide 外掛」重新啟用。`,
  },
  'ja-JP': {
    title: 'Navide プラグインは無効です',
    message: (name) => `Navide プラグイン ${name} は無効です。「設定 → Navide プラグイン」で有効にしてください。`,
  },
  'zh-CN': {
    title: 'Navide 插件已禁用',
    message: (name) => `Navide 插件 ${name} 已禁用，请在“设置 → Navide 插件”重新启用。`,
  },
  'ko-KR': {
    title: 'Navide 플러그인이 꺼져 있음',
    message: (name) => `Navide 플러그인 ${name}이(가) 꺼져 있어요. “설정 → Navide 플러그인”에서 켜세요.`,
  },
  'de-DE': {
    title: 'Navide-Plug-in deaktiviert',
    message: (name) => `Das Navide-Plug-in ${name} ist deaktiviert. Aktivieren Sie es unter „Einstellungen → Navide-Plug-ins“.`,
  },
  'fr-FR': {
    title: 'Plugin Navide désactivé',
    message: (name) => `Le plugin Navide ${name} est désactivé. Activez-le dans Paramètres → Plugins Navide.`,
  },
  'es-ES': {
    title: 'Complemento de Navide desactivado',
    message: (name) => `El complemento de Navide ${name} está desactivado. Actívalo en «Ajustes → Complementos de Navide».`,
  },
  'pt-BR': {
    title: 'Plug-in do Navide desativado',
    message: (name) => `O plug-in do Navide ${name} está desativado. Ative-o em Configurações → Plug-ins do Navide.`,
  },
  'ru-RU': {
    title: 'Плагин Navide отключён',
    message: (name) => `Плагин Navide ${name} отключён. Включите его в разделе «Настройки → Плагины Navide».`,
  },
  'vi-VN': {
    title: 'Plugin Navide đã bị tắt',
    message: (name) => `Plugin Navide ${name} đã bị tắt. Hãy bật nó trong Cài đặt → Plugin Navide.`,
  },
}

export function builtinPluginDisabledDialog(
  locale: SupportedLocale,
  name: string,
): { title: string; message: string } {
  const strings = hostStrings(STRINGS, locale)
  return { title: strings.title, message: strings.message(name) }
}
