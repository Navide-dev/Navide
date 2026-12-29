import { hostStrings, type HostStringTable, type SupportedLocale } from './hostLocale'

/**
 * Main-process text for what a third-party Navide plugin asks the Host to do
 * on the user's behalf (API 1.5.0, Navide 0.2.53): publish a plan document
 * through their Navide Cloud account, post its link to a chat, or add
 * shortcuts. Every one is confirmed by the user each time; Navide's own
 * packages are not asked (their behaviour is unchanged).
 */

export interface ShareFindingSummary {
  line: number
  category: string
  /** 'masked' (replaced by [redacted] before upload) or 'warned' (sent as is). */
  action: string
}

export interface SharePublishPrompt {
  pluginName: string
  packageVersion: string
  fileName: string
  title: string
  findings: readonly ShareFindingSummary[]
  requireLogin?: boolean
  /** When the link would expire (ISO 8601). */
  expiresAt: string
}

export interface ShareChatPrompt {
  pluginName: string
  title: string
  /** The chat's name and platform, or null for the user's default chat. */
  chat: { name: string; platform: string } | null
}

export interface KeybindingProposalPrompt {
  pluginName: string
  packageVersion: string
  additions: ReadonlyArray<{ key: string; command: string; title: string }>
}

export interface PromptText {
  title: string
  message: string
  detail: string
  buttons: [string, string]
  checkboxLabel?: string
  /** A third button that opens the document and asks again. */
  openLabel?: string
}

interface Strings {
  publishTitle: string
  publishMessage: (plugin: string, version: string, title: string, file: string) => string
  masked: (lines: string) => string
  warned: (lines: string) => string
  clean: string
  linkWho: (requireLogin: boolean, expires: string) => string
  pluginGetsLink: string
  publishButtons: [string, string]
  openDocument: string
  warnedCheckbox: string
  chatTitle: string
  chatMessage: (plugin: string, title: string, chat: string) => string
  defaultChat: string
  chatDetail: string
  chatButtons: [string, string]
  keysTitle: string
  keysMessage: (plugin: string, version: string) => string
  keysDetail: string
  keysButtons: [string, string]
  flaggedLines: string
  contentToPublish: string
  warnedSummary: (count: number) => string
  warnedLine: (line: number, category: string) => string
}

