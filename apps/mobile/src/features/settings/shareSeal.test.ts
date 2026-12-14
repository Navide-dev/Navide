import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { fromBase64Url } from '../../identity/encoding.ts'
import { isShareLink, openShareUrl, type SealedShareUrl, type ShareUrlContext } from './shareSeal.ts'

interface SealCase {
  kind: string
  inputs: ShareUrlContext & { replyPrivateFirstByte: number; replyPublic: string }
  sealed: SealedShareUrl
  url: string
  publicKey: string
}

const vectors = JSON.parse(
  readFileSync(new URL('../../../../android/app/src/test/resources/settings-signing-vectors.json', import.meta.url), 'utf8'),
) as { cases: SealCase[] }
const seals = vectors.cases.filter((c) => c.kind === 'shareSeal')

test('the shared vectors have a signed sealed share link', () => {
  assert.equal(seals.length, 1)
  assert.equal(typeof seals[0].sealed.sig, 'string')
})

for (const c of seals) {
  // The fake private key is the 32 bytes counting up from replyPrivateFirstByte, built here.
  const priv = Uint8Array.from({ length: 32 }, (_, i) => c.inputs.replyPrivateFirstByte + i)
  const pub = fromBase64Url(c.inputs.replyPublic)
  test('the sealed link opens with the phone key after its signature checks', async () => {
    assert.equal(await openShareUrl(c.sealed, priv, pub, c.inputs, c.publicKey), c.url)
  })
  test('another reqId or phone is dropped', async () => {
    assert.equal(await openShareUrl(c.sealed, priv, pub, { ...c.inputs, reqId: 'other' }, c.publicKey), null)
    assert.equal(await openShareUrl(c.sealed, priv, pub, { ...c.inputs, phoneId: 'phone-test-2' }, c.publicKey), null)
  })
  test('a wrong signature is dropped before anything is opened', async () => {
    const sig = c.sealed.sig.startsWith('A') ? `B${c.sealed.sig.slice(1)}` : `A${c.sealed.sig.slice(1)}`
    assert.equal(await openShareUrl({ ...c.sealed, sig }, priv, pub, c.inputs, c.publicKey), null)
    // Signed by some other key than the one pinned at pairing.
    assert.equal(await openShareUrl(c.sealed, priv, pub, c.inputs, c.inputs.replyPublic), null)
  })
}

test('only a link on the share site is kept', () => {
  assert.equal(isShareLink('https://share.navide.dev/s/abc#k=x'), true)
  for (const url of [
    'http://share.navide.dev/s/abc',
    'https://share.navide.dev.evil.test/s/abc',
    'https://evil.test/s/abc',
    'https://share.navide.dev:8443/s/abc',
    'https://user@share.navide.dev/s/abc',
    'https://share.navide.dev/x/abc',
    'https://share.navide.dev/s',
    'javascript:alert(1)',
    'not a url',
  ]) {
    assert.equal(isShareLink(url), false, url)
  }
})
