import { describe, expect, it } from 'vitest'
import {
  AutoReturnWatch,
  fieldsToEmpty,
  isPaymentUrl,
  readPage,
  type AutoReturnCause,
  type PageReading,
} from './webAutoReturn'
import { snapshotFields } from './webSecretGuard'
import type { WebControlReason } from './webCapability'

interface FakeNode { name: string; id: number; parent?: number; attributes?: Record<string, string>; value?: string; hidden?: boolean; readable?: boolean }

/** A one-document DOMSnapshot of `nodes`. */
function snapshot(nodes: FakeNode[]) {
  const strings: string[] = []
  const at = (text: string): number => {
    const known = strings.indexOf(text)
    return known >= 0 ? known : strings.push(text) - 1
  }
  const filled = nodes.map((node, index) => ({ node, index })).filter(({ node }) => node.value !== undefined)
  const drawn = nodes.map((node, index) => ({ node, index })).filter(({ node }) => !node.hidden)
  return {
    documents: [{
      frameId: at('main'),
      documentURL: at('https://example.com/'),
      nodes: {
        nodeName: nodes.map(node => at(node.name)),
        backendNodeId: nodes.map(node => node.id),
        parentIndex: nodes.map(node => node.parent ?? -1),
        attributes: nodes.map(node => Object.entries(node.attributes ?? {}).flatMap(([key, value]) => [at(key), at(value)])),
        inputValue: { index: filled.map(({ index }) => index), value: filled.map(({ node }) => at(node.value!)) },
        contentDocumentIndex: { index: nodes.flatMap((node, index) => (node.readable ? [index] : [])), value: [] },
      },
      layout: { nodeIndex: drawn.map(({ index }) => index), bounds: drawn.map(() => [0, 0, 200, 30]) },
    }],
    strings,
  }
}

const input = (attributes: Record<string, string>, value?: string, hidden = false): FakeNode =>
  ({ name: 'INPUT', id: 1, attributes, ...(value === undefined ? {} : { value }), hidden })
const read = (nodes: FakeNode[], url = 'https://example.com/', remembered = new Set<number>()) =>
  readPage(snapshot(nodes), url, remembered)

