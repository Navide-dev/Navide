import { hostStrings, type HostStringTable, type SupportedLocale } from './hostLocale'

/**
 * Main-process text for agents using Navide plugin web views. Main has no
 * i18n of its own (see menuStrings.ts); the place names follow the renderer's
 * settings.nav.extensions and settings.nav.executionPolicy, and the glossary.
 */

const POLICY: HostStringTable<{ allowlist: string; denylist: string }> = {
  'en-US': {
    allowlist: 'Your agent Execution Policy allowlist does not include web. Add web in Settings → Navide Plugins → Execution Policy.',
    denylist: 'Your agent Execution Policy is a denylist, which never allows web. Use an allowlist that includes web in Settings → Navide Plugins → Execution Policy.',
  },
  'zh-TW': {
    allowlist: '你的 agent 執行政策 allowlist 沒有包含 web，請到「設定 → Navide 外掛 → 執行政策」加入 web。',
    denylist: '你的 agent 執行政策是 denylist，denylist 一律不允許 web。請到「設定 → Navide 外掛 → 執行政策」改用包含 web 的 allowlist。',
  },
  'ja-JP': {
    allowlist: 'agent の実行ポリシーの allowlist に web が含まれていません。「設定 → Navide プラグイン → 実行ポリシー」で web を追加してください。',
    denylist: 'agent の実行ポリシーは denylist のため、web は常に許可されません。「設定 → Navide プラグイン → 実行ポリシー」で web を含む allowlist を使ってください。',
  },
  'zh-CN': {
    allowlist: '你的 agent 执行策略 allowlist 没有包含 web，请到“设置 → Navide 插件 → 执行策略”加入 web。',
    denylist: '你的 agent 执行策略是 denylist，denylist 一律不允许 web。请到“设置 → Navide 插件 → 执行策略”改用包含 web 的 allowlist。',
  },
  'ko-KR': {
    allowlist: 'agent 실행 정책의 allowlist에 web이 없어요. 설정 → Navide 플러그인 → 실행 정책에서 web을 추가하세요.',
    denylist: 'agent 실행 정책이 denylist예요. denylist는 web을 항상 허용하지 않아요. 설정 → Navide 플러그인 → 실행 정책에서 web이 포함된 allowlist를 사용하세요.',
  },
  'de-DE': {
    allowlist: 'Die allowlist der Ausführungsrichtlinie für Ihre Agents enthält web nicht. Fügen Sie web unter Einstellungen → Navide-Plug-ins → Ausführungsrichtlinie hinzu.',
    denylist: 'Die Ausführungsrichtlinie für Ihre Agents ist eine denylist, die web nie erlaubt. Verwenden Sie unter Einstellungen → Navide-Plug-ins → Ausführungsrichtlinie eine allowlist, die web enthält.',
  },
  'fr-FR': {
    allowlist: 'L’allowlist de la politique d’exécution de vos agents ne contient pas web. Ajoutez web dans Paramètres → Plugins Navide → Politique d’exécution.',
    denylist: 'La politique d’exécution de vos agents est une denylist, qui n’autorise jamais web. Utilisez une allowlist contenant web dans Paramètres → Plugins Navide → Politique d’exécution.',
  },
  'es-ES': {
    allowlist: 'La allowlist de la política de ejecución de tus agents no incluye web. Añade web en Ajustes → Complementos de Navide → Política de ejecución.',
    denylist: 'La política de ejecución de tus agents es una denylist, que nunca permite web. Usa una allowlist que incluya web en Ajustes → Complementos de Navide → Política de ejecución.',
  },
  'pt-BR': {
    allowlist: 'A allowlist da política de execução dos seus agents não inclui web. Adicione web em Configurações → Plug-ins do Navide → Política de execução.',
    denylist: 'A política de execução dos seus agents é uma denylist, que nunca permite web. Use uma allowlist que inclua web em Configurações → Plug-ins do Navide → Política de execução.',
  },
  'ru-RU': {
    allowlist: 'В allowlist политики выполнения ваших агентов нет web. Добавьте web в разделе Настройки → Плагины Navide → Политика выполнения.',
    denylist: 'Политика выполнения ваших агентов — это denylist, а он никогда не разрешает web. Используйте allowlist, включающий web, в разделе Настройки → Плагины Navide → Политика выполнения.',
  },
  'vi-VN': {
    allowlist: 'allowlist trong chính sách thực thi dành cho agent của bạn không có web. Hãy thêm web trong Cài đặt → Plugin Navide → Chính sách thực thi.',
    denylist: 'Chính sách thực thi dành cho agent của bạn là denylist, vốn không bao giờ cho phép web. Hãy dùng allowlist có web trong Cài đặt → Plugin Navide → Chính sách thực thi.',
  },
}

/** Why an agent call that needs `web` was refused by the user's own policy. */
export function webPolicyDeniedMessage(locale: SupportedLocale, mode: 'allowlist' | 'denylist'): string {
  return hostStrings(POLICY, locale)[mode]
}

interface WritePromptStrings {
  title: string
  message: (tool: string, name: string, version: string) => string
  origin: string
  buttons: [string, string]
}

