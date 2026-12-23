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