describe('readPage', () => {
  it('finds nothing in the way on an ordinary page', () => {
    expect(read([input({ type: 'search', name: 'q' }, 'cats')])).toEqual({ secrets: 'none', payment: false, unclear: false, foreign: false, codeLike: [] })
  })

  it.each<Record<string, string>>([
    { type: 'password' },
    { type: 'text', autocomplete: 'one-time-code' },
    { type: 'text', name: 'otp' },
    { type: 'tel', id: 'verification-code' },
    { type: 'text', placeholder: '請輸入驗證碼' },
    { type: 'text', name: 'user_password' },
    { type: 'text', name: 'otpCode' },
    { type: 'text', id: 'totpPin' },
    { type: 'text', name: 'smsOtp' },
    { type: 'text', name: 'loginOTPCode' },
    { type: 'text', inputmode: 'numeric', maxlength: '6' },
    { type: 'text', pattern: '[0-9]*', maxlength: '1' },
    { type: 'text', inputmode: ' Numeric ', maxlength: '6' },
    { type: 'text', pattern: '^[0-9]{6}$' },
    { type: 'text', pattern: '(\\d{4,8})' },
    { type: 'text', inputmode: 'numeric', minlength: '6' },
  ])('sees a password or code field: %j', (attributes) => {
    expect(read([input(attributes)])?.secrets).toBe('present')
    expect(read([input(attributes, '1')])?.secrets).toBe('filled')
    // Out of sight and empty, it stands in nobody's way.
    expect(read([input(attributes, undefined, true)])?.secrets).toBe('none')
  })

  it.each<Record<string, string>>([
    { type: 'text', autocomplete: 'cc-number' },
    { type: 'tel', name: 'cardNumber' },
    { type: 'text', id: 'cvc' },
    { type: 'text', name: 'cvvNumber' },
    { type: 'text', name: 'paymentCvc' },
  ])('takes a card field for a payment: %j', (attributes) => {
    expect(read([input(attributes)])).toMatchObject({ payment: true, secrets: 'present' })
  })

  it('goes by what a digits-only box of no given length holds', () => {
    const box = { type: 'text', inputmode: 'numeric' }
    expect(read([input(box, '123456')])?.secrets).toBe('filled')
    expect(read([input(box, '2')])?.secrets).toBe('none')
    expect(read([input({ ...box, maxlength: '3' }, '2')])?.secrets).toBe('none')
    expect(read([input({ ...box, maxlength: '10' }, '123-456')])?.secrets).toBe('filled')
    expect(read([input({ type: 'text', pattern: '[0-9]{6}', maxlength: '20' })])?.secrets).toBe('present')
    const [field] = fieldsToEmpty(snapshotFields(snapshot([input(box, '123456')])), new Set())
    expect(field.secret).toBe(true)
  })

  it('is not slowed down by a very long name', () => {
    const started = Date.now()
    read([input({ type: 'text', name: 'A'.repeat(1_000_000), pattern: '('.repeat(1_000_000) }, '1')])
    expect(Date.now() - started).toBeLessThan(1_000)
  })

  it('remembers a password field that turned into a text field', () => {
    const remembered = new Set<number>()
    read([input({ type: 'password' })], undefined, remembered)
    expect(read([input({ type: 'text' }, 'shown')], undefined, remembered)?.secrets).toBe('filled')
    expect(read([input({ type: 'text' }, 'shown')])?.secrets).toBe('none')
  })

  it.each([
    'Scan the QR code to log in', '請用手機掃描 QR code 登入', 'Check your phone', '請在手機上同意',
    'Scan the QR code', '掃描 QR Code', '請在手機上按「是」', 'Tap Yes on your phone', 'Escanea el código QR',
    'QRコードをスキャンしてください', 'スマートフォンで承認してください', 'QR 코드를 스캔하세요', '請用手機確認', 'スマートフォンのアプリで承認してください', '휴대폰 앱에서 승인하세요', 'Approve the request on your phone',
  ])('is unsure of a page that signs in on another device: %s', (text) => {
    const page = snapshot([{ name: '#text', id: 5 }])
    const withText = { ...page, strings: [...page.strings, text] }
    const nodes = { ...page.documents[0].nodes, nodeValue: [page.strings.length] }
    const read = (layout: unknown) => readPage({ ...withText, documents: [{ ...page.documents[0], nodes, layout }] }, 'https://example.com/', new Set())
    expect(read(page.documents[0].layout)?.unclear).toBe(true)
    expect(read({ nodeIndex: [], bounds: [] })?.unclear).toBe(false)
  })

  it('reads a sentence split over several nodes, and leaves other talk of phones alone', () => {
    const texts = (...said: string[]) => {
      const page = snapshot(said.map((_, i) => ({ name: '#text', id: i + 1 })))
      const nodes = { ...page.documents[0].nodes, nodeValue: said.map((_, i) => page.strings.length + i) }
      return readPage({ strings: [...page.strings, ...said], documents: [{ ...page.documents[0], nodes }] }, 'https://example.com/', new Set())
    }
    expect(texts('Tap', 'Yes', 'on your phone')?.unclear).toBe(true)
    // Far down a long page too.
    expect(texts(...Array.from({ length: 400 }, (_, i) => `${i} `.padEnd(200, 'word ')), 'Tap Yes on', 'your phone')?.unclear).toBe(true)
    expect(texts('Also available on your phone', '手機版')?.unclear).toBe(false)
    expect(texts('手機', '確認', '携帯電話番号', '確認', '휴대전화 번호', '확인')?.unclear).toBe(false)
  })

  it('is unsure of a sign-in page by its address', () => {
    expect(read([], 'https://example.com/login')?.unclear).toBe(true)
    expect(read([], 'https://accounts.google.com/v3/x')?.unclear).toBe(true)
    expect(read([], 'https://example.com/blog')?.unclear).toBe(false)
  })

  it('notes a frame it cannot read, and is unsure of a sign-in one or one without an address', () => {
    const frame = (over: Partial<FakeNode>): FakeNode => ({ name: 'IFRAME', id: 9, attributes: { src: 'https://other.example/' }, ...over })
    const plain = { secrets: 'none', payment: false, codeLike: [] }
    expect(read([frame({})])).toEqual({ ...plain, unclear: false, foreign: true })
    expect(read([frame({ readable: true })])).toEqual({ ...plain, unclear: false, foreign: false })
    expect(read([frame({ hidden: true })])).toEqual({ ...plain, unclear: false, foreign: false })
    for (const attributes of [
      {}, { src: 'about:blank' }, { src: 'https://accounts.google.com/v3/signin' }, { src: 'https://shop.example/login/frame' },
      { src: 'https://auth.example/x' },
    ] as Record<string, string>[]) expect(read([frame({ attributes })])?.unclear, JSON.stringify(attributes)).toBe(true)
    // A sign-in button is on many an ordinary page.
    for (const at of ['button', 'iframe/select']) {
      expect(read([frame({ attributes: { src: `https://accounts.google.com/gsi/${at}` } })])).toEqual({ ...plain, unclear: false, foreign: true })
    }
    expect(read([frame({ attributes: { src: 'https://js.stripe.com/v3/card' } })])?.payment).toBe(true)
  })

  it('has no answer for something that is not a snapshot', () => {
    expect(readPage(null, 'https://example.com/', new Set())).toBeNull()
    expect(readPage({ documents: [], strings: [] }, 'https://example.com/', new Set())).toBeNull()
  })
})

