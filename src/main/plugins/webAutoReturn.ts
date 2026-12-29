import type { WebControlReason } from './webCapability'
import { snapshotFields, type SnapshotField } from './webSecretGuard'

/** Handing a page the user took over back to the agent without a button.
 *
 * Three things do it, whichever comes first: the user stops (15 s, then a 5 s
 * countdown), the agent asks (a 10 s countdown), or the user leaves (closes
 * the browser panel, or sends that agent a message). Anything unsure stays
 * with the user: a page that cannot be read whole, one that takes a payment,
 * or one with a password, code or card field. A frame that cannot be read (an advert,
 * a video) is no reason by itself, unless it is a known payment or sign-in
 * page or the user touched it. Only input the Host saw counts,
 * never anything page script did, so a page cannot bring its return forward. */

export const TICK_MS = 1_000
/** Without input for this long, the user has stopped. */
export const IDLE_MS = 15_000
/** The same after the agent handed the page over and it is still the same page. */
export const IDLE_SAME_PAGE_MS = 30_000
export const IDLE_COUNTDOWN_MS = 5_000
export const REQUEST_COUNTDOWN_MS = 10_000
/** How old a reading of the page may be while a return depends on it. */
const READ_EVERY_MS = 3_000
/** The same once neither the user nor the agent has touched the page for a minute. */
const READ_EVERY_RESTING_MS = 15_000
const RESTING_MS = 60_000
/** The window losing the focus this soon after a press is a system dialog the
 *  press opened: a file to choose, a passkey. */
const DIALOG_MS = 3_000
/** Ticks further apart than this mean the computer slept or stalled. */
const STALL_MS = 5_000

const SENSITIVE_AUTOCOMPLETE = new Set([
  'current-password', 'new-password', 'one-time-code',
  'cc-number', 'cc-csc', 'cc-exp', 'cc-exp-month', 'cc-exp-year', 'cc-name', 'cc-given-name', 'cc-family-name', 'cc-type',
])
/** Input types a person types text into. */
const TYPED_INPUTS = new Set(['', 'text', 'tel', 'number', 'password', 'search', 'email'])
const PASSWORD_NAME = /passw(or)?d|passphrase|passcode|密碼|密码/i
/** A one-time code as people are told of it, in the App's languages. */
const CODE_WORDS = [
  'one.?time.?(code|password|pass)', '(verification|sms|authentication|security|login|sign-?in|confirmation).?code',
  '(驗證|验证|認證|认证|校驗|校验|動態|动态|安全|簡訊|简讯|短信|確認|确认)[碼码]', '(一次性|動態|动态)密[碼码]',
  '(認証|確認|セキュリティ)コード|認証番号|ワンタイムパスワード', '(인증|확인|보안) ?(번호|코드)',
  '(Bestätigungs|Verifizierungs|Sicherheits|Einmal)code|Einmalpasswort', 'code (de (vérification|sécurité|confirmation)|à usage unique)',
  'código de (verificación|seguridad|confirmación|verificação|segurança|confirmação|un solo uso|uso único)',
  'код (подтверждения|проверки|безопасности|из (смс|sms|сообщения))', 'mã (xác (minh|nhận|thực)|bảo mật|otp)',
].join('|')
const CODE_TEXT = new RegExp(`${CODE_WORDS}|digit.?code|enter (the|your) code|(^|[^a-z])(re-?)?sent(?![a-z]).{0,20}code|[4-8] ?位[數数].{0,6}[碼码]|[輸输填][入寫写].{0,3}[4-8] ?位[數数]|(^|[^a-z])(otp|2fa|two.?factor)([^a-z]|$)`, 'i')
const CODE_NAME = new RegExp(`(^|[^a-z])(otp|totp|mfa|2fa|pin)([^a-z]|$)|one.?time|(verif\\w*|sms|auth\\w*|security|valid|check).?code|(^|[^a-z])(vcode|yzm)|captcha|${CODE_WORDS}`, 'i')
/** More fields filled in than this, and digits in a form are taken for none. */
const CODE_FORM_FIELDS_MAX = 2
/** Digits that are no code: a postal code, an amount. */
const PLAIN_DIGITS = /zip|postal|post.?code|郵遞|邮编|郵便|amount|price|quantity|qty|金額|金额|數量|数量/i
/** Keys, tokens and recovery codes, in a one-line field or a longer one. */
const SECRET_NAME = /api.?key|(^|[^a-z])secrets?([^a-z]|$)|credential|(access|secret|private|auth\w*).?(key|token)|(^|[^a-z])token([^a-z]|$)|(recovery|backup).?(code|key|phrase)|seed.?phrase|mnemonic|復原碼|恢复码|備用碼|备用码|金鑰|密鑰|密钥/i
const CARD_NAME = /(card|cc).?(num|no([^a-z]|$)|exp|cvc|cvv|csc)|(^|[^a-z])(cvc|cvv|csc)2?([^a-z]|$)|卡號|卡号/i

