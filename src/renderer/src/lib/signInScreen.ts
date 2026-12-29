/** Whether a screen may hold what a sign-in or a payment shows: an address, a
 *  one-time code, or words about either. Such a screen stays on this computer;
 *  no chat gets its text. Leans to yes: a chat that is told "at the computer"
 *  loses little, a code that got out cannot be taken back.
 *  backend/agent_team_backend/login_panes.py holds the same rules
 *  (holds_sign_in) and checks again before anything is sent. */

/** "code" that is not a code: the programs' own names, and source code as the
 *  launch prompts speak of it. Nor is the plan in Claude Code's opening a payment. */
const NOT_A_CODE = /\bAPI Usage Billing\b|\b(?:claude|qwen|kimi|vs|open|own|source|run|runs|running|execute|executes|executing|edit|untrusted|malicious)\s+code\b/gi

/** A file's path, whose folders may have any name (~/code, ~/login). Not a lone
 *  "/login", nor what may be the rest of an address. */
const PATH = /(?<![\w:/.~\\-])(?:~[\\/]|[A-Za-z]:[\\/]|\/(?=[^\s/]+\/))\S*/g
const withoutPaths = (text: string): string => text.replace(PATH, (path) => (/[?&=%#]/.test(path) ? path : ' '))

const SIGN_IN_SIGNS: RegExp[] = [
  // An address, or the tail of one a narrow pane cut.
  /https?:|\bwww\.|[?&][\w.-]+=/i,
  /\bcodes?\b|passcode|password|\bpins?\b|\botp\b|verif/i,
  /\b(?:sign(?:ed|ing)?|log(?:ged|ging)?)[ -]?(?:in|on|up)\b|\blogin\b|authoriz|authoris|authentic|\boauth\b|credential|api[ -]?key|\btokens?\b/i,
  /\bpay(?:ment|ing)?\b|\bpaid\b|billing|purchase|subscri|upgrade|\bcredits?\b|\bbuy\b|\bquota\b|usage limit/i,
  /登入|登录|登錄|代碼|代码|驗證|验证|授權|授权|密碼|密码|付款|付費|付费|訂閱|订阅|購買|购买|額度|额度/,
  /ログイン|サインイン|認証|コード|パスワード|支払|로그인|인증|코드|비밀번호|결제/,
  // A one-time code: XXXX-XXXX, capitals with digits, or digits alone.
  /(?<![\w/.-])[A-Z0-9]{3,8}(?:-[A-Z0-9]{3,8})+(?![\w/.-])/,
  /(?<![\w/.-])(?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{6,12}(?![\w/.-])/,
  /(?<![\w/.-])\d(?:[ -]?\d){5,8}(?![\w/.-])/,
  // A long run of letters and digits that is no path.
  /(?<![\w/.~-])(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{20,}(?![\w/.-])/,
  // Part of a code, alone on its line: a narrow pane or the program broke it in two.
  /^[ \t│]*(?:(?=[A-Z0-9-]*\d)[A-Z0-9-]{4,12}|[A-Z0-9]{3,8}-)[ \t│]*$/m,
]

/** The same for a CLI's own approval box: the command it asks about may name an
 *  address or a token, so only what a sign-in or a payment itself says counts. */
const IN_AN_APPROVAL: RegExp[] = [
  /\b(?:one[- ]time|device|verification|confirmation|pairing|activation|access|authori[sz]ation|sign[- ]?in|log[- ]?in)\s+code\b/i,
  /\b(?:enter|paste|copy|type|use)\s+(?:the|this|your)\s+(?:[\w-]+\s+)?code\b/i,
  /\b(?:sign|log)(?:ging|ing)?[ -]?in\s+(?:with|to|on|using|at|again|here)\b|\bnot (?:signed|logged) in\b|\blogin method\b|\bin your browser\b/i,
  /\b(?:buy|purchase|add)\s+(?:more\s+|top-up\s+)?credits?\b|\busage credits\b|\bpayment method\b|\bupgrade (?:your|to a) .{0,30}plan\b/i,
  SIGN_IN_SIGNS[4],
  SIGN_IN_SIGNS[5],
]
const ADDRESS = /https?:/i
const ONE_TIME_CODE = /(?<![\w/.-])[A-Z0-9]{4,5}-[A-Z0-9]{4,5}(?![\w/.-])/

/** `approval`: the text is a CLI's approval box for a tool (a command, a file), and nothing else. */
export function holdsSignIn(screen: string, approval = false): boolean {
  const named = withoutPaths(screen)
  if (approval) return IN_AN_APPROVAL.some((sign) => sign.test(named)) || (ADDRESS.test(named) && ONE_TIME_CODE.test(named))
  const text = named.replace(NOT_A_CODE, ' ')
  return SIGN_IN_SIGNS.some((sign) => sign.test(text))
}

const NAMED_SECRET = /\b(?:password|passcode|pin|otp|token|api[ -]?key|secret|code)\b\s*(?:[:：=]|is\b)\s*\S/i

/** The same for a dialog whose own words name a login. Above it: an address, a code, a
 *  named secret, or what a sign-in or a payment says in full, not a word of the
 *  conversation. In it, or on a status line under it: an address or a code, no e-mail. */
export function holdsSignInAboveDialog(told: string, dialog: string): boolean {
  const above = withoutPaths(told.endsWith(dialog) ? told.slice(0, told.length - dialog.length) : told)
  const parts = [SIGN_IN_SIGNS[0], ...SIGN_IN_SIGNS.slice(6)]
  return [...parts, ...IN_AN_APPROVAL, NAMED_SECRET].some((sign) => sign.test(above))
    || parts.some((sign) => sign.test(withoutPaths(dialog.replace(/\S+@\S+/g, ' '))))
}

/** The same for the text a prompt is told with, when `box` is the approval box
 *  in it: only the box may name an address, not the lines above it. */
export function holdsSignInAround(told: string, box: string): boolean {
  if (!box) return holdsSignIn(told)
  const above = told.endsWith(box) ? told.slice(0, told.length - box.length) : box.endsWith(told) ? '' : told
  return holdsSignIn(box, true) || holdsSignIn(above)
}

const SIGN_IN_ROW = /^\W*(?:(?:sign|log)[ -]?in\b|(?:use|enter|paste|provide)\b.*\bapi[ -]?key|claude account with subscription\b|anthropic console account\b)|^(?:登入|登录|ログイン|로그인)/i

/** The rows of an approval box, not of a menu of ways to sign in that takes the
 *  same keys. A box without rows is answered by a letter. */
export function rowsApprove(options: readonly string[]): boolean {
  return !options.length || (options.some((row) => /^\W*(?:yes|allow|approve|accept|run|proceed|ok)\b/i.test(row)) && !options.some((row) => SIGN_IN_ROW.test(row)))
}