describe('isPaymentUrl', () => {
  it('knows providers and payment paths, and leaves other pages alone', () => {
    for (const url of ['https://checkout.stripe.com/c/x', 'https://shop.example/checkout', 'https://shop.example/checkouts/cn/abc', 'https://shop.example/cart/checkoutStep2', 'https://shop.example/zh/付款', 'https://pay.example.com/']) {
      expect(isPaymentUrl(url), url).toBe(true)
    }
    for (const url of ['https://example.com/', 'https://example.com/display', 'https://notstripe.com/', 'about:blank', '']) {
      expect(isPaymentUrl(url), url).toBe(false)
    }
  })
})

describe('a code the field itself does not name', () => {
  const page = (said: string, attributes: Record<string, string>, value: string, remembered = new Set<number>()) => {
    const shot = snapshot([{ name: '#text', id: 1 }, { name: 'INPUT', id: 2, attributes, value }])
    const nodes = { ...shot.documents[0].nodes, nodeValue: [shot.strings.length, -1] }
    return readPage({ strings: [...shot.strings, said], documents: [{ ...shot.documents[0], nodes }] }, 'https://example.com/', remembered)
  }

  it('is known by a plain name', () => {
    expect(read([input({ type: 'text', name: 'code', maxlength: '6' }, '123456')])?.secrets).toBe('filled')
    expect(read([input({ type: 'text', id: 'captcha' }, 'x7k2')])?.secrets).toBe('filled')
    expect(read([input({ type: 'text', placeholder: '簡訊碼' }, '1')])?.secrets).toBe('filled')
    expect(read([input({ type: 'text', name: 'country_code' }, 'TW')])?.secrets).toBe('none')
  })

  it.each([
    '驗證碼', '验证码', 'Verification code', '認証コード', '인증번호', 'Bestätigungscode', 'Code de vérification',
    'Código de verificación', 'Código de verificação', 'Код подтверждения', 'Mã xác minh',
  ])('is known by what the page says: %s', (said) => {
    const remembered = new Set<number>()
    expect(page(said, { type: 'text', name: 'x1' }, '482913', remembered)).toMatchObject({ unclear: true, secrets: 'filled' })
    expect([...remembered]).toEqual([2])
    expect(page('Your order', { type: 'text', name: 'x1' }, '482913')).toMatchObject({ unclear: false, secrets: 'none', codeLike: ['2:482913'] })
  })

  it.each(['123 456', '123-456', 'G-482913', 'x7k2p9'])('is known however it is written: %s', (value) => {
    expect(page('Verification code', { type: 'text', name: 'x1' }, value)?.secrets).toBe('filled')
  })

  it('is known one box a character, and leaves other words alone', () => {
    expect(page('Verification code', { type: 'text', name: 'x1', maxlength: '1' }, '4')?.secrets).toBe('filled')
    expect(page('Verification code', { type: 'text', name: 'city' }, 'Taipei')?.secrets).toBe('none')
    // Four fields nobody types into are no boxes of a code.
    const shot = snapshot([{ name: '#text', id: 1 }, ...[2, 3, 4, 5].map(id => ({ name: 'INPUT', id, attributes: { type: id % 2 ? 'hidden' : 'radio' }, value: '1' })),
      { name: 'INPUT', id: 6, attributes: { type: 'text', name: 'x1' }, value: '4' }])
    const nodes = { ...shot.documents[0].nodes, nodeValue: [shot.strings.length, -1, -1, -1, -1, -1] }
    expect(readPage({ strings: [...shot.strings, 'Verification code'], documents: [{ ...shot.documents[0], nodes }] }, 'https://example.com/', new Set())?.secrets).toBe('none')
    // One box that does not say so may be a count.
    expect(page('Verification code', { type: 'text', name: 'x1' }, '4')?.secrets).toBe('none')
  })

  it('may be one by what the fields hold, whatever anything says', () => {
    const held = (...fields: Array<[Record<string, string>, string]>) =>
      read(fields.map(([attributes, value], i) => ({ ...input({ type: 'text', ...attributes }, value), id: i + 1 })))?.codeLike.map(at => Number(at.split(':')[0]))
    for (const value of ['4829', '482913', '482 913', '482-913', '12345678']) expect(held([{ name: 'x1' }, value]), value).toEqual([1])
    for (const value of ['123', '123456789', 'Taipei', '10.50']) expect(held([{ name: 'x1' }, value]), value).toEqual([])
    expect(held([{ name: 'zip' }, '10001'], [{ name: 'amount' }, '2500'])).toEqual([])
    // An email beside it, or a search box: still the form of a code.
    expect(held([{ name: 'x1' }, '482913'], [{ name: 'mail' }, 'a@b.example'], [{ name: 'later' }, ''])).toEqual([1])
    const box: [Record<string, string>, string] = [{ maxlength: '1' }, '4']
    expect(held(box, box, box, box, box, box)).toEqual([1, 2, 3, 4, 5, 6])
    expect(held(box, box, box)).toEqual([])
    // Boxes that do not say they take one character only.
    const bare: [Record<string, string>, string] = [{}, '4']
    expect(held(bare, bare, bare, bare, bare, bare)).toEqual([1, 2, 3, 4, 5, 6])
    expect(held(bare, bare, bare)).toEqual([])
    // Out of sight too: the page may have hidden the box once filled in.
    expect(read([input({ type: 'text' }, '482913', true)])?.codeLike).toEqual(['1:482913'])
  })

  it('goes back with a form that holds much else, but for a page to sign in or verify', () => {
    const address = [['name', 'Lin'], ['road', '1200'], ['year', '1990'], ['city', 'Taipei']]
      .map(([name, value], i) => ({ ...input({ type: 'text', name }, value), id: i + 1, parent: 0 }))
    const nodes = [{ name: 'FORM', id: 5 }, ...address]
    expect(read(nodes)?.codeLike).toEqual([])
    expect(read(nodes, 'https://example.com/verify')?.codeLike).toEqual(['2:1200', '3:1990'])
    const titled = (title: string) => {
      const shot = snapshot(nodes)
      return readPage({ strings: [...shot.strings, title], documents: [{ ...shot.documents[0], title: shot.strings.length }] }, 'https://example.com/', new Set())
    }
    expect(titled('Two-step verification')?.codeLike).toEqual(['2:1200', '3:1990'])
    expect(titled('Delivery address')?.codeLike).toEqual([])
    // Another form of the page has its own count.
    const code = { ...input({ type: 'text', name: 'x1' }, '482913'), id: 8, parent: 5 }
    expect(read([...nodes, { name: 'FORM', id: 7 }, code])?.codeLike).toEqual(['8:482913'])
  })

  it('names more fields and says it in more ways', () => {
    for (const name of ['vcode', 'yzm', 'checkcode', 'valid_code', 'code1', 'digit1', 'otp']) {
      expect(read([input({ type: 'text', name }, 'A7K2P9')])?.secrets, name).toBe('filled')
    }
    for (const said of ['OTP', '2FA code', '一次性密碼', '動態密碼', '認證碼', '动态码', '校验码', 'ワンタイムパスワード', '認証番号',
      'Einmalcode', 'Code à usage unique', 'Código de un solo uso', 'Код из СМС']) {
      expect(page(said, { type: 'text', name: 'x1' }, 'A7K2P9')?.secrets, said).toBe('filled')
    }
  })

  it.each(['請輸入 6 位數字', '请输入6位数字', 'We resent the code', 'We sent you a code'])('is asked for by: %s', (said) => {
    expect(page(said, { type: 'text', name: 'q' }, '')?.unclear).toBe(true)
  })

  it.each([
    'present in the code', 'represent error codes', 'absent from the source code', 'consent to the code of conduct',
    '電話末 4 位數', '統一編號 8 位數', 'Sentry error codes', 'The sentence in the code comment',
    'sentinel value in code', 'sentiment analysis code', 'resentment over the code',
  ])('is not what an ordinary page talks of: %s', (said) => {
    expect(page(said, { type: 'text', name: 'q' }, '')).toMatchObject({ unclear: false, secrets: 'none' })
  })

  it('is never emptied for what it holds alone', () => {
    const fields = snapshotFields(snapshot([input({ type: 'text', name: 'x1' }, '482913')]))
    expect(fieldsToEmpty(fields, new Set())[0].secret).toBe(false)
  })

  it.each(['Enter the 6-digit code', 'Enter your code', 'We sent you a code', '請輸入 6 位數代碼'])('is known by more ways to say it: %s', (said) => {
    expect(page(said, { type: 'text', name: 'x1' }, '482913')).toMatchObject({ unclear: true, secrets: 'filled' })
  })

  it('is not a postal code or an amount', () => {
    for (const name of ['zip', 'postal_code', 'amount']) {
      expect(read([input({ type: 'text', name, inputmode: 'numeric', maxlength: '5' }, '10001')])?.secrets, name).toBe('none')
    }
  })
})

