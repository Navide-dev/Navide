// Which screens keep their text off the chats. backend/tests/test_sign_in_screen.py
// runs the same samples against the backend's copy of the rules.
import { describe, expect, it } from 'vitest'
import { holdsSignIn, holdsSignInAround } from '../signInScreen'

// Made up, and put together here: no address or code stands in this file.
const URL = ['https', '://', 'login.example.test', '/activate'].join('')
const CODE = ['WXYZ', '2345'].join('-')
const DIGITS = ['482', '913'].join('')

const trust = (folder: string): string => ` You are in ${folder}\n\n Trust this folder? Codex can read, edit, and run files here.\n\n › 1. Trust and continue\n   2. Open restricted`

describe('holdsSignIn', () => {
  it.each([
    ['an address', `Open this page:\n${URL}`],
    ['the tail of an address a narrow pane cut', `  ${['cli', 'state=abc'].join('?')}`],
    ['a one-time code by itself', `  ${CODE}  `],
    ['a code without a dash', ['K7', 'Q2', 'ZP'].join('')],
    ['a code of digits', `Your number: ${['482', '913'].join('')}`],
    ['a long key', ['abcd1234', 'efgh5678', 'ijkl9012'].join('')],
    ['the word code', 'Paste the code here'],
    ['a way to sign in', 'Select login method:\n› 1. Account\n  2. Other'],
    ['signing in, without a word of a code', 'You are not signed in.'],
    ['a payment', '› 1. Buy more credits\n  2. Wait'],
    ['a plan to pay for', 'Upgrade to continue'],
    ['Chinese', '請輸入驗證碼'],
    ['a word of a code right after Chinese', '請輸入code'],
    ['an address and how to use it', `Use the url below to sign in\n${URL}`],
    ['signing in elsewhere', `Finish signing in via your browser\n${URL}`],
    ['digits alone', DIGITS],
    ['a code in two lines', ' WXYZ\n 2345'],
    ['a code in two lines, at its dash', ' WXYZ-\n QRST'],
    ['a command to sign in', 'Run /login'],
    ['a sign-in under a folder of that name', `${trust('~/code/app')}\n Paste code here`],
    ['the rest of an address, which is no path', ['/oauth/authorize', 'code=abc'].join('?')],
    ['Simplified Chinese', '请先登录'],
    ['Japanese', '認証が必要です'],
    ['Korean', '로그인이 필요합니다'],
  ])('keeps %s back', (_name, screen) => {
    expect(holdsSignIn(screen)).toBe(true)
  })

  it.each([
    ['a command that names an address', `Would you like to run the following command?\n $ curl ${URL}?token=1\n› 1. Yes`, false],
    ['a command that names a code', 'Would you like to run the following command?\n $ git commit -m "check the exit code"\n› 1. Yes', false],
    ['an address and a one-time code', `Allow this device? Open ${URL}\n ${CODE}\n› 1. Allow`, true],
    ['a device code', `Enter the device code\n› 1. Allow`, true],
    ['a payment', 'Buy more credits?\n› 1. Yes', true],
  ])('in an approval box, %s', (_name, screen, kept) => {
    expect(holdsSignIn(screen, true)).toBe(kept)
  })

  // The lines above an approval box, told with it.
  const BOX = `Would you like to run the following command?\n $ curl ${URL}?token=1\n› 1. Yes`
  it.each([
    ['nothing', '', false],
    ['the opening', ' Claude Code v2.1.329\n Opus 5.5 · API Usage Billing\n ~/code/app\n', false],
    ['an address alone', ` ${URL}\n`, true],
    ['an address and how to use it', ` Use the url below to sign in\n ${URL}\n Paste code here if prompted\n`, true],
    ['signing in elsewhere', ` Finish signing in via your browser\n ${URL}\n`, true],
    ['a code alone', ` ${CODE}\n`, true],
    ['digits alone', ` ${DIGITS}\n`, true],
    ['a code without a dash', ` ${['K7', 'Q2', 'ZP'].join('')}\n`, true],
    ['a code in two lines', ' WXYZ\n 2345\n', true],
  ])('above an approval box, %s', (_name, above, kept) => {
    expect(holdsSignInAround(above + BOX, BOX)).toBe(kept)
  })

  it('reads all of it as any screen when the box is not known, and only the box when that is all', () => {
    expect(holdsSignInAround(BOX, '')).toBe(true)
    expect(holdsSignInAround(BOX.slice(-20), BOX)).toBe(false)
  })

  it.each(['~/code/app', '~/Code/app', '~/token-tool', '~/login', '~/upgrade-kit', '~/pay-app', '/Users/alex/code/app', '/Users/alex/登入頁', 'C:\\code\\app'])(
    'lets a trust dialog for %s through', (folder) => {
      expect(holdsSignIn(trust(folder))).toBe(false)
    })

  it.each([
    ['a trust dialog', ' You are in /Users/alex/proj-20261226/v2\n\n Trust this folder? Codex can read, edit, and run files here, subject to your permission settings.\n\n › 1. Trust and continue\n   2. Open restricted'],
    ["Claude Code's trust dialog", " Accessing workspace:\n /Users/alex/proj\n\n Quick safety check: Is this a project you created or one you trust? (Like your own code, a well-known\n open source project, or work from your team).\n\n Claude Code'll be able to read, edit, and execute files here.\n\n ❯ 1. Yes, I trust this folder\n   2. No, exit\n\n Enter to confirm · Esc to cancel"],
    ['a theme menu', ' Pick a theme\n ❯ 1. Dark\n   2. Light\n\n Enter to confirm'],
    ['a hooks notice', ' Hooks need review\n 1 hook is new or changed.\n\n › 1. Review hooks\n   2. Trust all and continue\n\n Press enter to confirm or esc to go back'],
  ])('lets %s through', (_name, screen) => {
    expect(holdsSignIn(screen)).toBe(false)
  })
})
