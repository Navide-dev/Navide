// User confirmations a third-party Navide plugin's request needs before the
// Host acts on it (G5/G6, 0.2.53): adding or binding a Git account, the first
// time one Git account's credential is used for that plugin, and sending a
// cloud issue to an agent pane. Navide's own packages never ask: their
// behaviour is unchanged.
//
// The dialog text names the account by label, host and user name only. The
// token never reaches this module.

import { PluginFactoryOptOutStore } from './pluginFactoryOptOutStore'
import { hostStrings, type HostStringTable } from '../hostLocale'

/** Who asks: the manifest's name and publisher, and its id. */
interface PluginIdentity {
  pluginId: string
  pluginName: string
  publisher?: string
}

export type PluginUserConsentRequest = PluginIdentity & (
  | { kind: 'gitAccountAdd'; label: string; host: string; username: string }
  | { kind: 'gitAccountBind'; label: string; host: string; username: string; workspacePath: string }
  | { kind: 'gitAccountUse'; label: string; host: string; username: string; workspacePath: string }
  | {
      kind: 'dispatchIssue'
      issue: string
      target: string
      /** Everything the agent receives, unshortened. */
      fullText: string
      commentCount: number
      url: string
    }
  | { kind: 'spawnForIssue'; issue: string; target: string; mode: string; url: string }
)

/** Identical requests share one open dialog and its answer; a request that
 *  differs in any field (another account, issue or target) gets its own. */
export function pluginConsentKey(request: PluginUserConsentRequest): string {
  return JSON.stringify(Object.entries(request).sort(([a], [b]) => a.localeCompare(b)))
}

export const GIT_ACCOUNT_USE_CONSENT_FILE = '.navide-git-account-consents.json'

const SEPARATOR = '\n'

/** Which Git accounts the user let a third-party plugin use, one entry per
 *  plugin and account. Absent, unreadable or malformed reads as "not yet". */
export class GitAccountUseConsentStore {
  private readonly store: PluginFactoryOptOutStore

  constructor(root: string) {
    this.store = new PluginFactoryOptOutStore(root, GIT_ACCOUNT_USE_CONSENT_FILE)
  }

  has(pluginId: string, accountId: string): boolean {
    return this.store.has(`${pluginId}${SEPARATOR}${accountId}`)
  }

  add(pluginId: string, accountId: string): void {
    this.store.add(`${pluginId}${SEPARATOR}${accountId}`)
  }

  /** Forget every plugin's approval of one account (its host changed). */
  removeAccount(accountId: string): void {
    for (const key of this.store.list()) {
      if (key.endsWith(`${SEPARATOR}${accountId}`)) this.store.remove(key)
    }
  }

  /** Forget every account of one plugin (uninstall). */
  removePlugin(pluginId: string): void {
    for (const key of this.store.list()) {
      if (key.startsWith(`${pluginId}${SEPARATOR}`)) this.store.remove(key)
    }
  }
}

interface ConsentStrings {
  title: string
  gitAccountAdd: (plugin: string, account: string) => string
  gitAccountBind: (plugin: string, account: string) => string
  gitAccountUse: (plugin: string, account: string) => string
  gitAccountDetail: string
  dispatchIssue: (plugin: string, issue: string, target: string) => string
  spawnForIssue: (plugin: string, issue: string, target: string) => string
  issueDetail: string
  issueText: (count: number) => string
  issueTextLong: (count: number, length: number, shown: number) => string
  viewFullText: string
  issueMode: (mode: string) => string
  deny: string
  allow: string
}