describe('isSensitiveField', () => {
  it.each([
    ['INPUT', { type: 'text', name: 'apiKey' }], ['INPUT', { type: 'text', placeholder: 'Access token' }],
    ['INPUT', { type: 'text', name: 'client_secret' }], ['TEXTAREA', { name: 'password_list' }],
    ['TEXTAREA', { name: 'recovery_codes' }], ['TEXTAREA', { placeholder: '復原碼' }],
  ])('knows keys and recovery codes: %s %o', (name, attributes) => {
    expect(read([{ name, id: 1, attributes: attributes as Record<string, string>, value: 'x' }])?.secrets).toBe('filled')
    expect(read([{ name, id: 1, attributes: { name: 'comment' }, value: 'x' }])?.secrets).toBe('none')
  })
})

describe('fieldsToEmpty', () => {
  it('marks codes, card fields and remembered passwords, and no ordinary field', () => {
    const nodes = [
      { ...input({ autocomplete: 'one-time-code' }, '1'), id: 1 },
      { ...input({ autocomplete: 'cc-number' }, '4'), id: 2 },
      { ...input({ type: 'text' }, 'shown'), id: 3 },
      { ...input({ type: 'text', name: 'city' }, 'Taipei'), id: 4 },
    ]
    const marked = fieldsToEmpty(snapshotFields(snapshot(nodes)), new Set([3])).filter(field => field.secret)
    expect(marked.map(field => field.backendNodeId)).toEqual([1, 2, 3])
  })
})