const WRITE_PROMPT: HostStringTable<WritePromptStrings> = {
  'en-US': {
    title: 'Agent wants to use web pages',
    message: (tool, name, version) =>
      `An agent asked to use ${tool} of ${name} ${version}, which operates web pages (clicks, types, submits). Allow agents to do this in this workspace?`,
    origin: 'The agent, not you, started this. You are asked again after an update or a new permission.',
    buttons: ['Don\'t allow', 'Allow'],
  },
  'zh-TW': {
    title: 'Agent 要操作網頁',
    message: (tool, name, version) =>
      `有 agent 要使用 ${name} ${version} 的 ${tool}，這會操作網頁（點擊、輸入、送出）。要允許 agent 在這個 workspace 這樣做嗎？`,
    origin: '這是 agent 發起的，不是你。更新或新增權限後會再問一次。',
    buttons: ['不允許', '允許'],
  },
  'ja-JP': {
    title: 'agent が Web ページを操作しようとしています',
    message: (tool, name, version) =>
      `agent が ${name} ${version} の ${tool} を使おうとしています。これは Web ページを操作します（クリック、入力、送信）。この workspace で agent に許可しますか？`,
    origin: 'これはあなたではなく agent が開始しました。更新や新しい権限の後に再度確認します。',
    buttons: ['許可しない', '許可'],
  },
  'zh-CN': {
    title: 'Agent 要操作网页',
    message: (tool, name, version) =>
      `有 agent 要使用 ${name} ${version} 的 ${tool}，这会操作网页（点击、输入、提交）。要允许 agent 在这个工作区这样做吗？`,
    origin: '这是 agent 发起的，不是你。更新或新增权限后会再问一次。',
    buttons: ['不允许', '允许'],
  },
  'ko-KR': {
    title: 'agent가 웹 페이지를 사용하려고 해요',
    message: (tool, name, version) =>
      `agent가 ${name} ${version}의 ${tool}을(를) 사용하려고 해요. 이 도구는 웹 페이지를 조작해요(클릭, 입력, 제출). 이 작업 영역에서 agent가 이렇게 하도록 허용할까요?`,
    origin: '직접 시작한 것이 아니라 agent가 시작했어요. 업데이트되거나 권한이 추가되면 다시 물어봐요.',
    buttons: ['허용 안 함', '허용'],
  },
  'de-DE': {
    title: 'Agent möchte Webseiten bedienen',
    message: (tool, name, version) =>
      `Ein Agent möchte ${tool} von ${name} ${version} verwenden; damit werden Webseiten bedient (klicken, tippen, absenden). Agents das in diesem Arbeitsbereich erlauben?`,
    origin: 'Das hat der Agent gestartet, nicht Sie. Nach einem Update oder einer neuen Berechtigung werden Sie erneut gefragt.',
    buttons: ['Nicht erlauben', 'Erlauben'],
  },
  'fr-FR': {
    title: 'Un agent veut utiliser des pages web',
    message: (tool, name, version) =>
      `Un agent a demandé à utiliser ${tool} de ${name} ${version}, qui manipule des pages web (clics, saisie, envoi). Autoriser les agents à le faire dans cet espace de travail ?`,
    origin: 'C’est l’agent qui a lancé cette action, pas vous. La question vous sera reposée après une mise à jour ou une nouvelle autorisation.',
    buttons: ['Ne pas autoriser', 'Autoriser'],
  },
  'es-ES': {
    title: 'Un agent quiere usar páginas web',
    message: (tool, name, version) =>
      `Un agent ha pedido usar ${tool} de ${name} ${version}, que maneja páginas web (hace clic, escribe, envía). ¿Permitir que los agents hagan esto en esta área de trabajo?`,
    origin: 'Lo ha iniciado el agent, no tú. Se te volverá a preguntar tras una actualización o un permiso nuevo.',
    buttons: ['No permitir', 'Permitir'],
  },
  'pt-BR': {
    title: 'Um agent quer usar páginas da web',
    message: (tool, name, version) =>
      `Um agent pediu para usar ${tool} de ${name} ${version}, que opera páginas da web (clica, digita, envia). Permitir que os agents façam isso neste workspace?`,
    origin: 'Quem iniciou isto foi o agent, não você. Você será consultado de novo após uma atualização ou uma nova permissão.',
    buttons: ['Não permitir', 'Permitir'],
  },
  'ru-RU': {
    title: 'Агент хочет работать с веб-страницами',
    message: (tool, name, version) =>
      `Агент запросил ${tool} из ${name} ${version}: это управление веб-страницами (клики, ввод, отправка). Разрешить агентам делать это в этой рабочей области?`,
    origin: 'Это начали не вы, а агент. Вопрос появится снова после обновления или при новом разрешении.',
    buttons: ['Не разрешать', 'Разрешить'],
  },
  'vi-VN': {
    title: 'Agent muốn thao tác trang web',
    message: (tool, name, version) =>
      `Một agent yêu cầu dùng ${tool} của ${name} ${version}, công cụ này thao tác trên trang web (nhấp, nhập, gửi). Cho phép agent làm việc này trong workspace này?`,
    origin: 'Việc này do agent bắt đầu, không phải bạn. Bạn sẽ được hỏi lại sau khi cập nhật hoặc có quyền mới.',
    buttons: ['Không cho phép', 'Cho phép'],
  },
}

/** The DB3 first-write question for a Navide plugin whose tools drive web
 *  pages rather than change files. `tool` is already display-safe. */
export function webAgentWritePrompt(
  locale: SupportedLocale,
  tool: string,
  name: string,
  version: string,
): { title: string; message: string; origin: string; buttons: [string, string] } {
  const strings = hostStrings(WRITE_PROMPT, locale)
  return {
    title: strings.title,
    message: strings.message(tool, name, version),
    origin: strings.origin,
    buttons: strings.buttons,
  }
}