const PAYMENT_HOSTS = [
  'stripe.com', 'paypal.com', 'braintreegateway.com', 'adyen.com', 'squareup.com', 'checkout.com', 'pay.google.com',
  'klarna.com', 'afterpay.com', 'authorize.net', 'worldpay.com', 'ecpay.com.tw', 'newebpay.com', 'tappaysdk.com',
  'pay.line.me', 'jkopay.com', 'alipay.com', 'cybersource.com', 'paddle.com', 'payuni.com.tw',
]
const PAYMENT_PATH = /(^|[/_.-])(checkouts?(step\w{0,20})?|payments?|pay|billing|結帳|付款|支付)([/_.-]|$)/i

const SIGN_IN_HOSTS = [
  'accounts.google.com', 'appleid.apple.com', 'login.microsoftonline.com', 'login.live.com', 'auth0.com', 'okta.com',
  'onelogin.com', 'duosecurity.com', 'access.line.me', 'amazoncognito.com',
]
const SIGN_IN_PATH = /(^|[/_.-])(log-?in|sign-?in|oauth2?|auth|sso|otp|2fa|mfa|verify|verification|3ds2?|登入|登录)([/_.-]|$)/i

/** Signing in with another device: nothing to type, and the user's hands are on their phone. */
const SIGN_IN_ELSEWHERE = new RegExp([
  '(qr|二維碼|二维码|行動條碼).{0,40}(log ?in|sign ?in|登入|登录|ログイン|로그인)',
  '(log ?in|sign ?in|登入|登录|ログイン|로그인).{0,40}(qr|二維碼|二维码|行動條碼)',
  '(scan|escane|сканир|quét|掃描|掃瞄|扫描|掃一掃|扫一扫).{0,30}(qr|二維碼|二维码|行動條碼|條碼)',
  'qr.{0,20}(scan|escane|сканир|読み取|スキャン|스캔|掃描|扫描)',
  '(check|use|open) your (phone|mobile)',
  '(tap|press|approve|confirm|select|choose|enter|verify).{0,40}(on|in|from|with) your (phone|mobile|other device)',
  '手[機机][上中裡里].{0,12}(確認|确认|同意|核准|允許|允许|按|點選|点选|點一下|輕觸|轻触|轻点)',
  '(用|使用|透過|通过|從|从)手[機机].{0,12}(確認|确认|同意|核准|允許|允许|點選|点选)',
  '(スマートフォン|スマホ|携帯電話)(の.{0,12}(アプリ|画面|端末))?[でに上].{0,20}(確認|承認|タップ)',
  '(휴대전화|휴대폰|스마트폰)( ?(앱|화면|기기))?(에서|으로|로).{0,20}(확인|승인|탭)',
].join('|'), 'i')
/** The title of a page to sign in or to prove who one is. */
const SIGN_IN_TITLE = new RegExp([
  'log.?in|sign.?in|verif|authenticat|two.?(factor|step)', '登入|登录|驗證|验证|認證|认证', 'ログイン|認証', '로그인|인증',
  'anmeld|bestätig', 'connexion|connecter|vérifi', 'iniciar sesi[óo]n|entrar', 'вход(?!ящ)|войти|подтвержд', 'đăng nhập|xác (minh|thực)',
].join('|'), 'i')
const TEXT_MAX = 300
/** The page's text is matched this much at a time, each part with the end of
 *  the one before: a sentence may be split over several nodes. */