const CLEAR: PageReading = { secrets: 'none', payment: false, unclear: false, foreign: false, codeLike: [] }

/** A takeover on a clock of its own; `run(n)` lets n seconds pass. */
function takeover(reason: WebControlReason = 'manual_takeover', repeated = false) {
  const world = {
    now: 1_000_000,
    on: true,
    reading: CLEAR as PageReading | null,
    page: { documents: 1, url: 'https://example.com/a', busy: false, foreignFocus: false, windowFocused: true, waits: false },
    returned: [] as AutoReturnCause[],
    onRead: null as (() => void) | null,
  }
  const watch = new AutoReturnWatch({
    now: () => world.now,
    enabled: () => world.on,
    read: async () => { world.onRead?.(); return world.reading },
    page: () => ({ ...world.page }),
    giveBack: (cause) => { world.returned.push(cause) },
    changed: () => {},
  }, reason, repeated)
  const run = async (seconds: number): Promise<void> => {
    for (let i = 0; i < seconds; i++) {
      world.now += 1_000
      await watch.tick()
    }
  }
  return { world, watch, run }
}

describe('what may be a code', () => {
  it('stays with the user once they typed on the page, however they leave', async () => {
    const { world, watch, run } = takeover()
    await run(1)
    watch.input(true)
    world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await run(60)
    expect(watch.countdown()).toBeNull()
    await watch.leave('message')
    await run(60)
    expect(world.returned).toEqual([])
    await watch.leave('panel')
    await run(60)
    expect(world.returned).toEqual([])
    world.reading = CLEAR
    // A page nobody has touched for a minute is read every 15 s.
    await run(15)
    expect(world.returned).toEqual(['panel'])
  })

  it('stays when it was pasted with the mouse', async () => {
    const { world, watch, run } = takeover()
    await run(1)
    watch.input(false, false, true)
    world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await run(60)
    expect(world.returned).toEqual([])
  })

  it('stays when the user was at it before the first look, or changed what was there', async () => {
    const early = takeover()
    early.watch.input(false, false, true)
    early.world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await early.run(60)
    expect(early.world.returned).toEqual([])
    const changed = takeover()
    changed.world.reading = { ...CLEAR, codeLike: ['7:2026'] }
    await changed.run(1)
    changed.watch.input(false, false, true)
    changed.world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await changed.run(60)
    expect(changed.world.returned).toEqual([])
  })

  it('stays when it was put into a page that came up a moment ago', async () => {
    const { world, watch, run } = takeover()
    await run(1)
    world.page = { ...world.page, documents: 2, url: 'https://example.com/b' }
    watch.input(false, false, true)
    world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await run(60)
    expect(world.returned).toEqual([])
  })

  it('goes back when the mouse only moved over a page that came up with it', async () => {
    const { world, watch, run } = takeover()
    await run(1)
    world.page = { ...world.page, documents: 2, url: 'https://example.com/b' }
    watch.input(false)
    world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await run(60)
    expect(world.returned).toHaveLength(1)
  })

  it('holds nothing when the page had it all along', async () => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, codeLike: ['7:482913'] }
    await run(1)
    watch.input(false)
    await run(30)
    expect(world.returned).toEqual(['idle'])
  })
})