const CONSENT_STRINGS: HostStringTable<ConsentStrings> = {
  'en-US': {
    title: 'Navide plugin request',
    gitAccountAdd: (plugin, account) => `Allow ${plugin} to save the Git account ${account}?`,
    gitAccountBind: (plugin, account) => `Allow ${plugin} to use the Git account ${account} for this project?`,
    gitAccountUse: (plugin, account) => `Allow ${plugin} to push and pull with the Git account ${account}?`,
    gitAccountDetail: 'Navide sends the requests with the account itself; the Navide plugin never sees the token. You are asked once per account.',
    dispatchIssue: (plugin, issue, target) => `Allow ${plugin} to send ${issue} to the agent pane ${target}?`,
    spawnForIssue: (plugin, issue, target) => `Allow ${plugin} to open a ${target} pane for ${issue}?`,
    issueDetail: 'The agent receives this text as its task. You are asked every time.',
    issueText: (count) => `What the agent receives (${count} comments included):`,
    issueTextLong: (count, length, shown) =>
      `What the agent receives is ${length} characters with ${count} comments; the first ${shown} are below. Choose View full text to read all of it before you decide.`,
    viewFullText: 'View full text',
    issueMode: (mode) => `Mode: ${mode === 'auto' ? 'autonomous, no approval step' : 'guided, stops for your approval'}`,
    deny: 'Don\'t allow',
    allow: 'Allow',
  },
  'zh-TW': {
    title: 'Navide 外掛的請求',
    gitAccountAdd: (plugin, account) => `允許 ${plugin} 儲存 Git 帳號 ${account}？`,
    gitAccountBind: (plugin, account) => `允許 ${plugin} 讓這個專案使用 Git 帳號 ${account}？`,
    gitAccountUse: (plugin, account) => `允許 ${plugin} 用 Git 帳號 ${account} 推送與拉取？`,
    gitAccountDetail: '由 Navide 用這個帳號代發請求，Navide 外掛看不到 token。每個帳號只會問一次。',
    dispatchIssue: (plugin, issue, target) => `允許 ${plugin} 把 ${issue} 送給 agent 分格 ${target}？`,
    spawnForIssue: (plugin, issue, target) => `允許 ${plugin} 為 ${issue} 開一個 ${target} 分格？`,
    issueDetail: 'agent 會把這段內容當成工作。每次都會詢問。',
    issueText: (count) => `agent 會收到的完整內容（含 ${count} 則留言）：`,
    issueTextLong: (count, length, shown) =>
      `agent 會收到 ${length} 字，含 ${count} 則留言；下面是前 ${shown} 字。請按「看全文」讀完全部再決定。`,
    viewFullText: '看全文',
    issueMode: (mode) => `模式：${mode === 'auto' ? '自動，不等你核准' : '引導，會停下來等你核准'}`,
    deny: '不允許',
    allow: '允許',
  },
  'ja-JP': {
    title: 'Navide プラグインからの要求',
    gitAccountAdd: (plugin, account) => `${plugin} に Git アカウント ${account} の保存を許可しますか？`,
    gitAccountBind: (plugin, account) => `${plugin} がこのプロジェクトで Git アカウント ${account} を使うことを許可しますか？`,
    gitAccountUse: (plugin, account) => `${plugin} が Git アカウント ${account} でプッシュとプルを行うことを許可しますか？`,
    gitAccountDetail: 'リクエストは Navide がこのアカウントで送信します。Navide プラグインはトークンを見られません。確認はアカウントごとに一度だけです。',
    dispatchIssue: (plugin, issue, target) => `${plugin} が ${issue} を agent ペイン ${target} に送ることを許可しますか？`,
    spawnForIssue: (plugin, issue, target) => `${plugin} が ${issue} のために ${target} ペインを開くことを許可しますか？`,
    issueDetail: 'agent はこの内容をタスクとして受け取ります。毎回確認します。',
    issueText: (count) => `agent が受け取る内容のすべて（コメント ${count} 件を含む）：`,
    issueTextLong: (count, length, shown) =>
      `agent が受け取るのは ${length} 文字（コメント ${count} 件を含む）で、以下は先頭 ${shown} 文字です。「全文を表示」ですべて読んでから決めてください。`,
    viewFullText: '全文を表示',
    issueMode: (mode) => `モード：${mode === 'auto' ? '自動（承認を待ちません）' : 'ガイド（承認を待ちます）'}`,
    deny: '許可しない',
    allow: '許可',
  },
  'zh-CN': {
    title: 'Navide 插件的请求',
    gitAccountAdd: (plugin, account) => `允许 ${plugin} 保存 Git 账号 ${account}？`,
    gitAccountBind: (plugin, account) => `允许 ${plugin} 让这个项目使用 Git 账号 ${account}？`,
    gitAccountUse: (plugin, account) => `允许 ${plugin} 用 Git 账号 ${account} 推送与拉取？`,
    gitAccountDetail: '由 Navide 用这个账号代发请求，Navide 插件看不到 token。每个账号只会问一次。',
    dispatchIssue: (plugin, issue, target) => `允许 ${plugin} 把 ${issue} 发送给 agent 分格 ${target}？`,
    spawnForIssue: (plugin, issue, target) => `允许 ${plugin} 为 ${issue} 开一个 ${target} 分格？`,
    issueDetail: 'agent 会把这段内容当成任务。每次都会询问。',
    issueText: (count) => `agent 会收到的完整内容（含 ${count} 条评论）：`,
    issueTextLong: (count, length, shown) =>
      `agent 会收到 ${length} 字，含 ${count} 条评论；下面是前 ${shown} 字。请点“看全文”读完全部再决定。`,
    viewFullText: '看全文',
    issueMode: (mode) => `模式：${mode === 'auto' ? '自动，不等你批准' : '引导，会停下来等你批准'}`,
    deny: '不允许',
    allow: '允许',
  },
  'ko-KR': {
    title: 'Navide 플러그인 요청',
    gitAccountAdd: (plugin, account) => `${plugin}이(가) Git 계정 ${account}을(를) 저장하도록 허용할까요?`,
    gitAccountBind: (plugin, account) => `${plugin}이(가) 이 프로젝트에 Git 계정 ${account}을(를) 사용하도록 허용할까요?`,
    gitAccountUse: (plugin, account) => `${plugin}이(가) Git 계정 ${account}(으)로 push와 pull을 하도록 허용할까요?`,
    gitAccountDetail: '요청은 Navide가 이 계정으로 직접 보내며, Navide 플러그인은 token을 볼 수 없어요. 계정마다 한 번만 물어봐요.',
    dispatchIssue: (plugin, issue, target) => `${plugin}이(가) ${issue}을(를) agent pane ${target}에 보내도록 허용할까요?`,
    spawnForIssue: (plugin, issue, target) => `${plugin}이(가) ${issue} 작업용 ${target} pane을 열도록 허용할까요?`,
    issueDetail: 'agent는 이 내용을 작업으로 받아요. 매번 물어봐요.',
    issueText: (count) => `agent가 받는 전체 내용(댓글 ${count}개 포함):`,
    issueTextLong: (count, length, shown) =>
      `agent가 받는 내용은 댓글 ${count}개를 포함해 ${length}자이고, 아래는 처음 ${shown}자예요. ‘전체 내용 보기’를 눌러 모두 읽은 뒤 결정하세요.`,
    viewFullText: '전체 내용 보기',
    issueMode: (mode) => `모드: ${mode === 'auto' ? '자동, 승인을 기다리지 않음' : '안내, 승인을 받으려고 멈춤'}`,
    deny: '허용 안 함',
    allow: '허용',
  },
  'de-DE': {
    title: 'Anfrage eines Navide-Plug-ins',
    gitAccountAdd: (plugin, account) => `${plugin} erlauben, das Git-Konto ${account} zu speichern?`,
    gitAccountBind: (plugin, account) => `${plugin} erlauben, das Git-Konto ${account} für dieses Projekt zu verwenden?`,
    gitAccountUse: (plugin, account) => `${plugin} erlauben, mit dem Git-Konto ${account} zu pushen und zu pullen?`,
    gitAccountDetail: 'Navide sendet die Anfragen selbst mit diesem Konto; das Navide-Plug-in sieht den Token nie. Sie werden pro Konto einmal gefragt.',
    dispatchIssue: (plugin, issue, target) => `${plugin} erlauben, ${issue} an den Agent-Bereich ${target} zu senden?`,
    spawnForIssue: (plugin, issue, target) => `${plugin} erlauben, für ${issue} einen Bereich mit ${target} zu öffnen?`,
    issueDetail: 'Der Agent erhält diesen Text als Aufgabe. Sie werden jedes Mal gefragt.',
    issueText: (count) => `Was der Agent erhält (einschließlich Kommentaren: ${count}):`,
    issueTextLong: (count, length, shown) =>
      `Der Agent erhält ${length} Zeichen (Kommentare: ${count}); die ersten ${shown} stehen unten. Wählen Sie „Gesamten Text anzeigen“, um alles zu lesen, bevor Sie entscheiden.`,
    viewFullText: 'Gesamten Text anzeigen',
    issueMode: (mode) => `Modus: ${mode === 'auto' ? 'autonom, ohne Genehmigungsschritt' : 'geführt, hält für Ihre Genehmigung an'}`,
    deny: 'Nicht erlauben',
    allow: 'Erlauben',
  },
  'fr-FR': {
    title: 'Demande d’un plugin Navide',
    gitAccountAdd: (plugin, account) => `Autoriser ${plugin} à enregistrer le compte Git ${account} ?`,
    gitAccountBind: (plugin, account) => `Autoriser ${plugin} à utiliser le compte Git ${account} pour ce projet ?`,
    gitAccountUse: (plugin, account) => `Autoriser ${plugin} à faire des push et des pull avec le compte Git ${account} ?`,
    gitAccountDetail: 'Navide envoie lui-même les requêtes avec ce compte ; le plugin Navide ne voit jamais le token. La question est posée une fois par compte.',
    dispatchIssue: (plugin, issue, target) => `Autoriser ${plugin} à envoyer ${issue} au pane d’agent ${target} ?`,
    spawnForIssue: (plugin, issue, target) => `Autoriser ${plugin} à ouvrir un pane ${target} pour ${issue} ?`,
    issueDetail: 'L’agent reçoit ce texte comme tâche. La question est posée à chaque fois.',
    issueText: (count) => `Ce que l’agent reçoit (commentaires inclus : ${count}) :`,
    issueTextLong: (count, length, shown) =>
      `L’agent reçoit ${length} caractères (commentaires : ${count}) ; les ${shown} premiers sont ci-dessous. Choisissez « Voir le texte complet » pour tout lire avant de décider.`,
    viewFullText: 'Voir le texte complet',
    issueMode: (mode) => `Mode : ${mode === 'auto' ? 'autonome, sans étape d’approbation' : 'guidé, s’arrête pour attendre votre approbation'}`,
    deny: 'Ne pas autoriser',
    allow: 'Autoriser',
  },
  'es-ES': {
    title: 'Solicitud de un complemento de Navide',
    gitAccountAdd: (plugin, account) => `¿Permitir que ${plugin} guarde la cuenta de Git ${account}?`,
    gitAccountBind: (plugin, account) => `¿Permitir que ${plugin} use la cuenta de Git ${account} en este proyecto?`,
    gitAccountUse: (plugin, account) => `¿Permitir que ${plugin} haga push y pull con la cuenta de Git ${account}?`,
    gitAccountDetail: 'Navide envía las solicitudes con esta cuenta; el complemento de Navide nunca ve el token. Se te pregunta una vez por cuenta.',
    dispatchIssue: (plugin, issue, target) => `¿Permitir que ${plugin} envíe ${issue} al pane del agent ${target}?`,
    spawnForIssue: (plugin, issue, target) => `¿Permitir que ${plugin} abra un pane de ${target} para ${issue}?`,
    issueDetail: 'El agent recibe este texto como tarea. Se te pregunta cada vez.',
    issueText: (count) => `Lo que recibe el agent (comentarios incluidos: ${count}):`,
    issueTextLong: (count, length, shown) =>
      `El agent recibe ${length} caracteres (comentarios: ${count}); abajo están los primeros ${shown}. Elige «Ver el texto completo» para leerlo todo antes de decidir.`,
    viewFullText: 'Ver el texto completo',
    issueMode: (mode) => `Modo: ${mode === 'auto' ? 'autónomo, sin paso de aprobación' : 'guiado, se detiene a esperar tu aprobación'}`,
    deny: 'No permitir',
    allow: 'Permitir',
  },
  'pt-BR': {
    title: 'Solicitação de um plug-in do Navide',
    gitAccountAdd: (plugin, account) => `Permitir que ${plugin} salve a conta do Git ${account}?`,
    gitAccountBind: (plugin, account) => `Permitir que ${plugin} use a conta do Git ${account} neste projeto?`,
    gitAccountUse: (plugin, account) => `Permitir que ${plugin} faça push e pull com a conta do Git ${account}?`,
    gitAccountDetail: 'O próprio Navide envia as solicitações com esta conta; o plug-in do Navide nunca vê o token. Você é consultado uma vez por conta.',
    dispatchIssue: (plugin, issue, target) => `Permitir que ${plugin} envie ${issue} ao pane do agent ${target}?`,
    spawnForIssue: (plugin, issue, target) => `Permitir que ${plugin} abra um pane de ${target} para ${issue}?`,
    issueDetail: 'O agent recebe este texto como tarefa. Você é consultado todas as vezes.',
    issueText: (count) => `O que o agent recebe (comentários incluídos: ${count}):`,
    issueTextLong: (count, length, shown) =>
      `O agent recebe ${length} caracteres (comentários: ${count}); os primeiros ${shown} estão abaixo. Escolha “Ver texto completo” para ler tudo antes de decidir.`,
    viewFullText: 'Ver texto completo',
    issueMode: (mode) => `Modo: ${mode === 'auto' ? 'autônomo, sem etapa de aprovação' : 'guiado, para e espera sua aprovação'}`,
    deny: 'Não permitir',
    allow: 'Permitir',
  },
  'ru-RU': {
    title: 'Запрос плагина Navide',
    gitAccountAdd: (plugin, account) => `Разрешить ${plugin} сохранить аккаунт Git ${account}?`,
    gitAccountBind: (plugin, account) => `Разрешить ${plugin} использовать аккаунт Git ${account} для этого проекта?`,
    gitAccountUse: (plugin, account) => `Разрешить ${plugin} выполнять push и pull с аккаунтом Git ${account}?`,
    gitAccountDetail: 'Navide сам отправляет запросы с этим аккаунтом; плагин Navide никогда не видит токен. Вопрос задаётся один раз для каждого аккаунта.',
    dispatchIssue: (plugin, issue, target) => `Разрешить ${plugin} отправить ${issue} в панель агента ${target}?`,
    spawnForIssue: (plugin, issue, target) => `Разрешить ${plugin} открыть панель ${target} для ${issue}?`,
    issueDetail: 'Агент получит этот текст как задачу. Вопрос задаётся каждый раз.',
    issueText: (count) => `Что получит агент (включая комментарии: ${count}):`,
    issueTextLong: (count, length, shown) =>
      `Объём текста для агента: ${length} симв. (комментарии: ${count}); ниже показано начало: ${shown} симв. Нажмите «Показать весь текст», чтобы прочитать всё, прежде чем решить.`,
    viewFullText: 'Показать весь текст',
    issueMode: (mode) => `Режим: ${mode === 'auto' ? 'автономный, без шага утверждения' : 'пошаговый, останавливается и ждёт вашего утверждения'}`,
    deny: 'Не разрешать',
    allow: 'Разрешить',
  },
  'vi-VN': {
    title: 'Yêu cầu từ plugin Navide',
    gitAccountAdd: (plugin, account) => `Cho phép ${plugin} lưu tài khoản Git ${account}?`,
    gitAccountBind: (plugin, account) => `Cho phép ${plugin} dùng tài khoản Git ${account} cho dự án này?`,
    gitAccountUse: (plugin, account) => `Cho phép ${plugin} push và pull bằng tài khoản Git ${account}?`,
    gitAccountDetail: 'Navide tự gửi yêu cầu bằng tài khoản này; plugin Navide không bao giờ thấy token. Mỗi tài khoản chỉ hỏi một lần.',
    dispatchIssue: (plugin, issue, target) => `Cho phép ${plugin} gửi ${issue} đến pane agent ${target}?`,
    spawnForIssue: (plugin, issue, target) => `Cho phép ${plugin} mở một pane ${target} cho ${issue}?`,
    issueDetail: 'Agent nhận nội dung này làm nhiệm vụ. Lần nào cũng hỏi bạn.',
    issueText: (count) => `Nội dung agent nhận được (gồm ${count} bình luận):`,
    issueTextLong: (count, length, shown) =>
      `Agent nhận ${length} ký tự, gồm ${count} bình luận; bên dưới là ${shown} ký tự đầu. Hãy chọn “Xem toàn bộ nội dung” để đọc hết trước khi quyết định.`,
    viewFullText: 'Xem toàn bộ nội dung',
    issueMode: (mode) => `Chế độ: ${mode === 'auto' ? 'tự động, không có bước phê duyệt' : 'có hướng dẫn, dừng lại chờ bạn phê duyệt'}`,
    deny: 'Không cho phép',
    allow: 'Cho phép',
  },
}