const TEXT_PART = 20_000
const TEXT_OVERLAP = 200

export interface PageReading {
  /** Password, code and card fields: none, some in sight, or one holding text. */
  secrets: 'none' | 'present' | 'filled'
  payment: boolean
  /** The page signs in without a field to see, or a frame in sight that
   *  cannot be read is a sign-in page or gives no address. */
  unclear: boolean
  /** Some frame in sight cannot be read (one of another site). */
  foreign: boolean
  /** Fields that hold what may be a code, whatever they are called, each with
   *  what it holds. In sight or not: a page may hide the box once filled in.
   *  They only keep the page with the user and are never emptied: it may be a
   *  year or an order number. */
  codeLike: string[]
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The page chooses these texts: only this much of each is matched. */
const NAME_MAX = 500

/** As written, and again with camelCase split into words (`otpCode`). */
function names(attributes: Readonly<Record<string, string>>): string {
  const text = [attributes.name, attributes.id, attributes.placeholder, attributes['aria-label']]
    .filter(Boolean).map(value => value!.slice(0, NAME_MAX)).join(' ')
  return `${text} ${text.replace(/([a-z0-9])(?=[A-Z])/g, '$1 ').replace(/([A-Z])(?=[A-Z][a-z])/g, '$1 ')}`
}

/** A box for digits only, one per digit or for a whole code of 4 to 8, by any
 *  length it gives or by what it holds. */
function isDigitBox({ attributes, value }: SnapshotField): boolean {
  if (PLAIN_DIGITS.test(names(attributes))) return false
  const pattern = (attributes.pattern ?? '').trim().slice(0, NAME_MAX)
  if ((attributes.inputmode ?? '').trim().toLowerCase() !== 'numeric' && !/^\^?(\((\?:)?)?(\[0-9\]|\\d)/.test(pattern)) return false
  const quantifier = /\{(\d{1,4})(?:,(\d{0,4}))?\}/.exec(pattern)
  const lengths = [attributes.maxlength, quantifier?.[1], quantifier?.[2], attributes.minlength].map(Number)
  return lengths.some(length => length === 1 || (length >= 4 && length <= 8))
    || /^\d{4,8}$/.test(value.slice(0, 20).replace(/[\s-]/g, ''))
}

function autocomplete(attributes: Readonly<Record<string, string>>): string[] {
  return (attributes.autocomplete ?? '').toLowerCase().split(/\s+/)
}

/** A box of a code split one character to each, whether or not it says so. */
function holdsOneCharacter(field: SnapshotField): boolean {
  return field.nodeName === 'INPUT' && TYPED_INPUTS.has((field.attributes.type ?? '').trim().toLowerCase())
    && /^[a-z0-9]$/i.test(field.value.trim())
}

/** Fields that hold one character each in 4 boxes or more, or 4 to 8 digits
 *  where few are filled in: a longer form asks for years and house numbers.
 *  On a page to sign in or verify (`signIn`) however many there are. `forms`:
 *  the form each field is in, by backend node id. */
function codeLikeFields(fields: readonly SnapshotField[], forms: ReadonlyMap<number, string>, inSight: ReadonlySet<number>, signIn: boolean): string[] {
  const filled = fields.filter(field => field.value.trim() !== ''
    && (field.nodeName === 'TEXTAREA' || TYPED_INPUTS.has((field.attributes.type ?? '').trim().toLowerCase())))
  const typed = filled.filter(field => field.nodeName === 'INPUT' && !PLAIN_DIGITS.test(names(field.attributes)))
  const boxes = typed.filter(holdsOneCharacter)
  const digits = typed.filter(({ value, backendNodeId }) => /^\d{4,8}$/.test(value.slice(0, 20).replace(/[\s-]/g, ''))
    && (signIn || filled.filter(other => inSight.has(other.backendNodeId) && forms.get(other.backendNodeId) === forms.get(backendNodeId)).length <= CODE_FORM_FIELDS_MAX))
  return [...digits, ...(boxes.length >= 4 ? boxes : [])].map(field => `${field.backendNodeId}:${field.value}`)
}

/** A field for a password, a one-time code or a payment card. */
export function isSensitiveField(field: SnapshotField): boolean {
  if (field.secret) return true
  if (field.nodeName !== 'INPUT') {
    const text = names(field.attributes)
    return field.nodeName === 'TEXTAREA' && [SECRET_NAME, PASSWORD_NAME, CODE_NAME, CARD_NAME].some(known => known.test(text))
  }
  if (autocomplete(field.attributes).some(token => SENSITIVE_AUTOCOMPLETE.has(token))) return true
  if (!TYPED_INPUTS.has((field.attributes.type ?? '').trim().toLowerCase())) return false
  // Named just "code" or "digit1": the words are in the label beside it.
  if ([field.attributes.name, field.attributes.id].some(name => /^(code|digit)[-_ ]?\d{0,2}$/i.test((name ?? '').trim()))) return true
  const text = names(field.attributes)
  return PASSWORD_NAME.test(text) || CODE_NAME.test(text) || CARD_NAME.test(text) || SECRET_NAME.test(text) || isDigitBox(field)
}

function isCardField(field: SnapshotField): boolean {
  return field.nodeName === 'INPUT' && (autocomplete(field.attributes).some(token => token.startsWith('cc-'))
    || (TYPED_INPUTS.has((field.attributes.type ?? '').trim().toLowerCase()) && CARD_NAME.test(names(field.attributes))))
}

/** Every field to empty before an automatic return, marked `secret`:
 *  the sensitive ones and those seen as a password field earlier (a "show
 *  password" button turns one into a text field). */
export function fieldsToEmpty(fields: readonly SnapshotField[], remembered: ReadonlySet<number>): SnapshotField[] {
  return fields.map(field => ({ ...field, secret: remembered.has(field.backendNodeId) || isSensitiveField(field) }))
}

/** Whether a URL is a known payment provider's, or reads like a payment page. */
export function isPaymentUrl(url: string): boolean {
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    return false
  }
  if (PAYMENT_HOSTS.some(host => parsed.hostname === host || parsed.hostname.endsWith(`.${host}`))) return true
  let path = parsed.pathname
  try {
    path = decodeURIComponent(path)
  } catch {
    /* Matched as it is. */
  }
  return PAYMENT_PATH.test(path) || /^(pay|payments?|checkout|billing)\./i.test(parsed.hostname)
}

/** Google's sign-in button or prompt on another site's page: no sign-in page
 *  until the user goes into it. */
function isSignInButton(frame: URL): boolean {
  return frame.hostname === 'accounts.google.com' && frame.pathname.startsWith('/gsi/')
}

/** Whether a frame's URL is a known sign-in service's, or reads like one. */
function isSignInUrl(url: URL): boolean {
  return SIGN_IN_HOSTS.some(host => url.hostname === host || url.hostname.endsWith(`.${host}`))
    || SIGN_IN_PATH.test(url.pathname) || /^(login|signin|auth|sso)\./i.test(url.hostname)
}

function numbers(value: unknown): number[] {
  return Array.isArray(value) ? value.map(item => (typeof item === 'number' ? item : -1)) : []
}

/** What a Host DOMSnapshot says about handing the page back. Password fields
 *  and codes found are added to `remembered`. Null when it is not a snapshot. */
export function readPage(snapshot: unknown, url: string, remembered: Set<number>): PageReading | null {
  if (!isRecord(snapshot) || !Array.isArray(snapshot.documents) || !Array.isArray(snapshot.strings)) return null
  if (snapshot.documents.length === 0) return null
  const strings = snapshot.strings
  const str = (index: number): string => (typeof strings[index] === 'string' ? strings[index] as string : '')
  let payment = isPaymentUrl(url)
  let signInUrl = false
  try {
    signInUrl = isSignInUrl(new URL(url))
  } catch {
    /* No address to go by. */
  }
  let unclear = signInUrl
  let foreign = false
  let seenText = ''
  let codeText = false
  const lookAtText = (): void => {
    codeText ||= CODE_TEXT.test(seenText)
    if (codeText || SIGN_IN_ELSEWHERE.test(seenText)) unclear = true
    seenText = seenText.slice(-TEXT_OVERLAP)
  }
  const inSight = new Set<number>()
  const forms = new Map<number, string>()
  for (const [at, document] of snapshot.documents.entries()) {
    if (!isRecord(document) || !isRecord(document.nodes)) return null
    const nodes = document.nodes
    const ids = numbers(nodes.backendNodeId)
    const parents = numbers(nodes.parentIndex)
    const kinds = numbers(nodes.nodeName).map(name => str(name).toUpperCase())
    kinds.forEach((kind, node) => {
      if (kind !== 'INPUT' && kind !== 'TEXTAREA') return
      let up = parents[node] ?? -1
      // A parent comes before its children; without a form it is the document.
      while (up >= 0 && kinds[up] !== 'FORM') up = parents[up] < up ? parents[up] : -1
      forms.set(ids[node], `${at}/${up}`)
    })
    const drawn = new Set<number>()
    if (isRecord(document.layout)) {
      const at = numbers(document.layout.nodeIndex)
      const bounds = Array.isArray(document.layout.bounds) ? document.layout.bounds : []
      at.forEach((node, index) => {
        const box = numbers(bounds[index])
        // Without a box the size is unknown: taken as drawn.
        if (box.length < 4 || (box[2] > 1 && box[3] > 1)) drawn.add(node)
      })
    }
    for (const node of drawn) if (ids[node] !== undefined) inSight.add(ids[node])
    const texts = numbers(nodes.nodeValue)
    for (const node of drawn) {
      if (!(texts[node] >= 0)) continue
      seenText += ` ${str(texts[node]).slice(0, TEXT_MAX).trim()}`
      if (seenText.length > TEXT_PART) lookAtText()
    }
    const readable = new Set(isRecord(nodes.contentDocumentIndex) ? numbers(nodes.contentDocumentIndex.index) : [])
    const attributes = Array.isArray(nodes.attributes) ? nodes.attributes : []
    numbers(nodes.nodeName).forEach((nameIndex, node) => {
      const name = str(nameIndex).toUpperCase()
      if (name !== 'IFRAME' && name !== 'FRAME') return
      if (!drawn.has(node)) return
      const pairs = numbers(attributes[node])
      let known = false
      let signIn = false
      for (let i = 0; i + 1 < pairs.length; i += 2) {
        if (str(pairs[i]).toLowerCase() !== 'src') continue
        try {
          const frame = new URL(str(pairs[i + 1]), url)
          known = /^https?:$/.test(frame.protocol)
          signIn = isSignInUrl(frame) && !isSignInButton(frame)
          if (isPaymentUrl(frame.href)) payment = true
        } catch {
          /* Not a URL: nothing is known about it. */
        }
      }
      if (readable.has(node)) return
      foreign = true
      if (!known || signIn) unclear = true
    })
  }
  lookAtText()
  const fields = snapshotFields(snapshot)
  const split = fields.filter(holdsOneCharacter).length >= 4
  for (const field of codeText ? fields : []) {
    // The page talks of a code and this field holds one, whatever its name:
    // digits, or letters and digits, in groups or one box a character.
    const held = field.value.slice(0, 20).replace(/[\s-]/g, '')
    if (field.nodeName === 'INPUT' && field.backendNodeId >= 0 && TYPED_INPUTS.has((field.attributes.type ?? '').trim().toLowerCase())
      && (/^(?=.*\d)[a-z0-9]{4,10}$/i.test(held) || (held.length === 1 && (split || field.attributes.maxlength?.trim() === '1')))
      && !PLAIN_DIGITS.test(names(field.attributes))) remembered.add(field.backendNodeId)
  }
  for (const field of fields) if (field.secret && field.backendNodeId >= 0) remembered.add(field.backendNodeId)
  const main: unknown = snapshot.documents[0]
  const title = isRecord(main) && typeof main.title === 'number' ? str(main.title).slice(0, TEXT_MAX) : ''
  const signIn = codeText || signInUrl || SIGN_IN_TITLE.test(title) || CODE_TEXT.test(title)
  const codeLike = codeLikeFields(fields, forms, inSight, signIn)
  let secrets: PageReading['secrets'] = 'none'
  for (const field of fields) {
    const sensitive = remembered.has(field.backendNodeId) || isSensitiveField(field)
    if (!sensitive) continue
    if (field.value !== '') secrets = 'filled'
    else if (secrets === 'none' && inSight.has(field.backendNodeId)) secrets = 'present'
    if (isCardField(field) && (field.value !== '' || inSight.has(field.backendNodeId))) payment = true
  }
  return { secrets, payment, unclear, foreign, codeLike }
}

export type AutoReturnCause = 'idle' | 'request' | 'panel' | 'message'

export interface AutoReturnPorts {
  now(): number
  /** The user's setting; off means nothing here does anything. */
  enabled(): boolean
  /** The page as it is now; null when it could not be read. */
  read(): Promise<PageReading | null>
  /** `documents` changes with each new document, `url` also within one.
   *  `busy`: the page itself is loading (not a frame in it). `foreignFocus`: the focus is in a frame of another site.
   *  `windowFocused`: a window of the App has the focus. `waits`: the page
   *  that opened this one, or one it opened, is not ready to go back yet. */
  page(): { documents: number; url: string; busy: boolean; foreignFocus: boolean; windowFocused: boolean; waits: boolean }
  giveBack(cause: AutoReturnCause): void
  /** The countdown appeared, went or changed its cause. */
  changed(): void
}

export interface AutoReturnCountdown { cause: 'idle' | 'request'; seconds: number }

/** One takeover, from the moment the user has the page until it goes back. */
export class AutoReturnWatch {
  private lastInput: number
  /** The same, or the agent asking for the page. */
  private lastUse: number
  private lastTick: number
  private inputs = 0
  private keysSinceRead = false
  /** Keys pressed in the current document. */
  private typedHere = false
  /** The user did something in the current document. */
  private touchedHere = false
  /** Such fields as the document had them before the user did anything in it. */
  private codeLikeBefore: Set<string> | null = null
  /** The same in one of its frames that cannot be read, and any use of one. */
  private typedInForeign = false
  private usedForeign = false
  /** The focus was certainly in such a frame, even if it is out of sight now. */
  private wasInForeign = false
  /** The mouse was over a page the agent handed over. */
  private hovered = false
  private firstTouch: { documents: number; url: string } | null = null
  private askedAt: number | null = null
  private heldOff = false
  private left: 'panel' | 'message' | null = null
  private reading: PageReading | null = null
  private readAt: number | null = null
  private seen: { documents: number; url: string }
  /** Since when nothing on the page has stood in the way. */
  private clearSince: number | null = null
  private counting: { cause: 'idle' | 'request'; endsAt: number } | null = null
  private running = false
  /** A dialog of the system is open over the page. */
  private dialog = false
  private pressedAt: number | null = null
  /** The countdown ran out and only `waits` holds the page. */
  private countedDown: 'idle' | 'request' | null = null
  private mayLeave = false
  private over = false