describe('stopping', () => {
  it('counts down 5 s after 15 s without input, then gives the page back once', async () => {
    const { world, watch, run } = takeover()
    watch.input(false)
    await run(15)
    expect(watch.countdown()).toBeNull()
    await run(1)
    expect(watch.countdown()).toEqual({ cause: 'idle', seconds: 5 })
    await run(4)
    expect(world.returned).toEqual([])
    await run(10)
    expect(world.returned).toEqual(['idle'])
  })

  it('starts over on any input', async () => {
    const { world, watch, run } = takeover()
    await run(17)
    expect(watch.countdown()).not.toBeNull()
    watch.input(false)
    expect(watch.countdown()).toBeNull()
    await run(14)
    expect(watch.countdown()).toBeNull()
    expect(world.returned).toEqual([])
  })

  it('lets the user win when they act during the last look at the page', async () => {
    const { world, watch, run } = takeover()
    await run(19)
    world.onRead = () => watch.input(true)
    await run(3)
    expect(world.returned).toEqual([])
    expect(watch.countdown()).toBeNull()
  })

  it.each([
    ['a password field', { ...CLEAR, secrets: 'present' }],
    ['a typed code', { ...CLEAR, secrets: 'filled' }],
    ['a payment page', { ...CLEAR, payment: true }],
    ['a page not wholly readable', { ...CLEAR, unclear: true }],
    ['a page that cannot be read', null],
  ] as Array<[string, PageReading | null]>)('never counts down on %s, asked or not', async (_name, reading) => {
    const { world, watch, run } = takeover()
    world.reading = reading
    watch.asked()
    await run(120)
    expect(watch.countdown()).toBeNull()
    expect(world.returned).toEqual([])
  })

  it('waits its whole time again once the sign-in page is left', async () => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, secrets: 'present' }
    await run(40)
    world.reading = CLEAR
    world.page = { documents: 2, url: 'https://example.com/home', busy: false, foreignFocus: false, windowFocused: true, waits: false }
    await run(15)
    expect(watch.countdown()).toBeNull()
    await run(7)
    expect(world.returned).toEqual(['idle'])
  })

  it('stops the countdown when the page turns out sensitive at the end', async () => {
    const { world, run } = takeover()
    await run(19)
    world.reading = { ...CLEAR, payment: true }
    await run(5)
    expect(world.returned).toEqual([])
  })

  it('does not hand over the moment the computer wakes up', async () => {
    const { world, watch, run } = takeover()
    await run(3)
    world.now += 3_600_000
    await watch.tick()
    expect(world.returned).toEqual([])
    expect(watch.countdown()).toBeNull()
  })

  it('waits while the page loads', async () => {
    const { world, watch, run } = takeover()
    world.page = { ...world.page, busy: true }
    await run(60)
    expect(watch.countdown()).toBeNull()
    expect(world.returned).toEqual([])
  })
})

describe('a page with a frame of another site', () => {
  it('goes back like any other while the user leaves the frame alone', async () => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, foreign: true }
    watch.input(true, false)
    await run(22)
    expect(world.returned).toEqual(['idle'])
  })

  it.each(['clicked', 'typed'])('waits once the user %s in it, until another page', async (how) => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, foreign: true }
    watch.input(how === 'typed', how === 'typed')
    world.page = { ...world.page, foreignFocus: how === 'clicked' }
    await run(1)
    world.page = { ...world.page, foreignFocus: false }
    await run(60)
    await watch.leave('message')
    expect(world.returned).toEqual([])
    world.page = { ...world.page, documents: 2, url: 'https://example.com/b' }
    await run(25)
    expect(world.returned).toEqual(['idle'])
  })

  it('does not take the focus a page gave its own frame for the user', async () => {
    const { world, run } = takeover()
    world.reading = { ...CLEAR, foreign: true }
    world.page = { ...world.page, foreignFocus: true }
    await run(22)
    expect(world.returned).toEqual(['idle'])
  })
})