/** Longest text a dispatch dialog shows in full; a longer one is shown in
 *  part, with a button that opens all of it. */
export const CONSENT_INLINE_TEXT_MAX = 1500

export interface PluginUserConsentText {
  title: string
  message: string
  detail: string
  /** [deny, allow], plus "view full text" as the third when `fullText` is set. */
  buttons: string[]
  /** The whole text, when the dialog shows only part of it. */
  fullText?: string
}

const CARD_KINDS: Record<PluginUserConsentRequest['kind'], string> = {
  gitAccountAdd: 'plugin.git_account_add',
  gitAccountBind: 'plugin.git_account_bind',
  gitAccountUse: 'plugin.git_account_use',
  dispatchIssue: 'plugin.issue_dispatch',
  spawnForIssue: 'plugin.issue_spawn',
}

/** T4: the same request on the confirmation card (desktop and chat): the
 *  change gate kind, the plugin as the dialog named it, and the dialog's
 *  lines. The issue text is there in full; the card carries all of it, so
 *  there is no "view full text". */
export function pluginUserConsentCard(
  request: PluginUserConsentRequest,
  locale: string,
): { kind: string; label: string; lines: string[] } {
  const text = request.kind === 'dispatchIssue'
    ? pluginUserConsentText({ ...request, fullText: '' }, locale)
    : pluginUserConsentText(request, locale)
  let detail = text.detail
  if (request.kind === 'dispatchIssue') {
    const s = hostStrings(CONSENT_STRINGS, locale)
    detail = [s.issueText(request.commentCount), request.fullText, s.issueDetail].join('\n\n')
  }
  const label = request.publisher
    ? `${request.pluginName} — ${request.publisher} (${request.pluginId})`
    : `${request.pluginName} (${request.pluginId})`
  return { kind: CARD_KINDS[request.kind], label, lines: [text.message, ...detail.split('\n')] }
}