  constructor(
    private readonly ports: AutoReturnPorts,
    private readonly reason: WebControlReason,
    /** The agent already handed this same page over and got it back by itself. */
    private readonly repeated: boolean,
  ) {
    this.lastInput = this.lastUse = this.lastTick = ports.now()
    this.seen = ports.page()
  }

  countdown(): AutoReturnCountdown | null {
    if (this.counting === null || !this.ports.enabled()) return null
    return { cause: this.counting.cause, seconds: Math.max(1, Math.ceil((this.counting.endsAt - this.ports.now()) / 1_000)) }
  }

  /** Would go back now, but for the pages it goes with (`waits`). */
  get ready(): boolean {
    return this.countedDown !== null || this.mayLeave
  }

  /** The user did something in the page: any countdown starts over.
   *  `foreign`: a key that went, or may have gone, to a frame of another site.
   *  `press`: a key or a mouse button that may open a dialog; 'away' for a
   *  key that switches programs, after which losing the focus is just that. */
  input(key: boolean, foreign = false, press: boolean | 'away' = key): void {
    // A page that changed since the last tick starts over first: this input is in the new one.
    this.notePage()
    this.active()
    if (press !== false) this.pressedAt = press === 'away' ? null : this.lastInput
    if (key) this.keysSinceRead = this.typedHere = true
    // Moving or scrolling fills in nothing.
    if (key || press !== false) this.touchedHere = true
    if (key && foreign) this.typedInForeign = this.usedForeign = true
    if (this.firstTouch === null) {
      const { documents, url } = this.ports.page()
      this.firstTouch = { documents, url }
    }
  }