describe('a dialog the page opened', () => {
  it.each([true, false])('holds the page after a press took the focus from the window (key: %s)', async (key) => {
    const { world, watch, run } = takeover()
    watch.input(key, false, true)
    world.page = { ...world.page, windowFocused: false }
    await run(120)
    expect(watch.countdown()).toBeNull()
    expect(world.returned).toEqual([])
    world.page = { ...world.page, windowFocused: true }
    await run(15)
    expect(watch.countdown()).toBeNull()
    await run(7)
    expect(world.returned).toEqual(['idle'])
  })

  it('is not the user going to another program by the keyboard', async () => {
    const { world, watch, run } = takeover()
    watch.input(false, false, true)
    watch.input(true, false, 'away')
    world.page = { ...world.page, windowFocused: false }
    await run(22)
    expect(world.returned).toEqual(['idle'])
  })

  it('is not another program the user went to later', async () => {
    const { world, watch, run } = takeover()
    watch.input(false, false, true)
    await run(5)
    world.page = { ...world.page, windowFocused: false }
    await run(20)
    expect(world.returned).toEqual(['idle'])
  })
})

describe('pages that go back together', () => {
  it.each(['countdown', 'panel'] as const)('is ready but stays until the other one is (%s)', async (how) => {
    const { world, watch, run } = takeover()
    world.page = { ...world.page, waits: true }
    if (how === 'panel') await watch.leave('panel')
    await run(25)
    expect([watch.ready, watch.countdown(), world.returned]).toEqual([true, null, []])
    watch.input(false)
    expect(watch.ready).toBe(false)
    await run(25)
    world.page = { ...world.page, waits: false }
    await run(1)
    expect(world.returned).toEqual(['idle'])
  })
})

describe('waiting for the other page', () => {
  it('reads the page no more often than before, and drops out when it turns sensitive', async () => {
    const { world, run } = takeover()
    world.page = { ...world.page, waits: true }
    await run(25)
    let reads = 0
    world.onRead = () => { reads++ }
    await run(30)
    expect(reads).toBeLessThanOrEqual(10)
    world.reading = { ...CLEAR, secrets: 'filled' }
    world.page = { ...world.page, waits: false }
    await run(4)
    expect(world.returned).toEqual([])
  })
})

describe('a page nobody touches', () => {
  it.each([
    ['the user types', (watch: AutoReturnWatch) => watch.input(true)],
    ['the user moves the mouse', (watch: AutoReturnWatch) => watch.moved()],
    ['the agent asks', (watch: AutoReturnWatch) => watch.asked()],
  ])('is read every 15 s after a minute, and every 3 s again once %s', async (_who, touch) => {
    const { world, watch, run } = takeover()
    // It stays with the user all along.
    world.reading = { ...CLEAR, payment: true }
    let reads = 0
    world.onRead = () => { reads++ }
    await run(30)
    expect(reads).toBeGreaterThanOrEqual(6)
    await run(60)
    reads = 0
    await run(45)
    expect(reads).toBe(3)
    touch(watch)
    // Nothing is due in the first seconds after input.
    await run(15)
    reads = 0
    await run(30)
    expect(reads).toBe(10)
    expect(world.returned).toEqual([])
  })

  it('is read every 3 s again once a dialog of the system over it is closed', async () => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, payment: true }
    watch.input(false, false, true)
    world.page = { ...world.page, windowFocused: false }
    await run(120)
    world.page = { ...world.page, windowFocused: true }
    await run(15)
    let reads = 0
    world.onRead = () => { reads++ }
    await run(30)
    expect(reads).toBe(10)
    expect(world.returned).toEqual([])
  })
})

describe('the agent asks', () => {
  it('counts down 10 s, and input starts it over', async () => {
    const { world, watch, run } = takeover()
    watch.input(true)
    watch.asked()
    await run(1)
    expect(watch.countdown()).toEqual({ cause: 'request', seconds: 10 })
    await run(5)
    watch.input(true)
    await run(9)
    expect(world.returned).toEqual([])
    await run(3)
    expect(world.returned).toEqual(['request'])
  })

  it('shows one countdown: the one that ends first', async () => {
    const { world, watch, run } = takeover()
    await run(17)
    expect(watch.countdown()?.cause).toBe('idle')
    watch.asked()
    await run(1)
    expect(watch.countdown()?.cause).toBe('idle')
    await run(5)
    expect(world.returned).toEqual(['idle'])
  })
})

describe('not yet', () => {
  it('stops both countdowns and ignores a message, but not closing the panel', async () => {
    const { world, watch, run } = takeover()
    await run(17)
    watch.hold()
    watch.asked()
    await run(60)
    await watch.leave('message')
    await run(3)
    expect(watch.countdown()).toBeNull()
    expect(world.returned).toEqual([])
    await watch.leave('panel')
    expect(world.returned).toEqual(['panel'])
  })
})

