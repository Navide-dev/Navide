import { hostStrings, type HostStringTable } from './hostLocale'

/** What a plugin's AI panel shows when its start waits for the user to allow
 *  the folder. The quoted word is the button on that card (change_gate_text). */
export const AI_CLI_START_WAITS_STRINGS: HostStringTable<string> = {
  'en-US': 'To start it, press Start on the confirmation card first, then start it again here.',
  'zh-TW': '要啟動的話，請先在確認卡按「啟動」，再回到這裡按一次啟動。',
  'zh-CN': '要启动的话，请先在确认卡上点击“启动”，再回到这里点一次启动。',
  'ja-JP': '起動するには、先に確認カードで「起動」を押してから、ここに戻ってもう一度起動してください。',
  'ko-KR': '시작하려면 먼저 확인 카드에서 ‘시작’을 누른 다음 여기로 돌아와 한 번 더 시작하세요.',
  'de-DE': 'Zum Starten zuerst auf der Bestätigungskarte auf „Starten“ klicken und dann hier erneut starten.',
  'fr-FR': 'Pour le démarrer, cliquez d’abord sur « Démarrer » sur la carte de confirmation, puis relancez-le ici.',
  'es-ES': 'Para iniciarlo, pulsa primero «Iniciar» en la tarjeta de confirmación y vuelve a iniciarlo aquí.',
  'pt-BR': 'Para iniciar, clique primeiro em “Iniciar” no cartão de confirmação e depois inicie novamente aqui.',
  'ru-RU': 'Чтобы запустить, сначала нажмите «Запустить» в карточке подтверждения, затем запустите ещё раз здесь.',
  'vi-VN': 'Để khởi động, trước tiên hãy nhấn “Khởi động” trên thẻ xác nhận, rồi quay lại đây khởi động lần nữa.',
}

export function aiCliStartWaits(locale: string): string {
  return hostStrings(AI_CLI_START_WAITS_STRINGS, locale)
}

/** What it shows when the plugin starts the AI by itself on an API key that is
 *  not open to agents. */
export const AI_CLI_START_NEEDS_PRESS_STRINGS: HostStringTable<string> = {
  'en-US': 'This API key isn’t open to agents. To use it, start it here yourself.',
  'zh-TW': '這把 API 金鑰沒開放給 agent 使用。要使用的話，請自己在這裡按一次啟動。',
  'zh-CN': '这个 API 密钥没开放给 agent 使用。要使用的话，请自己在这里点一次启动。',
  'ja-JP': 'この API キーはエージェントに開放されていません。使用するには、ご自身でここから起動してください。',
  'ko-KR': '이 API 키는 에이전트에 열려 있지 않습니다. 사용하려면 여기에서 직접 시작하세요.',
  'de-DE': 'Dieser API-Schlüssel ist nicht für Agents freigegeben. Um ihn zu verwenden, hier selbst starten.',
  'fr-FR': 'Cette clé API n’est pas ouverte aux agents. Pour l’utiliser, lancez-le vous-même ici.',
  'es-ES': 'Esta clave de API no está abierta a los agentes. Para usarla, inícialo tú mismo aquí.',
  'pt-BR': 'Esta chave de API não está liberada para agentes. Para usá-la, inicie você mesmo aqui.',
  'ru-RU': 'Этот API-ключ не открыт для агентов. Чтобы использовать его, запустите здесь самостоятельно.',
  'vi-VN': 'Khóa API này không mở cho agent. Để dùng, hãy tự khởi động tại đây.',
}

export function aiCliStartNeedsPress(locale: string): string {
  return hostStrings(AI_CLI_START_NEEDS_PRESS_STRINGS, locale)
}
