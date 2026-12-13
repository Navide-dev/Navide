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
    warnedLine: (line, category) => `Line ${line} may hold a secret (${category}), so it isn't shown here; Allow publishes it as it is.`,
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
    warnedLine: (line, category) => `第 ${line} 行可能含機密（${category}），這裡不顯示原文；按「允許」會照原樣發佈這一行。`,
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
    warnedLine: (line, category) => `${line} 行目は機密を含む可能性があるため（${category}）、ここには表示しません。「許可」するとこの行はそのまま公開されます。`,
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