  /** The mouse only moved: the countdown starts over, but a user the agent
   *  asked for help has not come yet. */
  moved(): void {
    if (this.reason !== 'agent_handoff') {
      this.input(false)
      return
    }
    this.hovered = true
    this.active()
  }

  private active(): void {
    this.inputs += 1
    this.lastInput = this.lastUse = this.ports.now()
    this.mayLeave = false
    this.left = null
    this.setCounting(null)
  }

  /** The agent asked for the page. */
  asked(): void {
    this.lastUse = this.ports.now()
    if (!this.heldOff) this.askedAt ??= this.ports.now()
  }

  /** The user said "not yet": only they give it back now, or by closing the panel. */
  hold(): void {
    this.heldOff = true
    this.askedAt = null
    this.left = null
    this.mayLeave = false
    this.setCounting(null)
  }

  /** The user closed the panel or wrote to the agent. */
  leave(how: 'panel' | 'message'): Promise<void> {
    if (!this.ports.enabled() || (how === 'message' && (this.heldOff || this.left === 'panel'))) return Promise.resolve()
    this.left = how
    this.readAt = null
    return this.tick()
  }

  stop(): void {
    this.over = true
    this.counting = null
  }

  async tick(): Promise<void> {
    if (this.running || this.over) return
    const now = this.ports.now()
    const stalled = now - this.lastTick > STALL_MS
    this.lastTick = now
    if (!this.ports.enabled()) {
      this.clearSince = null
      this.left = null
      this.mayLeave = false
      this.askedAt = null
      this.setCounting(null)
      return
    }
    if (stalled) {
      this.clearSince = null
      this.setCounting(null)
    }
    this.running = true
    try {
      this.notePage()
      if (this.shouldRead(now)) await this.readNow()
      if (this.over) return
      if (this.left !== null) await this.tryLeave()
      if (!this.over) await this.tryCountdown()
    } finally {
      this.running = false
    }
  }

