import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { fromBase64Url } from '../../identity/encoding.ts'
import { openShareUrl, type SealedShareUrl, type ShareUrlContext } from './shareSeal.ts'

interface SealCase {
  kind: string
  inputs: ShareUrlContext & { replyPrivateFirstByte: number; replyPublic: string }
  sealed: SealedShareUrl
  url: string
}

const vectors = JSON.parse(
  readFileSync(new URL('../../../../android/app/src/test/resources/settings-signing-vectors.json', import.meta.url), 'utf8'),
) as { cases: SealCase[] }
const seals = vectors.cases.filter((c) => c.kind === 'shareSeal')

test('the shared vectors have a sealed share link', () => {
  assert.equal(seals.length, 1)
})

for (const c of seals) {
  // The fake private key is the 32 bytes counting up from replyPrivateFirstByte, built here.
  const priv = Uint8Array.from({ length: 32 }, (_, i) => c.inputs.replyPrivateFirstByte + i)
  const pub = fromBase64Url(c.inputs.replyPublic)
  test('the sealed link opens with the phone key', async () => {
    assert.equal(await openShareUrl(c.sealed, priv, pub, c.inputs), c.url)
  })
  test('another reqId or phone does not open it', async () => {
    await assert.rejects(openShareUrl(c.sealed, priv, pub, { ...c.inputs, reqId: 'other' }))
    await assert.rejects(openShareUrl(c.sealed, priv, pub, { ...c.inputs, phoneId: 'phone-test-2' }))
  })
}
