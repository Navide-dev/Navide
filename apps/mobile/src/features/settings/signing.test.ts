import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { verify } from '../../identity/keys.ts'
import { settingsViewMessage, unpairMessage, verifySettingsView, type SettingsViewFields, type UnpairFields } from './signing.ts'

const vectors = JSON.parse(
  readFileSync(new URL('../../../../android/app/src/test/resources/settings-signing-vectors.json', import.meta.url), 'utf8'),
) as { cases: { kind: string; inputs: SettingsViewFields; message: string; signature: string; publicKey: string; valid: boolean }[] }

const views = vectors.cases.filter((c) => c.kind === 'view')

test('the shared vectors have signed views, one tampered', () => {
  assert.equal(views.length, 3)
  assert.deepEqual(views.map((c) => c.valid), [true, true, false])
})

for (const c of views) {
  test(`view vector: ${c.inputs.verb} ${c.valid ? 'verifies' : 'is refused'}`, () => {
    assert.equal(new TextDecoder().decode(settingsViewMessage(c.inputs)), c.message)
    assert.equal(verifySettingsView(c.publicKey, c.inputs, c.signature), c.valid)
  })
}

test('a view under another reqId does not verify', () => {
  const c = views[0]
  assert.equal(verifySettingsView(c.publicKey, { ...c.inputs, reqId: 'other' }, c.signature), false)
})

test('a view signed for another phone does not verify', () => {
  const c = views[0]
  assert.equal(verifySettingsView(c.publicKey, { ...c.inputs, phoneId: 'phone-test-2' }, c.signature), false)
})

test('the unpair vector verifies with the phone key, only for its own computer and pairing', () => {
  const c = vectors.cases.find((v) => v.kind === 'unpair') as unknown as { inputs: UnpairFields; message: string; signature: string; publicKey: string }
  assert.equal(new TextDecoder().decode(unpairMessage(c.inputs)), c.message)
  assert.equal(verify(c.publicKey, unpairMessage(c.inputs), c.signature), true)
  assert.equal(verify(c.publicKey, unpairMessage({ ...c.inputs, deviceId: 'device-test-2' }), c.signature), false)
  assert.equal(verify(c.publicKey, unpairMessage({ ...c.inputs, pairingId: 'AAAAAAAAAAAAAAAAAAAAAA' }), c.signature), false)
})
