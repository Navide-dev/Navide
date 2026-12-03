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

export type PluginUserConsentRequest =
  | { kind: 'gitAccountAdd'; pluginId: string; pluginName: string; label: string; host: string; username: string }
  | { kind: 'gitAccountBind'; pluginId: string; pluginName: string; label: string; host: string; username: string; workspacePath: string }
  | { kind: 'gitAccountUse'; pluginId: string; pluginName: string; label: string; host: string; username: string; workspacePath: string }
  | { kind: 'dispatchIssue'; pluginId: string; pluginName: string; issue: string; target: string }
  | { kind: 'spawnForIssue'; pluginId: string; pluginName: string; issue: string; target: string }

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
    issueDetail: 'The agent receives the issue text as its task. You are asked every time.',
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
    issueDetail: 'agent 會把 issue 內文當成工作。每次都會詢問。',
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
    issueDetail: 'agent は issue の本文をタスクとして受け取ります。毎回確認します。',
    deny: '許可しない',
    allow: '許可',
  },
}

/** The dialog for one request, in the user's language. */
export function pluginUserConsentText(
  request: PluginUserConsentRequest,
  locale: string,
): { title: string; message: string; detail: string; buttons: [string, string] } {
  const s = hostStrings(CONSENT_STRINGS, locale)
  const plugin = `${request.pluginName} (${request.pluginId})`
  if (request.kind === 'dispatchIssue' || request.kind === 'spawnForIssue') {
    return {
      title: s.title,
      message: s[request.kind](plugin, request.issue, request.target),
      detail: s.issueDetail,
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