  private notePage(): void {
    const page = this.ports.page()
    // A click moves the focus only after it was seen here, so it is looked up now.
    if (page.foreignFocus && (this.firstTouch !== null || this.hovered)) this.usedForeign = this.wasInForeign = true
    const now = this.ports.now()
    if (page.windowFocused && this.dialog) {
      this.dialog = false
      this.lastInput = this.lastUse = now
    } else if (!page.windowFocused && this.pressedAt !== null && now - this.pressedAt <= DIALOG_MS) {
      this.dialog = true
    }
    if (page.documents === this.seen.documents && page.url === this.seen.url) return
    if (page.documents !== this.seen.documents) {
      this.typedHere = this.typedInForeign = this.usedForeign = this.wasInForeign = false
      this.touchedHere = false
      this.codeLikeBefore = null
    }
    this.seen = page
    this.reading = null
    this.readAt = null
    this.clearSince = null
    this.setCounting(null)
  }

  private shouldRead(now: number): boolean {
    if (this.readAt === null) return true
    const resting = now - this.lastUse > RESTING_MS
    if (now - this.readAt < (resting ? READ_EVERY_RESTING_MS : READ_EVERY_MS)) return false
    return this.keysSinceRead || this.left !== null || this.askedAt !== null || now - this.lastInput >= IDLE_MS - READ_EVERY_MS
      || this.reason === 'permission'
  }

