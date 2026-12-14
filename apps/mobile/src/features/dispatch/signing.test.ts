import assert from 'node:assert/strict'
import { test } from 'node:test'
import { answerMessage, dispatchMessage, sha256hex, textTooLong } from './signing.ts'

const text = (b: Uint8Array) => new TextDecoder().decode(b)

test('sha256hex of the empty string', () => {
  assert.equal(sha256hex(''), 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855')
})

test('dispatch message lists every field in order', () => {
  const m = text(
    dispatchMessage({
      msgKey: 'k',
      phoneId: 'p',
      deviceId: 'd',
      workspace: 'w',
      paneName: 'n',
      mode: 'queue',
      sentAt: 1700000000000,
      text: '',
    }),
  )
  assert.equal(m, `navide/mobile-dispatch/v1\nk\np\nd\nw\nn\nqueue\n1700000000000\n${sha256hex('')}`)
})

test('answer message leaves an empty line for a missing option', () => {
  const m = text(answerMessage({ promptId: 'q', phoneId: 'p', deviceId: 'd', sentAt: 5, text: 'yes' }))
  assert.equal(m, `navide/mobile-answer/v1\nq\np\nd\n\n5\n${sha256hex('yes')}`)
})

test('text limit counts bytes, not characters', () => {
  assert.equal(textTooLong('a'.repeat(64 * 1024)), false)
  assert.equal(textTooLong('中'.repeat(22 * 1024)), true)
})