/** The dialog for one request, in the user's language. */
export function pluginUserConsentText(
  request: PluginUserConsentRequest,
  locale: string,
): PluginUserConsentText {
  const s = hostStrings(CONSENT_STRINGS, locale)
  const plugin = request.publisher
    ? `${request.pluginName} — ${request.publisher} (${request.pluginId})`
    : `${request.pluginName} (${request.pluginId})`
  if (request.kind === 'dispatchIssue') {
    const message = s.dispatchIssue(plugin, request.issue, request.target)
    if (request.fullText.length <= CONSENT_INLINE_TEXT_MAX) {
      return {
        title: s.title,
        message,
        detail: [s.issueText(request.commentCount), request.fullText, s.issueDetail].join('\n\n'),
        buttons: [s.deny, s.allow],
      }
    }
    const shown = request.fullText.slice(0, CONSENT_INLINE_TEXT_MAX)
    return {
      title: s.title,
      message,
      detail: [
        s.issueTextLong(request.commentCount, request.fullText.length, shown.length),
        `${shown}…`,
        s.issueDetail,
      ].join('\n\n'),
      buttons: [s.deny, s.allow, s.viewFullText],
      fullText: request.fullText,
    }
  }
  if (request.kind === 'spawnForIssue') {
    return {
      title: s.title,
      message: s.spawnForIssue(plugin, request.issue, request.target),
      detail: [s.issueMode(request.mode), ...(request.url ? [request.url] : []), s.issueDetail].join('\n\n'),
      buttons: [s.deny, s.allow],
    }
  }
  const account = `${request.label} (${request.username}@${request.host})`
  return {
    title: s.title,
    message: s[request.kind](plugin, account),
    detail: request.kind === 'gitAccountAdd' ? s.gitAccountDetail : `${request.workspacePath}\n\n${s.gitAccountDetail}`,
    buttons: [s.deny, s.allow],
  }
}