const STRINGS: HostStringTable<Strings> = {
  'en-US': {
    publishTitle: 'Publish to Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} wants to publish "${title}" (${file}) through your Navide Cloud account.`,
    masked: (lines) => `Navide replaced what looked like credentials with [redacted] before uploading: ${lines}.`,
    warned: (lines) => `Possible secrets Navide could not confirm are published as they are: ${lines}. Check these lines before you publish.`,
    clean: 'Navide\'s credential scan found nothing to mask.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Anyone with the link who signs in can open it until ${expires}.`
      : `Anyone with the link can open it until ${expires}.`,
    pluginGetsLink: 'This Navide plugin receives the link. You are asked every time it publishes.',
    publishButtons: ['Don\'t publish', 'Publish'],
    openDocument: 'Open document first',
    warnedCheckbox: 'I checked the flagged lines and want to publish them',
    chatTitle: 'Post the link to a chat',
    chatMessage: (plugin, title, chat) => `${plugin} also wants to post the link to "${title}" to ${chat}.`,
    defaultChat: 'your chat',
    chatDetail: 'Everyone in that chat can open the document.',
    chatButtons: ['Don\'t publish', 'Publish and post'],
    keysTitle: 'Add shortcuts',
    keysMessage: (plugin, version) => `${plugin} ${version} wants to add these shortcuts for its own commands:`,
    keysDetail: 'None of these keys is used by Navide or by your own shortcuts. You can change or remove them in Settings → Shortcuts.',
    keysButtons: ['Don\'t add', 'Add'],
    flaggedLines: 'Flagged lines:',
    contentToPublish: 'What is published:',
    warnedSummary: (count) => count === 1
      ? '1 line may hold a secret and is not shown here.'
      : `${count} lines may hold a secret and are not shown here.`,
    warnedLine: (line, category) => `Line ${line}: possible ${category}`,
  },
  'zh-TW': {
    publishTitle: '發佈到 Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} 要透過你的 Navide Cloud 帳號發佈「${title}」（${file}）。`,
    masked: (lines) => `看起來像憑證的內容，Navide 已在上傳前換成 [redacted]：${lines}。`,
    warned: (lines) => `Navide 無法確認的疑似機密會照原樣發佈：${lines}。發佈前請先檢查這幾行。`,
    clean: 'Navide 的憑證掃描沒有找到需要遮蔽的內容。',
    linkWho: (requireLogin, expires) => requireLogin
      ? `${expires} 之前，拿到連結並登入的人都能打開。`
      : `${expires} 之前，拿到連結的人都能打開。`,
    pluginGetsLink: '這個 Navide 外掛會拿到連結。它每次發佈都會再問你。',
    publishButtons: ['不發佈', '發佈'],
    openDocument: '先開啟文件',
    warnedCheckbox: '我已檢查標出的幾行，確定要發佈',
    chatTitle: '把連結貼到聊天',
    chatMessage: (plugin, title, chat) => `${plugin} 還要把「${title}」的連結貼到 ${chat}。`,
    defaultChat: '你的聊天',
    chatDetail: '那個聊天裡的每個人都能打開這份文件。',
    chatButtons: ['不發佈', '發佈並貼上'],
    keysTitle: '新增快捷鍵',
    keysMessage: (plugin, version) => `${plugin} ${version} 要為它自己的指令新增這些快捷鍵：`,
    keysDetail: '這些按鍵都沒有被 Navide 或你自訂的快捷鍵使用。之後可以到「設定 → 快捷鍵」修改或移除。',
    keysButtons: ['不新增', '新增'],
    flaggedLines: '標出的幾行：',
    contentToPublish: '要發佈的內容：',
    warnedSummary: (count) => `有 ${count} 行可能含機密，沒有顯示在這裡。`,
    warnedLine: (line, category) => `第 ${line} 行：疑似 ${category}`,
  },
  'ja-JP': {
    publishTitle: 'Navide Cloud に公開',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} が、あなたの Navide Cloud アカウントで「${title}」（${file}）を公開しようとしています。`,
    masked: (lines) => `資格情報らしい内容は、アップロード前に Navide が [redacted] に置き換えました：${lines}。`,
    warned: (lines) => `Navide が確認できなかった機密の可能性がある内容は、そのまま公開されます：${lines}。公開する前にこれらの行を確認してください。`,
    clean: 'Navide の資格情報スキャンでは、置き換える内容は見つかりませんでした。',
    linkWho: (requireLogin, expires) => requireLogin
      ? `${expires} まで、リンクを持っていてサインインした人なら誰でも開けます。`
      : `${expires} まで、リンクを持っている人なら誰でも開けます。`,
    pluginGetsLink: 'この Navide プラグインはリンクを受け取ります。公開するたびに確認します。',
    publishButtons: ['公開しない', '公開'],
    openDocument: '先にドキュメントを開く',
    warnedCheckbox: '示された行を確認し、公開します',
    chatTitle: 'リンクをチャットに投稿',
    chatMessage: (plugin, title, chat) => `${plugin} は「${title}」のリンクを ${chat} にも投稿しようとしています。`,
    defaultChat: 'あなたのチャット',
    chatDetail: 'そのチャットの全員がこのドキュメントを開けます。',
    chatButtons: ['公開しない', '公開して投稿'],
    keysTitle: 'ショートカットを追加',
    keysMessage: (plugin, version) => `${plugin} ${version} が、自分のコマンドに次のショートカットを追加しようとしています：`,
    keysDetail: 'どのキーも Navide やあなたのショートカットでは使われていません。「設定 → ショートカット」で変更や削除ができます。',
    keysButtons: ['追加しない', '追加'],
    flaggedLines: '示された行：',
    contentToPublish: '公開される内容：',
    warnedSummary: (count) => `機密を含む可能性がある ${count} 行は、ここには表示していません。`,
    warnedLine: (line, category) => `${line} 行目：${category} の疑い`,
  },
  'zh-CN': {
    publishTitle: '发布到 Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} 要通过你的 Navide Cloud 账号发布“${title}”（${file}）。`,
    masked: (lines) => `看起来像凭据的内容，Navide 已在上传前换成 [redacted]：${lines}。`,
    warned: (lines) => `Navide 无法确认的疑似机密会照原样发布：${lines}。发布前请先检查这几行。`,
    clean: 'Navide 的凭据扫描没有找到需要遮蔽的内容。',
    linkWho: (requireLogin, expires) => requireLogin
      ? `${expires} 之前，拿到链接并登录的人都能打开。`
      : `${expires} 之前，拿到链接的人都能打开。`,
    pluginGetsLink: '这个 Navide 插件会拿到链接。它每次发布都会再问你。',
    publishButtons: ['不发布', '发布'],
    openDocument: '先打开文档',
    warnedCheckbox: '我已检查标出的几行，确定要发布',
    chatTitle: '把链接发到聊天',
    chatMessage: (plugin, title, chat) => `${plugin} 还要把“${title}”的链接发到 ${chat}。`,
    defaultChat: '你的聊天',
    chatDetail: '那个聊天里的每个人都能打开这份文档。',
    chatButtons: ['不发布', '发布并发到聊天'],
    keysTitle: '添加快捷键',
    keysMessage: (plugin, version) => `${plugin} ${version} 要为它自己的命令添加这些快捷键：`,
    keysDetail: '这些按键都没有被 Navide 或你自定义的快捷键使用。之后可以到“设置 → 快捷键”修改或移除。',
    keysButtons: ['不添加', '添加'],
    flaggedLines: '标出的几行：',
    contentToPublish: '要发布的内容：',
    warnedSummary: (count) => `有 ${count} 行可能含机密，没有显示在这里。`,
    warnedLine: (line, category) => `第 ${line} 行：疑似 ${category}`,
  },
  'ko-KR': {
    publishTitle: 'Navide Cloud에 게시',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version}에서 내 Navide Cloud 계정으로 "${title}"(${file})을(를) 게시하려고 해요.`,
    masked: (lines) => `자격 증명으로 보이는 내용은 업로드 전에 Navide가 [redacted]로 바꿨어요: ${lines}.`,
    warned: (lines) => `Navide가 확인하지 못한 비밀 정보 의심 내용은 그대로 게시돼요: ${lines}. 게시하기 전에 이 줄들을 확인하세요.`,
    clean: 'Navide의 자격 증명 검사에서 가릴 내용을 찾지 못했어요.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `${expires}까지 링크를 받고 로그인한 사람은 누구나 열 수 있어요.`
      : `${expires}까지 링크를 받은 사람은 누구나 열 수 있어요.`,
    pluginGetsLink: '이 Navide 플러그인이 링크를 받아요. 게시할 때마다 다시 물어봐요.',
    publishButtons: ['게시 안 함', '게시'],
    openDocument: '먼저 문서 열기',
    warnedCheckbox: '표시된 줄을 확인했으며 게시할게요',
    chatTitle: '채팅에 링크 올리기',
    chatMessage: (plugin, title, chat) => `${plugin}에서 "${title}" 링크를 ${chat}에도 올리려고 해요.`,
    defaultChat: '내 채팅',
    chatDetail: '그 채팅에 있는 모든 사람이 이 문서를 열 수 있어요.',
    chatButtons: ['게시 안 함', '게시하고 올리기'],
    keysTitle: '단축키 추가',
    keysMessage: (plugin, version) => `${plugin} ${version}에서 자체 명령에 다음 단축키를 추가하려고 해요:`,
    keysDetail: '이 키들은 Navide나 직접 설정한 단축키에서 쓰이지 않아요. 설정 → 단축키에서 바꾸거나 제거할 수 있어요.',
    keysButtons: ['추가 안 함', '추가'],
    flaggedLines: '표시된 줄:',
    contentToPublish: '게시되는 내용:',
    warnedSummary: (count) => `비밀 정보가 있을 수 있는 ${count}줄은 여기에 표시하지 않았어요.`,
    warnedLine: (line, category) => `${line}번째 줄: ${category} 의심`,
  },
  'de-DE': {
    publishTitle: 'In Navide Cloud veröffentlichen',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} möchte „${title}“ (${file}) über Ihr Navide-Cloud-Konto veröffentlichen.`,
    masked: (lines) => `Was nach Zugangsdaten aussah, hat Navide vor dem Hochladen durch [redacted] ersetzt: ${lines}.`,
    warned: (lines) => `Mögliche Geheimnisse, die Navide nicht bestätigen konnte, werden unverändert veröffentlicht: ${lines}. Prüfen Sie diese Zeilen vor dem Veröffentlichen.`,
    clean: 'Die Zugangsdatenprüfung von Navide hat nichts gefunden, was maskiert werden müsste.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Bis ${expires} kann jede Person mit dem Link, die sich anmeldet, das Dokument öffnen.`
      : `Bis ${expires} kann jede Person mit dem Link das Dokument öffnen.`,
    pluginGetsLink: 'Dieses Navide-Plug-in erhält den Link. Sie werden bei jeder Veröffentlichung gefragt.',
    publishButtons: ['Nicht veröffentlichen', 'Veröffentlichen'],
    openDocument: 'Zuerst Dokument öffnen',
    warnedCheckbox: 'Ich habe die markierten Zeilen geprüft und möchte sie veröffentlichen',
    chatTitle: 'Link in einem Chat posten',
    chatMessage: (plugin, title, chat) => `${plugin} möchte den Link zu „${title}“ außerdem hier posten: ${chat}.`,
    defaultChat: 'Ihr Chat',
    chatDetail: 'Alle in diesem Chat können das Dokument öffnen.',
    chatButtons: ['Nicht veröffentlichen', 'Veröffentlichen und posten'],
    keysTitle: 'Tastenkombinationen hinzufügen',
    keysMessage: (plugin, version) => `${plugin} ${version} möchte diese Tastenkombinationen für die eigenen Befehle hinzufügen:`,
    keysDetail: 'Keine dieser Tasten wird von Navide oder Ihren eigenen Tastenkombinationen verwendet. Sie können sie unter Einstellungen → Tastenkombinationen ändern oder entfernen.',
    keysButtons: ['Nicht hinzufügen', 'Hinzufügen'],
    flaggedLines: 'Markierte Zeilen:',
    contentToPublish: 'Was veröffentlicht wird:',
    warnedSummary: (count) => count === 1
      ? '1 Zeile enthält möglicherweise ein Geheimnis und wird hier nicht angezeigt.'
      : `${count} Zeilen enthalten möglicherweise Geheimnisse und werden hier nicht angezeigt.`,
    warnedLine: (line, category) => `Zeile ${line}: möglicherweise ${category}`,
  },
  'fr-FR': {
    publishTitle: 'Publier sur Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} veut publier « ${title} » (${file}) avec votre compte Navide Cloud.`,
    masked: (lines) => `Navide a remplacé ce qui ressemblait à des identifiants par [redacted] avant l’envoi : ${lines}.`,
    warned: (lines) => `Les secrets possibles que Navide n’a pas pu confirmer sont publiés tels quels : ${lines}. Vérifiez ces lignes avant de publier.`,
    clean: 'L’analyse des identifiants de Navide n’a rien trouvé à masquer.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Toute personne qui a le lien et se connecte peut l’ouvrir jusqu’au ${expires}.`
      : `Toute personne qui a le lien peut l’ouvrir jusqu’au ${expires}.`,
    pluginGetsLink: 'Ce plugin Navide reçoit le lien. La question vous est posée à chaque publication.',
    publishButtons: ['Ne pas publier', 'Publier'],
    openDocument: 'Ouvrir d’abord le document',
    warnedCheckbox: 'J’ai vérifié les lignes signalées et je veux les publier',
    chatTitle: 'Poster le lien dans une discussion',
    chatMessage: (plugin, title, chat) => `${plugin} veut aussi poster le lien de « ${title} » ici : ${chat}.`,
    defaultChat: 'votre discussion',
    chatDetail: 'Tous les membres de cette discussion peuvent ouvrir le document.',
    chatButtons: ['Ne pas publier', 'Publier et poster'],
    keysTitle: 'Ajouter des raccourcis',
    keysMessage: (plugin, version) => `${plugin} ${version} veut ajouter ces raccourcis pour ses propres commandes :`,
    keysDetail: 'Aucune de ces touches n’est utilisée par Navide ni par vos propres raccourcis. Vous pouvez les modifier ou les retirer dans Paramètres → Raccourcis.',
    keysButtons: ['Ne pas ajouter', 'Ajouter'],
    flaggedLines: 'Lignes signalées :',
    contentToPublish: 'Contenu publié :',
    warnedSummary: (count) => count === 1
      ? '1 ligne contient peut-être un secret et n’est pas affichée ici.'
      : `${count} lignes contiennent peut-être un secret et ne sont pas affichées ici.`,
    warnedLine: (line, category) => `Ligne ${line} : ${category} possible`,
  },
  'es-ES': {
    publishTitle: 'Publicar en Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} quiere publicar «${title}» (${file}) con tu cuenta de Navide Cloud.`,
    masked: (lines) => `Navide sustituyó por [redacted] lo que parecían credenciales antes de subirlo: ${lines}.`,
    warned: (lines) => `Los posibles secretos que Navide no pudo confirmar se publican tal cual: ${lines}. Revisa estas líneas antes de publicar.`,
    clean: 'El análisis de credenciales de Navide no encontró nada que ocultar.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Cualquiera que tenga el enlace e inicie sesión puede abrirlo hasta esta fecha: ${expires}.`
      : `Cualquiera que tenga el enlace puede abrirlo hasta esta fecha: ${expires}.`,
    pluginGetsLink: 'Este complemento de Navide recibe el enlace. Se te pregunta cada vez que publica.',
    publishButtons: ['No publicar', 'Publicar'],
    openDocument: 'Abrir antes el documento',
    warnedCheckbox: 'He revisado las líneas marcadas y quiero publicarlas',
    chatTitle: 'Enviar el enlace a un chat',
    chatMessage: (plugin, title, chat) => `${plugin} también quiere enviar el enlace a «${title}» a este chat: ${chat}.`,
    defaultChat: 'tu chat',
    chatDetail: 'Todas las personas de ese chat pueden abrir el documento.',
    chatButtons: ['No publicar', 'Publicar y enviar'],
    keysTitle: 'Añadir atajos',
    keysMessage: (plugin, version) => `${plugin} ${version} quiere añadir estos atajos para sus propios comandos:`,
    keysDetail: 'Ni Navide ni tus propios atajos usan ninguna de estas teclas. Puedes cambiarlas o quitarlas en Ajustes → Atajos.',
    keysButtons: ['No añadir', 'Añadir'],
    flaggedLines: 'Líneas marcadas:',
    contentToPublish: 'Lo que se publica:',
    warnedSummary: (count) => count === 1
      ? '1 línea puede contener un secreto y no se muestra aquí.'
      : `${count} líneas pueden contener un secreto y no se muestran aquí.`,
    warnedLine: (line, category) => `Línea ${line}: posible ${category}`,
  },
  'pt-BR': {
    publishTitle: 'Publicar no Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} quer publicar “${title}” (${file}) pela sua conta do Navide Cloud.`,
    masked: (lines) => `O Navide substituiu por [redacted] o que parecia ser credencial antes do envio: ${lines}.`,
    warned: (lines) => `Possíveis segredos que o Navide não conseguiu confirmar são publicados como estão: ${lines}. Confira estas linhas antes de publicar.`,
    clean: 'A verificação de credenciais do Navide não encontrou nada para mascarar.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Qualquer pessoa com o link que entrar na conta pode abri-lo até ${expires}.`
      : `Qualquer pessoa com o link pode abri-lo até ${expires}.`,
    pluginGetsLink: 'Este plug-in do Navide recebe o link. Você é consultado a cada publicação.',
    publishButtons: ['Não publicar', 'Publicar'],
    openDocument: 'Abrir o documento primeiro',
    warnedCheckbox: 'Conferi as linhas sinalizadas e quero publicá-las',
    chatTitle: 'Enviar o link para um chat',
    chatMessage: (plugin, title, chat) => `${plugin} também quer enviar o link de “${title}” para este chat: ${chat}.`,
    defaultChat: 'seu chat',
    chatDetail: 'Todas as pessoas desse chat podem abrir o documento.',
    chatButtons: ['Não publicar', 'Publicar e enviar'],
    keysTitle: 'Adicionar atalhos',
    keysMessage: (plugin, version) => `${plugin} ${version} quer adicionar estes atalhos para os próprios comandos:`,
    keysDetail: 'Nenhuma destas teclas é usada pelo Navide nem pelos seus atalhos. Você pode alterá-las ou removê-las em Configurações → Atalhos.',
    keysButtons: ['Não adicionar', 'Adicionar'],
    flaggedLines: 'Linhas sinalizadas:',
    contentToPublish: 'O que será publicado:',
    warnedSummary: (count) => count === 1
      ? '1 linha pode conter um segredo e não é mostrada aqui.'
      : `${count} linhas podem conter um segredo e não são mostradas aqui.`,
    warnedLine: (line, category) => `Linha ${line}: possível ${category}`,
  },
  'ru-RU': {
    publishTitle: 'Опубликовать в Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} хочет опубликовать «${title}» (${file}) через ваш аккаунт Navide Cloud.`,
    masked: (lines) => `То, что похоже на учётные данные, Navide перед загрузкой заменил на [redacted]: ${lines}.`,
    warned: (lines) => `Возможные секреты, которые Navide не смог подтвердить, публикуются как есть: ${lines}. Проверьте эти строки перед публикацией.`,
    clean: 'Проверка учётных данных Navide не нашла ничего, что нужно скрыть.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Любой, у кого есть ссылка, сможет открыть документ после входа. Срок: до ${expires}.`
      : `Любой, у кого есть ссылка, сможет открыть документ. Срок: до ${expires}.`,
    pluginGetsLink: 'Этот плагин Navide получает ссылку. Вопрос задаётся при каждой публикации.',
    publishButtons: ['Не публиковать', 'Опубликовать'],
    openDocument: 'Сначала открыть документ',
    warnedCheckbox: 'Отмеченные строки проверены, их можно опубликовать',
    chatTitle: 'Отправить ссылку в чат',
    chatMessage: (plugin, title, chat) => `${plugin} также хочет отправить ссылку на «${title}» в чат: ${chat}.`,
    defaultChat: 'ваш чат',
    chatDetail: 'Все участники этого чата смогут открыть документ.',
    chatButtons: ['Не публиковать', 'Опубликовать и отправить'],
    keysTitle: 'Добавить сочетания клавиш',
    keysMessage: (plugin, version) => `${plugin} ${version} хочет добавить эти сочетания клавиш для своих команд:`,
    keysDetail: 'Ни Navide, ни ваши собственные сочетания не используют эти клавиши. Изменить или удалить их можно в разделе Настройки → Сочетания клавиш.',
    keysButtons: ['Не добавлять', 'Добавить'],
    flaggedLines: 'Отмеченные строки:',
    contentToPublish: 'Что публикуется:',
    warnedSummary: (count) => `Строки, где может быть секрет, здесь не показаны: ${count}.`,
    warnedLine: (line, category) => `Строка ${line}: возможно, ${category}`,
  },
  'vi-VN': {
    publishTitle: 'Đăng lên Navide Cloud',
    publishMessage: (plugin, version, title, file) =>
      `${plugin} ${version} muốn đăng “${title}” (${file}) qua tài khoản Navide Cloud của bạn.`,
    masked: (lines) => `Navide đã thay nội dung trông giống thông tin xác thực bằng [redacted] trước khi tải lên: ${lines}.`,
    warned: (lines) => `Những nội dung có thể là bí mật mà Navide không xác nhận được sẽ được đăng nguyên trạng: ${lines}. Hãy kiểm tra các dòng này trước khi đăng.`,
    clean: 'Lần quét thông tin xác thực của Navide không tìm thấy gì cần che.',
    linkWho: (requireLogin, expires) => requireLogin
      ? `Bất kỳ ai có liên kết và đăng nhập đều mở được cho đến ${expires}.`
      : `Bất kỳ ai có liên kết đều mở được cho đến ${expires}.`,
    pluginGetsLink: 'Plugin Navide này nhận được liên kết. Bạn được hỏi mỗi lần nó đăng.',
    publishButtons: ['Không đăng', 'Đăng'],
    openDocument: 'Mở tài liệu trước',
    warnedCheckbox: 'Tôi đã kiểm tra các dòng được đánh dấu và muốn đăng chúng',
    chatTitle: 'Gửi liên kết vào cuộc trò chuyện',
    chatMessage: (plugin, title, chat) => `${plugin} cũng muốn gửi liên kết của “${title}” vào ${chat}.`,
    defaultChat: 'cuộc trò chuyện của bạn',
    chatDetail: 'Mọi người trong cuộc trò chuyện đó đều mở được tài liệu.',
    chatButtons: ['Không đăng', 'Đăng và gửi'],
    keysTitle: 'Thêm phím tắt',
    keysMessage: (plugin, version) => `${plugin} ${version} muốn thêm các phím tắt này cho các lệnh của chính nó:`,
    keysDetail: 'Navide và các phím tắt của bạn đều không dùng những phím này. Bạn có thể đổi hoặc gỡ chúng trong Cài đặt → Phím tắt.',
    keysButtons: ['Không thêm', 'Thêm'],
    flaggedLines: 'Các dòng được đánh dấu:',
    contentToPublish: 'Nội dung được đăng:',
    warnedSummary: (count) => `Có ${count} dòng có thể chứa bí mật và không được hiển thị ở đây.`,
    warnedLine: (line, category) => `Dòng ${line}: có thể là ${category}`,
  },
}