  private async readNow(): Promise<void> {
    this.keysSinceRead = false
    const before = this.ports.page()
    const reading = await this.ports.read()
    const after = this.ports.page()
    const same = before.documents === after.documents && before.url === after.url
    this.reading = same ? reading : null
    this.readAt = same ? this.ports.now() : null
    if (this.reading !== null) this.codeLikeBefore ??= new Set(this.touchedHere ? [] : this.reading.codeLike)
  }

  private async tryLeave(): Promise<void> {
    this.mayLeave = false
    if (this.ports.page().busy) return
    const page = this.reading
    if (this.left === 'message' && (page === null || page.payment || this.unsure(page))) {
      this.left = null
      return
    }
    if (page !== null && (page.secrets === 'filled' || this.holdsCode(page))) return
    // What the user typed may be a password where it cannot be read.
    if (page === null ? this.typedHere : (page.foreign || this.wasInForeign) && this.typedInForeign) return
    this.mayLeave = true
    if (this.ports.page().waits) return
    this.finish(this.left!)
  }

  /** Something that may be a code was put in here: typed, or pasted with the mouse. */
  private holdsCode(page: PageReading): boolean {
    return page.codeLike.some(held => !this.codeLikeBefore?.has(held))
  }

  private unsure(page: PageReading): boolean {
    return page.unclear || this.wasInForeign || (page.foreign && this.usedForeign)
  }