describe('leaving', () => {
  it.each(['panel', 'message'] as const)('gives the page back at once (%s)', async (how) => {
    const { world, watch, run } = takeover()
    watch.input(true)
    await watch.leave(how)
    await run(60)
    expect(world.returned).toEqual([how])
  })

  it.each(['panel', 'message'] as const)('waits for a typed secret to go first (%s)', async (how) => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, secrets: 'filled' }
    await watch.leave(how)
    await run(30)
    expect(world.returned).toEqual([])
    world.page = { documents: 2, url: 'https://example.com/home', busy: false, foreignFocus: false, windowFocused: true, waits: false }
    world.reading = CLEAR
    await run(1)
    expect(world.returned).toEqual([how])
  })

  it('takes closing the panel, not a message, on a payment page', async () => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, payment: true }
    await watch.leave('message')
    await run(60)
    expect(world.returned).toEqual([])
    await watch.leave('panel')
    expect(world.returned).toEqual(['panel'])
  })

  it.each([
    ['typed in the frame', true, true, []],
    ['typed elsewhere on the page', true, false, ['panel']],
    ['only clicked', false, false, ['panel']],
  ] as const)('with a frame it cannot read, closing the panel goes by where the user typed (%s)', async (_name, key, foreign, returned) => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, unclear: true, foreign: true }
    watch.input(key, foreign)
    await watch.leave('panel')
    await run(60)
    expect(world.returned).toEqual(returned)
  })

  it('keeps a page it cannot read at all when the user typed in it', async () => {
    const { world, watch, run } = takeover()
    world.reading = null
    watch.input(true)
    await watch.leave('panel')
    await run(60)
    expect(world.returned).toEqual([])
  })

  it('is taken back by input in the page', async () => {
    const { world, watch, run } = takeover()
    world.reading = { ...CLEAR, secrets: 'filled' }
    await watch.leave('message')
    watch.input(true)
    world.reading = CLEAR
    await run(10)
    expect(world.returned).toEqual([])
  })
})

describe('the agent handed the page over', () => {
  it('waits for the user to come', async () => {
    const { world, watch, run } = takeover('agent_handoff')
    watch.asked()
    await run(300)
    expect(watch.countdown()).toBeNull()
    expect(world.returned).toEqual([])
  })

  it('does not take the mouse passing over it for the user having come', async () => {
    const { world, watch, run } = takeover('agent_handoff')
    watch.moved()
    await run(120)
    expect(world.returned).toEqual([])
    watch.input(false, false, true)
    await run(37)
    expect(world.returned).toEqual(['idle'])
  })

  it('waits when the user went into a frame it cannot read, seen only by the mouse', async () => {
    const { world, watch, run } = takeover('agent_handoff')
    world.reading = { ...CLEAR, foreign: true }
    watch.moved()
    world.page = { ...world.page, foreignFocus: true }
    await run(1)
    world.page = { ...world.page, foreignFocus: false }
    watch.input(false, false, true)
    await run(120)
    expect(world.returned).toEqual([])
  })

  it('waits 30 s on the same page and 15 s on another', async () => {
    const same = takeover('agent_handoff')
    same.watch.input(true)
    await same.run(29)
    expect(same.watch.countdown()).toBeNull()
    await same.run(8)
    expect(same.world.returned).toEqual(['idle'])
    const moved = takeover('agent_handoff')
    moved.watch.input(true)
    moved.world.page = { documents: 2, url: 'https://example.com/home', busy: false, foreignFocus: false, windowFocused: true, waits: false }
    await moved.run(24)
    expect(moved.world.returned).toEqual(['idle'])
  })

  it('does not go back by itself the second time on the same page', async () => {
    const { world, watch, run } = takeover('agent_handoff', true)
    watch.input(true)
    watch.asked()
    await run(120)
    expect(world.returned).toEqual([])
    await watch.leave('message')
    expect(world.returned).toEqual(['message'])
  })
})

it('gives a page back 5 s after a refused permission request nobody touched', async () => {
  const { world, watch, run } = takeover('permission')
  await run(1)
  expect(watch.countdown()).toEqual({ cause: 'idle', seconds: 5 })
  await run(6)
  expect(world.returned).toEqual(['idle'])
})

it('does nothing at all while the setting is off', async () => {
  const { world, watch, run } = takeover()
  let reads = 0
  world.onRead = () => { reads += 1 }
  world.on = false
  watch.asked()
  await run(60)
  await watch.leave('panel')
  await watch.leave('message')
  await run(60)
  expect({ returned: world.returned, reads, countdown: watch.countdown() }).toEqual({ returned: [], reads: 0, countdown: null })
})