/** The expiry as a date and time in the user's language. */
function expiryText(locale: SupportedLocale, iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return iso
  return new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function lineList(findings: readonly ShareFindingSummary[]): string {
  return findings.map((finding) => `L${finding.line} (${finding.category})`).join(', ')
}

/** True when the user must tick the checkbox before Publish counts. */
export function shareNeedsWarnedConfirmation(findings: readonly ShareFindingSummary[]): boolean {
  return findings.some((finding) => finding.action !== 'masked')
}

export function sharePublishPromptText(locale: SupportedLocale, prompt: SharePublishPrompt): PromptText {
  const t = hostStrings(STRINGS, locale)
  const masked = prompt.findings.filter((finding) => finding.action === 'masked')
  const warned = prompt.findings.filter((finding) => finding.action !== 'masked')
  const scan = [
    ...(masked.length ? [t.masked(lineList(masked))] : []),
    ...(warned.length ? [t.warned(lineList(warned))] : []),
    ...(prompt.findings.length ? [] : [t.clean]),
  ]
  return {
    title: t.publishTitle,
    message: t.publishMessage(prompt.pluginName, prompt.packageVersion, prompt.title, prompt.fileName),
    detail: [...scan, t.linkWho(prompt.requireLogin === true, expiryText(locale, prompt.expiresAt)), t.pluginGetsLink].join('\n\n'),
    buttons: t.publishButtons,
    openLabel: t.openDocument,
    ...(warned.length ? { checkboxLabel: t.warnedCheckbox } : {}),
  }
}

const REDACTED_LINE = '[redacted]'

/** T4: the publish question on the confirmation card. Besides the dialog's
 *  text, the card carries what is published, line by line, and each flagged
 *  line. `source` is the masked text that is published (masked values are
 *  already [redacted] in it), or null when the backend did not send it (the
 *  card then says what the dialog said). A line with a masked finding shows
 *  as [redacted] whole. A line Navide only warned about may hold a secret the
 *  scan could not confirm, and a card can go to a chat: its text is never on
 *  the card, only a line saying so, and a summary of them comes first. */
export function sharePublishCardLines(
  locale: SupportedLocale,
  prompt: SharePublishPrompt,
  source: string | null,
): string[] {
  const t = hostStrings(STRINGS, locale)
  const text = sharePublishPromptText(locale, prompt)
  const warned = new Map<number, string>()
  for (const finding of prompt.findings) {
    if (finding.action !== 'masked' && !warned.has(finding.line)) warned.set(finding.line, finding.category)
  }
  const lines = [
    ...(warned.size ? [t.warnedSummary(warned.size)] : []),
    text.message,
    ...text.detail.split('\n'),
  ]
  if (source === null) return lines
  const masked = new Set(prompt.findings.filter((finding) => finding.action === 'masked').map((finding) => finding.line))
  const shown = source.split('\n').map((line, index) => {
    const category = warned.get(index + 1)
    if (category !== undefined) return t.warnedLine(index + 1, category)
    return masked.has(index + 1) ? REDACTED_LINE : line
  })
  if (prompt.findings.length) {
    lines.push('', t.flaggedLines)
    for (const finding of prompt.findings) {
      lines.push(finding.action === 'masked'
        ? `L${finding.line} (${finding.category}): ${REDACTED_LINE}`
        : t.warnedLine(finding.line, finding.category))
    }
  }
  lines.push('', t.contentToPublish, ...shown)
  return lines
}

export function shareChatPromptText(locale: SupportedLocale, prompt: ShareChatPrompt): PromptText {
  const t = hostStrings(STRINGS, locale)
  const chat = prompt.chat ? `${prompt.chat.name} (${prompt.chat.platform})` : t.defaultChat
  return {
    title: t.chatTitle,
    message: t.chatMessage(prompt.pluginName, prompt.title, chat),
    detail: t.chatDetail,
    buttons: t.chatButtons,
  }
}

export function keybindingProposalPromptText(locale: SupportedLocale, prompt: KeybindingProposalPrompt): PromptText {
  const t = hostStrings(STRINGS, locale)
  return {
    title: t.keysTitle,
    message: t.keysMessage(prompt.pluginName, prompt.packageVersion),
    detail: [
      prompt.additions.map((addition) => `${addition.key}  →  ${addition.title} (${addition.command})`).join('\n'),
      t.keysDetail,
    ].join('\n\n'),
    buttons: t.keysButtons,
  }
}