  /** When this takeover's own countdown may start, and how long it runs. */
  private starts(clearSince: number): Array<{ cause: 'idle' | 'request'; at: number; span: number }> {
    if (this.repeated) return []
    const quiet = Math.max(this.lastInput, clearSince)
    const handedOver = this.reason === 'agent_handoff'
    // Asked for help and nobody has come yet: it waits for them.
    if (handedOver && this.firstTouch === null) return []
    const { documents, url } = this.ports.page()
    const samePage = this.firstTouch?.documents === documents && this.firstTouch.url === url
    const idle = this.reason === 'permission' && this.firstTouch === null ? 0
      : handedOver && samePage ? IDLE_SAME_PAGE_MS : IDLE_MS
    const out: Array<{ cause: 'idle' | 'request'; at: number; span: number }> = [
      { cause: 'idle', at: quiet + idle, span: IDLE_COUNTDOWN_MS },
    ]
    if (this.askedAt !== null) out.push({ cause: 'request', at: Math.max(quiet, this.askedAt), span: REQUEST_COUNTDOWN_MS })
    return out
  }

  private async tryCountdown(): Promise<void> {
    const now = this.ports.now()
    const page = this.reading
    const clear = page !== null && !this.unsure(page) && !page.payment && page.secrets === 'none' && !this.holdsCode(page) && !this.ports.page().busy
    if (!clear || this.heldOff || this.dialog) {
      this.clearSince = null
      this.setCounting(null)
      return
    }
    this.clearSince ??= now
    if (this.countedDown !== null) {
      if (!this.ports.page().waits) await this.lastLook(this.countedDown)
      return
    }
    const next = this.starts(this.clearSince)
      .filter(start => start.at <= now)
      // One that is only starting to show runs its whole length.
      .map(start => ({ cause: start.cause, endsAt: this.counting === null ? now + start.span : start.at + start.span }))
      .sort((a, b) => a.endsAt - b.endsAt)[0]
    if (next === undefined) {
      this.setCounting(null)
      return
    }
    if (this.counting === null || next.endsAt < this.counting.endsAt) this.setCounting(next)
    if (this.counting === null || now < this.counting.endsAt) return
    await this.lastLook(this.counting.cause)
  }

  /** Read once more at the end: the page may have changed under the countdown. */
  private async lastLook(cause: 'idle' | 'request'): Promise<void> {
    const inputs = this.inputs
    await this.readNow()
    const last = this.reading as PageReading | null
    if (this.over || this.heldOff || inputs !== this.inputs || !this.ports.enabled()) return
    if (this.ports.page().foreignFocus && (this.firstTouch !== null || this.hovered)) this.usedForeign = this.wasInForeign = true
    if (last === null || this.unsure(last) || last.payment || last.secrets !== 'none' || this.holdsCode(last) || this.ports.page().busy) {
      this.clearSince = null
      this.setCounting(null)
      return
    }
    // Nothing counts down while it waits for the other page.
    this.setCounting(null)
    this.countedDown = cause
    if (!this.ports.page().waits) this.finish(cause)
  }

  private finish(cause: AutoReturnCause): void {
    this.over = true
    this.counting = null
    this.ports.giveBack(cause)
  }

  private setCounting(next: { cause: 'idle' | 'request'; endsAt: number } | null): void {
    const before = this.counting?.cause
    this.counting = next
    if (next === null) this.countedDown = null
    if (before !== next?.cause) this.ports.changed()
  }
}
